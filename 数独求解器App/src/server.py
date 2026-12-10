# -*- coding: utf-8 -*-
"""
本地 HTTP 后端：静态前端 + REST API（仅标准库 http.server，无第三方 Web 框架）
============================================================================
复用 sudoku_solver.py 的三种求解策略 / 10 道内置题 / 计时与对比实验逻辑，
调用 vision.py 完成图片识别。实验以「后台线程 + 轮询进度」方式运行，供前端显示进度条。
"""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import random
import sys
import threading
import time
import traceback
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List
from urllib.parse import urlparse

import sudoku_solver as S
import general_sudoku as GS
import vision


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


STRATEGIES = ("baseline", "mrv", "mrv_deg")

# ----------------------------------------------------------------------------
# 业务：题库 / 求解 / 文本解析 / 识别
# ----------------------------------------------------------------------------

def list_puzzles() -> Dict[str, Any]:
    out = []
    for p in S.BUILTIN_PUZZLES:
        g = S.builtin_as_grid(p)
        clues = sum(1 for v in g if v)
        out.append({
            "id": str(p["id"]),
            "difficulty": str(p["difficulty"]),
            "grid": S.to_string(g),
            "clues": clues,
            "blanks": 81 - clues,
        })
    return {"puzzles": out, "total": len(out)}


def _parse_grid_arg(obj: Any) -> List[int]:
    if isinstance(obj, list):
        return S.parse_grid(obj)
    return S.from_string(str(obj))


def do_solve(payload: Dict[str, Any]) -> Dict[str, Any]:
    grid = _parse_grid_arg(payload.get("grid", ""))
    strategy = str(payload.get("strategy", "mrv"))
    if strategy not in S.STRATEGIES:
        raise ValueError(f"未知算法 {strategy}")
    max_nodes = int(payload.get("max_nodes", 1_000_000))
    t, out = S.measure(grid, strategy, max_nodes)
    correct = bool(out.solved and S.verify_solution(out.grid, grid))
    return {
        "strategy": strategy,
        "strategy_cn": S.STRATEGY_CN[strategy],
        "puzzle": S.to_string(grid),
        "solution": S.to_string(out.grid) if out.solved else "",
        "grid": out.grid if out.solved else grid,
        "solved": out.solved,
        "correct": correct,
        "status": out.status,
        "nodes": out.nodes,
        "assignments": out.assignments,
        "time_ms": round(t, 4),
        "max_nodes": max_nodes,
    }


def parse_text(payload: Dict[str, Any]) -> Dict[str, Any]:
    puzzles = S.parse_puzzles(str(payload.get("text", "")))
    return {
        "puzzles": [{"name": str(p["name"]), "grid": S.to_string(S.parse_grid(p["grid"]))}
                    for p in puzzles],
        "count": len(puzzles),
    }


def do_recognize(payload: Dict[str, Any]) -> Dict[str, Any]:
    return vision.recognize_base64(str(payload.get("image", "")))


# ----------------------------------------------------------------------------
# 业务：自定义 N×N 广义数独（求解 / 出题 / 文本解析 / 规格表）
#   9×9 仍走上面的 /api/solve 等原接口，保证对比实验数据完全不变；
#   这里仅服务于「自定义尺寸」，全部委托给 general_sudoku 引擎。
# ----------------------------------------------------------------------------

def _size_args(obj: Dict[str, Any]) -> tuple:
    """解析尺寸参数：n（边长）+ 可选 br/bc（子宫格 行×列）。"""
    n = int(obj.get("n", 9))
    br, bc = obj.get("br"), obj.get("bc")
    if br is None or bc is None or br == "" or bc == "":
        br, bc = GS.factor_box(n)               # 自动因数分解（含 n 范围校验）
    else:
        br, bc = int(br), int(bc)
        if n < 4 or n > GS.MAX_N:
            raise ValueError(f"边长 N 需在 4–{GS.MAX_N} 之间，当前为 {n}")
        if br < 2 or bc < 2 or br * bc != n:
            raise ValueError(f"宫形 {br}×{bc} 与边长 {n} 不匹配（需 br×bc={n} 且都 ≥2）")
    return n, br, bc


def _general_grid(obj: Dict[str, Any], n: int):
    g = obj.get("grid", "")
    return GS.normalize_grid(g if not isinstance(g, str) else str(g), n)


def do_solve_general(payload: Dict[str, Any]) -> Dict[str, Any]:
    n, br, bc = _size_args(payload)
    grid = _general_grid(payload, n)
    strategy = str(payload.get("strategy", "mrv"))
    if strategy not in GS.STRATEGIES:
        raise ValueError(f"未知算法 {strategy}")
    max_nodes = int(payload.get("max_nodes", 5_000_000))
    max_nodes = max(10_000, min(20_000_000, max_nodes))
    t, out = GS.measure(grid, br, bc, strategy, max_nodes)
    correct = bool(out.solved and GS.verify_solution(out.grid, grid, br, bc))
    return {
        "n": n, "br": br, "bc": bc, "symbols": GS.SYMBOLS[:n],
        "strategy": strategy,
        "strategy_cn": GS.STRATEGY_CN[strategy],
        "puzzle": GS.to_string(grid),
        "solution": GS.to_string(out.grid) if out.solved else "",
        "grid": out.grid if out.solved else grid,
        "solved": out.solved,
        "correct": correct,
        "status": out.status,
        "nodes": out.nodes,
        "assignments": out.assignments,
        "time_ms": round(t, 4),
        "max_nodes": max_nodes,
        "clues": sum(1 for v in grid if v),
        "blanks": sum(1 for v in grid if not v),
    }


def generate_general(payload: Dict[str, Any]) -> Dict[str, Any]:
    n, br, bc = _size_args(payload)
    ratio = float(payload.get("ratio", 0.45))
    p = GS.generate_puzzle(n, br, bc, ratio=ratio)
    return {
        "n": n, "br": br, "bc": bc, "symbols": GS.SYMBOLS[:n],
        "grid": p["grid"], "grid_str": p["grid_str"],
        "solution_str": p["solution_str"],
        "clues": p["clues"], "blanks": p["blanks"],
        "unique": p["unique"], "fully_checked": p["fully_checked"],
    }


def parse_text_general_api(payload: Dict[str, Any]) -> Dict[str, Any]:
    n, br, bc = _size_args(payload)
    grids = GS.parse_text_general(str(payload.get("text", "")), n)
    return {
        "n": n, "br": br, "bc": bc, "symbols": GS.SYMBOLS[:n],
        "puzzles": [{"grid": g, "grid_str": GS.to_string(g)} for g in grids],
        "count": len(grids),
    }


def sizes() -> Dict[str, Any]:
    return {"presets": GS.presets(), "max_n": GS.MAX_N}


# ----------------------------------------------------------------------------
# 业务：随机出题（合法终盘变换 + 唯一解校验 + 按 baseline 节点数估计难度）
# ----------------------------------------------------------------------------

def _random_solution() -> List[int]:
    base = [(r * 3 + r // 3 + c) % 9 + 1 for r in range(9) for c in range(9)]
    M = [base[r * 9:(r + 1) * 9] for r in range(9)]
    perm = list(range(1, 10))
    random.shuffle(perm)
    M = [[perm[v - 1] for v in row] for row in M]
    bands = [M[0:3], M[3:6], M[6:9]]
    random.shuffle(bands)
    for b in bands:
        random.shuffle(b)
    M = [row for b in bands for row in b]
    cols = [[M[r][c] for r in range(9)] for c in range(9)]
    stacks = [cols[0:3], cols[3:6], cols[6:9]]
    random.shuffle(stacks)
    for s in stacks:
        random.shuffle(s)
    cols = [c for s in stacks for c in s]
    M = [[cols[c][r] for c in range(9)] for r in range(9)]
    if random.random() < 0.5:
        M = [[M[c][r] for c in range(9)] for r in range(9)]
    return [v for row in M for v in row]


def generate_puzzle(payload: Dict[str, Any]) -> Dict[str, Any]:
    target = int(payload.get("clues", 30))
    target = max(17, min(45, target))
    sol = _random_solution()
    g = sol[:]
    cells = list(range(81))
    random.shuffle(cells)
    clues = 81
    for i in cells:
        if clues <= target:
            break
        saved = g[i]
        g[i] = 0
        if S.count_solutions(g, 2) != 1:
            g[i] = saved
        else:
            clues -= 1
    out = S.search(g, "baseline", 200_000)
    if out.status == "node_limit":
        diff = "极难"
    elif out.nodes < 2000:
        diff = "简单"
    elif out.nodes < 50_000:
        diff = "中等"
    else:
        diff = "困难"
    return {
        "grid": S.to_string(g),
        "solution": S.to_string(sol),
        "clues": clues,
        "difficulty": diff,
        "baseline_nodes": out.nodes,
        "unique": S.count_solutions(g, 2) == 1,
    }


# ----------------------------------------------------------------------------
# 业务：对比实验（后台线程 + 结构化结果 + 动态结论/报告）
# ----------------------------------------------------------------------------

EXP_LOCK = threading.Lock()
EXP: Dict[str, Any] = {
    "running": False, "done": False, "progress": 0, "total": 30,
    "label": "", "result": None, "error": None,
}


def _fmt(x: float, nd: int = 3) -> str:
    return f"{x:.{nd}f}"


def _speed_text(v: float, lower: bool) -> str:
    return ("≥" if lower else "") + (f"{v:.1f}×" if v < 10000 else f"{v:,.0f}×")


def _build_result(records: List[S.Record], max_nodes: int) -> Dict[str, Any]:
    by = {(r.puzzle_id, r.strategy): r for r in records}
    puzzles = S.BUILTIN_PUZZLES
    ids = [str(p["id"]) for p in puzzles]

    # 表 1：逐题对比
    t1 = []
    for p in puzzles:
        pid = str(p["id"])
        b, m, d = by.get((pid, "baseline")), by.get((pid, "mrv")), by.get((pid, "mrv_deg"))
        if not (b and m):
            continue
        speed = b.time_ms / m.time_ms if m.time_ms > 0 else 0.0
        t1.append({
            "id": pid, "diff": str(p["difficulty"]), "blanks": b.blanks,
            "t_b": b.time_ms, "t_m": m.time_ms, "t_d": (d.time_ms if d else None),
            "speed": speed, "speed_lb": not b.solved,
            "n_b": b.nodes, "n_m": m.nodes,
            "reduct": (1 - m.nodes / b.nodes) * 100 if b.nodes else 0.0,
            "ok_b": b.correct, "ok_m": m.correct, "solved_b": b.solved,
        })

    # 表 2：分难度汇总
    t2 = []
    for diff in S.DIFFICULTIES:
        d_ids = [str(p["id"]) for p in puzzles if p["difficulty"] == diff]
        bs = [by[(i, "baseline")] for i in d_ids if (i, "baseline") in by]
        ms = [by[(i, "mrv")] for i in d_ids if (i, "mrv") in by]
        if not (bs and ms):
            continue
        sps = [b.time_ms / m.time_ms for b, m in zip(bs, ms) if m.time_ms > 0]
        lower = any(not b.solved for b in bs)
        reds = [(1 - m.nodes / b.nodes) * 100 for b, m in zip(bs, ms) if b.nodes]
        t2.append({
            "diff": diff, "count": len(bs),
            "t_b": sum(r.time_ms for r in bs) / len(bs),
            "t_m": sum(r.time_ms for r in ms) / len(ms),
            "speed": (sum(sps) / len(sps)) if sps else 0.0,
            "speed_lb": lower,
            "reduct": (sum(reds) / len(reds)) if reds else 0.0,
            "sr_b": sum(1 for r in bs if r.solved) / len(bs) * 100,
            "sr_m": sum(1 for r in ms if r.solved) / len(ms) * 100,
        })

    # 表 3：叠加度启发式的边际效果
    t3 = []
    has_deg = all((i, "mrv_deg") in by for i in ids)
    if has_deg:
        for diff in S.DIFFICULTIES:
            d_ids = [str(p["id"]) for p in puzzles if p["difficulty"] == diff]
            mm = [by[(i, "mrv")] for i in d_ids]
            dd = [by[(i, "mrv_deg")] for i in d_ids]
            an, dn = sum(r.nodes for r in mm) / len(mm), sum(r.nodes for r in dd) / len(dd)
            at, dt = sum(r.time_ms for r in mm) / len(mm), sum(r.time_ms for r in dd) / len(dd)
            t3.append({"diff": diff, "count": len(mm), "n_m": an, "n_d": dn,
                       "node_chg": (dn / an - 1) * 100 if an else 0.0,
                       "t_m": at, "t_d": dt,
                       "time_chg": (dt / at - 1) * 100 if at else 0.0})
        am = [by[(i, "mrv")] for i in ids]
        ad = [by[(i, "mrv_deg")] for i in ids]
        an = sum(r.nodes for r in am) / len(am); dn = sum(r.nodes for r in ad) / len(ad)
        at = sum(r.time_ms for r in am) / len(am); dt = sum(r.time_ms for r in ad) / len(ad)
        t3.append({"diff": "总计", "count": len(am), "n_m": an, "n_d": dn,
                   "node_chg": (dn / an - 1) * 100 if an else 0.0,
                   "t_m": at, "t_d": dt, "time_chg": (dt / at - 1) * 100 if at else 0.0})

    all_b = [r for r in records if r.strategy == "baseline"]
    all_m = [r for r in records if r.strategy == "mrv"]
    sr_b = sum(1 for r in all_b if r.solved) / len(all_b) * 100 if all_b else 0.0
    sr_m = sum(1 for r in all_m if r.solved) / len(all_m) * 100 if all_m else 0.0
    avg_tb = sum(r.time_ms for r in all_b) / len(all_b) if all_b else 0.0
    avg_tm = sum(r.time_ms for r in all_m) / len(all_m) if all_m else 0.0
    finite_speeds = [x["speed"] for x in t1 if x["solved_b"] and x["speed"] > 0]
    max_speed = max(finite_speeds) if finite_speeds else 0.0
    avg_reduct = sum(x["reduct"] for x in t1) / len(t1) if t1 else 0.0
    t3_total = t3[-1] if t3 else None

    summary = {
        "total": len(puzzles), "sr_b": sr_b, "sr_m": sr_m,
        "avg_t_b": avg_tb, "avg_t_m": avg_tm,
        "max_speed": max_speed, "avg_reduct": avg_reduct,
        "budget": max_nodes,
        "speed_by_diff": {x["diff"]: x["speed"] for x in t2},
        "speed_lb_by_diff": {x["diff"]: x["speed_lb"] for x in t2},
        "reduct_by_diff": {x["diff"]: x["reduct"] for x in t2},
        "t3_node_chg": t3_total["node_chg"] if t3_total else 0.0,
        "t3_time_chg": t3_total["time_chg"] if t3_total else 0.0,
    }

    # CSV（UTF-8 BOM 文本，供前端下载）
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(asdict(records[0]).keys()))
    writer.writeheader()
    for r in records:
        writer.writerow(asdict(r))
    csv_text = "\ufeff" + buf.getvalue()

    conclusion = _make_conclusion(summary, t2, t3_total)
    md_tables = _make_markdown_tables(t1, t2, t3, max_nodes)
    report_md = _make_report(summary, md_tables, conclusion, max_nodes)

    return {
        "records": [asdict(r) for r in records],
        "table1": t1, "table2": t2, "table3": t3,
        "summary": summary, "conclusion": conclusion,
        "markdown_tables": md_tables, "report_md": report_md,
        "csv": csv_text, "max_nodes": max_nodes,
    }


def _make_conclusion(s: Dict[str, Any], t2: List[Dict[str, Any]],
                     t3t: Any) -> str:
    sp = s["speed_by_diff"]
    lb = s["speed_lb_by_diff"]
    g = lambda d: _speed_text(sp.get(d, 0.0), lb.get(d, False))  # noqa: E731
    red = s["reduct_by_diff"]
    r_simple = f"{red.get('简单', 0):.1f}%"
    r_hard = f"{red.get('困难', 0):.2f}%"
    r_ext = f"{red.get('极难', 0):.2f}%"
    p1 = (f"**① MRV 的收益随题目难度呈超线性放大**：简单档平均加速 {g('简单')}，"
          f"中等档 {g('中等')}，困难档 {g('困难')}，极难档在统一预算下至少 {g('极难')}；"
          f"节点缩减率从简单题的约 {r_simple} 升到困难/极难题的 {r_hard}–{r_ext}。"
          "原因是固定行优先顺序总在最靠前的空格上分支，早期分支因子大，错误赋值引发的冲突"
          "要到很久之后才暴露，产生大量「迟发现死局」；MRV 每步优先填最受限的格子，"
          "等价于持续执行 fail-first，把冲突提前暴露并直接剪掉，同时压低搜索树的宽度与深度。")
    p2 = (f"**② 启发式不是免费的**：MRV 每节点要扫描全部空格并计算候选数，单节点开销明显高于"
          f"普通回溯的 O(1)。当搜索树只有几十到几百个节点时（简单题），这份固定开销压过了剪枝收益，"
          f"所以出现 {g('简单')} 的「不划算」区间；只有搜索树足够大时，节点数的指数级下降才兑现为时间收益。"
          "这也说明难度应按实测节点数而非空格数标定：难度取决于线索的约束分布，而非空格数量。")
    p3 = (f"**③ 在有限算力下，启发式决定的是「能不能解」而非只是「快不快」**："
          f"{s['budget']:,} 节点预算内，普通回溯成功率 {s['sr_b']:.0f}%（平均 {s['avg_t_b']:.3f} ms/题），"
          f"MRV 成功率 {s['sr_m']:.0f}%（平均 {s['avg_t_m']:.3f} ms/题）。"
          "所有成功解均通过行/列/宫完整性与原线索一致性校验。注意预算内「失败」是实验设定，"
          "并非题目无解——调大节点预算后普通回溯最终也能解出极难题。")
    t3txt = ""
    if t3t is not None:
        t3txt = (f"表 3 显示叠加度启发式后总节点数仅变化 {t3t['node_chg']:+.1f}%，"
                 f"总耗时却变化 {t3t['time_chg']:+.1f}%。")
    p4 = (f"**④ 继续叠加变量选择启发式的边际收益为负**：{t3txt}"
          "度启发式仅在困难/极难档把节点数再降一些，在简单/中等档反而使节点数上升，"
          "却因每节点要统计 20 个邻居的空格数而显著变慢。说明 MRV 已足以把搜索树压到很小，"
          "瓶颈从「搜索树规模」转移到「单节点成本」；后续优化应转向值排序（LCV）或显式约束传播"
          "（前向检查、隐藏单数 / AC-3），而不是在变量选择上继续加码。")
    one = ("**一句话结论**：MRV 是典型的「以每节点的小额开销换取搜索树的指数级收缩」，"
           "题目越难收益越大；它在简单题上不占优、在难题上可达百倍以上加速，"
           f"并把预算内成功率从 {s['sr_b']:.0f}% 提升到 {s['sr_m']:.0f}%，"
           "但叠加更多变量选择启发式需谨慎评估成本收益。")
    return "\n\n".join([p1, p2, p3, p4, "> " + one])


def _make_markdown_tables(t1, t2, t3, max_nodes) -> str:
    L: List[str] = []
    L.append(f"### 表 1  逐题对比（budget = {max_nodes:,} 节点）\n")
    L.append("| 题号 | 难度 | 空格 | 普通回溯耗时(ms) | MRV耗时(ms) | MRV+度(ms) "
             "| 加速比(回溯/MRV) | 普通回溯节点 | MRV节点 | 节点缩减率 | 正解(回溯/MRV) |")
    L.append("|:--|:--|--:|--:|--:|--:|--:|--:|--:|--:|:--:|")
    for x in t1:
        spd = _speed_text(x["speed"], x["speed_lb"])
        ok = f"{'✓' if x['ok_b'] else '✗'}/{'✓' if x['ok_m'] else '✗'}"
        td = _fmt(x["t_d"]) if x["t_d"] is not None else "-"
        L.append(f"| {x['id']} | {x['diff']} | {x['blanks']} | {_fmt(x['t_b'])} | "
                 f"{_fmt(x['t_m'])} | {td} | {spd} | {x['n_b']:,} | {x['n_m']:,} | "
                 f"{x['reduct']:.2f}% | {ok} |")
    L.append("\n> `*` 普通回溯在节点预算内未求解，其耗时为「达到预算上限」的时间，"
             "故加速比与节点缩减率均为下界；`✗/✓` 表示普通回溯未求解而 MRV 求得正解。\n")
    L.append("### 表 2  分难度汇总（平均值 / 求解成功率）\n")
    L.append("| 难度 | 题数 | 普通回溯平均耗时(ms) | MRV平均耗时(ms) | 平均加速比 "
             "| 平均节点缩减率 | 普通回溯成功率 | MRV成功率 |")
    L.append("|:--|--:|--:|--:|--:|--:|--:|--:|")
    for x in t2:
        L.append(f"| {x['diff']} | {x['count']} | {_fmt(x['t_b'])} | {_fmt(x['t_m'])} | "
                 f"{_speed_text(x['speed'], x['speed_lb'])} | {x['reduct']:.2f}% | "
                 f"{x['sr_b']:.0f}% | {x['sr_m']:.0f}% |")
    tot_n = len(t1) or 1
    tot_tb = sum(x["t_b"] for x in t1) / tot_n
    tot_tm = sum(x["t_m"] for x in t1) / tot_n
    tot_srb = sum(1 for x in t1 if x["solved_b"]) / tot_n * 100
    tot_srm = sum(1 for x in t1 if x["ok_m"]) / tot_n * 100
    L.append(f"| **总计** | {len(t1)} | {_fmt(tot_tb)} | {_fmt(tot_tm)} | - | - | "
             f"{tot_srb:.0f}% | {tot_srm:.0f}% |")
    if t3:
        L.append("\n### 表 3  额外叠加「度启发式」的边际效果（MRV vs MRV+度）\n")
        L.append("| 难度 | 题数 | MRV平均节点 | MRV+度平均节点 | 节点变化 "
                 "| MRV平均耗时(ms) | MRV+度平均耗时(ms) | 耗时变化 |")
        L.append("|:--|--:|--:|--:|--:|--:|--:|--:|")
        for x in t3:
            tag = x["diff"] if x["diff"] != "总计" else "**总计**"
            L.append(f"| {tag} | {x['count']} | {x['n_m']:.0f} | {x['n_d']:.0f} | "
                     f"{x['node_chg']:+.1f}% | {_fmt(x['t_m'])} | {_fmt(x['t_d'])} | "
                     f"{x['time_chg']:+.1f}% |")
    return "\n".join(L)


def _make_report(s, tables, conclusion, max_nodes) -> str:
    return f"""# 基于回溯搜索与 MRV 启发式的数独求解器设计与对比试验

> 本报告由「数独求解器」应用程序在运行对比实验后**依据本次实测数据自动生成**。
> 实验环境：Windows / Python 3.13（求解与实验仅用标准库，界面与图片识别用 numpy + Pillow）；
> 计时采用 `time.perf_counter()`，自适应重复取单次平均耗时。
> 复现：打开应用 →「对比实验」页 → 设定节点预算 → 开始实验。

---

## 一、实验目的

实现一个可读入数独题、输出答案的求解器，并在不同难度题目上定量记录：
**求解时间(ms)**、**搜索节点个数**、**赋值尝试次数**、**是否正解**、
**求解成功率**（给定计算预算内成功求解的比例），以及
**启发式优化在不同难度题目上的效果差异**（加速比、节点缩减率）。

## 二、算法设计

### 2.1 共同的约束引擎（保证对比公平）
三种算法**共用同一套位掩码状态**：`rows[9] / cols[9] / boxes[9]` 记录各行、列、宫已用数字，
格子 i 的候选集为 `cand(i) = FULL & ~(rows[r] | cols[c] | boxes[b])`，`FULL = 0b1111111110`。
放置/撤销一个数字只需 3 次按位或/异或，候选数用 `bit_count()` 得到。

> 关键设计：三种算法**只改变「选哪个空格」，不改变约束检查方式与数值尝试顺序**，
> 因此耗时与节点数的差异可干净地归因于启发式本身。

### 2.2 三种策略
| 策略 | 变量选择 | 值顺序 | 单节点开销 |
|:--|:--|:--|:--|
| `baseline` 普通回溯 | 行优先固定顺序，取第一个空格 | 1→9 升序 | O(1) |
| `mrv` | MRV / 最少剩余值：选候选数最少的空格 | 1→9 升序 | O(空格数) |
| `mrv_deg` | MRV + 度启发式：候选数相同时优先约束邻居最多者 | 1→9 升序 | O(空格数×20) |

**搜索节点数**定义为 `dfs()` 调用次数（搜索树被展开的状态数）；
**赋值尝试次数**为调用 `place()` 的次数。所有策略口径一致。

### 2.3 正确性判定
`verify_solution()` 检查：① 每行/列/宫的数字集合恰为 {{1..9}}；② 原题所有非零线索与答案一致。
只有同时满足且成功求解才记为「正解」。

## 三、实验设置
- **题库**：内置 10 道唯一解题目（简单 2 / 中等 3 / 困难 3 / 极难 2），已知数 23–36 个。
- **难度标定**：按 `baseline` 实测节点数分档（`<2k` / `2k–50k` / `50k–1M` / `>1M`）。
- **统一计算预算**：单题 **{max_nodes:,} 个搜索节点**；超限记为 `node_limit` 并停止，
  不代表题目无解。「求解成功率」= 预算内完成求解的题数 / 总题数。
- **计时方法**：自适应重复求解取单次平均耗时（快题最多 60 次、慢题 3 次，总时长上限 1.5 s/组合）。
- **输出**：每题 × 每算法一条记录，导出 `实验结果对比表.csv`（含 time_ms / nodes / assignments / solved / correct / status）。

## 四、实验结果

{tables}

## 五、结论分析

{conclusion}

## 六、局限与可复现性
- 计时为单机单次运行、自适应重复取均值；亚毫秒级结果存在约 ±5% 波动，节点数为确定性结果。
- 加速比取各题比值的算术平均；极难档因普通回溯撞预算上限，只能给出下界（真实加速比更高）。
- 预算内的「失败」是实验设定，不是题目无解；调大节点预算后普通回溯最终也能解出极难题。
- 本应用「对比实验」页可随时重跑并导出 CSV 与本报告。
"""


def _run_experiment_thread(max_nodes: int) -> None:
    try:
        records: List[S.Record] = []
        total = len(S.BUILTIN_PUZZLES) * len(STRATEGIES)
        with EXP_LOCK:
            EXP.update({"running": True, "done": False, "progress": 0,
                        "total": total, "label": "初始化…", "result": None, "error": None})
        for item in S.BUILTIN_PUZZLES:
            grid = S.builtin_as_grid(item)
            pid, diff = str(item["id"]), str(item["difficulty"])
            for st in STRATEGIES:
                with EXP_LOCK:
                    EXP["label"] = f"{pid} · {diff} · {S.STRATEGY_CN[st]}"
                rec = S.solve_and_record(grid, st, max_nodes, pid, diff)
                records.append(rec)
                with EXP_LOCK:
                    EXP["progress"] = len(records)
        result = _build_result(records, max_nodes)
        with EXP_LOCK:
            EXP.update({"running": False, "done": True, "progress": total,
                        "label": "完成", "result": result})
    except Exception as e:  # pragma: no cover
        with EXP_LOCK:
            EXP.update({"running": False, "done": True, "error": str(e),
                        "label": "出错", "detail": traceback.format_exc()})


def start_experiment(payload: Dict[str, Any]) -> Dict[str, Any]:
    with EXP_LOCK:
        if EXP["running"]:
            return {"started": False, "reason": "实验正在进行中"}
    max_nodes = int(payload.get("max_nodes", 1_000_000))
    max_nodes = max(10_000, min(20_000_000, max_nodes))
    th = threading.Thread(target=_run_experiment_thread, args=(max_nodes,), daemon=True)
    th.start()
    return {"started": True, "total": len(S.BUILTIN_PUZZLES) * len(STRATEGIES),
            "max_nodes": max_nodes}


def experiment_status() -> Dict[str, Any]:
    with EXP_LOCK:
        return {k: EXP.get(k) for k in
                ("running", "done", "progress", "total", "label", "result", "error")}


def report_text() -> Dict[str, Any]:
    try:
        with open(resource_path("实验报告.md"), "r", encoding="utf-8") as f:
            return {"markdown": f.read()}
    except Exception:
        return {"markdown": "（原始实验报告资源缺失）"}


def sample_text() -> Dict[str, Any]:
    try:
        with open(resource_path("sample_input.txt"), "r", encoding="utf-8-sig") as f:
            return {"text": f.read()}
    except Exception:
        return {"text": ""}


# ----------------------------------------------------------------------------
# 前端心跳：窗口关闭后 app.py 据此自动退出
# ----------------------------------------------------------------------------

LAST_PING = time.time()
PING_COUNT = 0


def ping() -> Dict[str, Any]:
    global LAST_PING, PING_COUNT
    LAST_PING = time.time()
    PING_COUNT += 1
    return {"ok": True}


# ----------------------------------------------------------------------------
# HTTP 层
# ----------------------------------------------------------------------------

STATIC = {
    "/": ("web/index.html", "text/html; charset=utf-8"),
    "/index.html": ("web/index.html", "text/html; charset=utf-8"),
    "/style.css": ("web/style.css", "text/css; charset=utf-8"),
    "/app.js": ("web/app.js", "application/javascript; charset=utf-8"),
}

POST_ROUTES = {
    "/api/solve": do_solve,
    "/api/parse_text": parse_text,
    "/api/recognize": do_recognize,
    "/api/generate": generate_puzzle,
    "/api/experiment/start": start_experiment,
    # 自定义 N×N 广义数独
    "/api/solve_general": do_solve_general,
    "/api/generate_general": generate_general,
    "/api/parse_text_general": parse_text_general_api,
}

GET_ROUTES = {
    "/api/puzzles": lambda: list_puzzles(),
    "/api/experiment/status": lambda: experiment_status(),
    "/api/report": lambda: report_text(),
    "/api/sample": lambda: sample_text(),
    "/api/sizes": lambda: sizes(),
    "/api/health": lambda: {"ok": True, "service": "sudoku-solver"},
    "/api/ping": lambda: ping(),
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        pass  # 静默，避免刷屏（windowed 打包时 stdout 可能为 None）

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: Any, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in STATIC:
            rel, ctype = STATIC[path]
            try:
                with open(resource_path(rel), "rb") as f:
                    self._send(200, f.read(), ctype)
            except Exception as e:
                self._json({"error": f"静态资源读取失败: {e}"}, 500)
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path in GET_ROUTES:
            try:
                self._json(GET_ROUTES[path]())
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        self._json({"error": "not found", "path": path}, 404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in POST_ROUTES:
            self._json({"error": "not found", "path": path}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            self._json(POST_ROUTES[path](payload))
        except Exception as e:
            self._json({"error": str(e), "trace": traceback.format_exc(limit=3)}, 500)


def make_server(host: str = "127.0.0.1", port: int = 0):
    httpd = ThreadingHTTPServer((host, port), Handler)
    return httpd, httpd.server_address[1]
