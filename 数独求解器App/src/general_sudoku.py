# -*- coding: utf-8 -*-
"""
通用 N×N 广义数独求解引擎（Generalized Sudoku）
================================================================
仅用 Python 标准库，零第三方依赖，Python 3.8+ 可运行。

与 9×9 专用引擎（sudoku_solver.py）的关系
----------------------------------------
两者是**同一套算法思想的两种实现**，口径完全一致：
  - baseline : 普通回溯，行优先固定顺序选第一个空格，数值 1..N 升序尝试
  - mrv      : MRV（最少剩余值）启发式，每步选候选数最少的空格
  - mrv_deg  : MRV + 度启发式（候选数相同时优先约束邻居最多者）
  - 都记录：求解时间、搜索节点数(dfs 调用数)、赋值尝试次数(place 调用数)、
    是否正解、预算内是否求解成功(status: ok / no_solution / node_limit)
9×9 仍走原引擎（保证对比实验数据不变）；本引擎专供「自定义 n×n」使用。

广义数独定义
------------
设子宫格为 br 行 × bc 列，则边长 N = br*bc，整个棋盘为 N 行 × N 列，
每行 / 每列 / 每个子宫格内都恰好填入 1..N 各一次。例如：
    4×4  (2×2 宫)      6×6  (2×3 宫)      9×9  (3×3 宫，标准)
    12×12(3×4 宫)     15×15(3×5 宫)     16×16(4×4 宫)
给定边长 N 时，程序自动把 N 因数分解成最接近正方形的 (br, bc)。

数字与符号
----------
内部一律用整数 1..N（0 表示空格）。对外显示/文本用单字符符号：
    1..9 -> '1'..'9'，10..35 -> 'A'..'Z'（即值 v 对应 SYMBOLS[v-1]）
这样任意尺寸下每格都只占一个字符，紧凑串长度恒为 N*N。
N 上限 16（4×4 宫）：这是实测流畅的范围。更大的阶数（20 / 25）在固定
1..N 升序值顺序下，空盘或极少线索时会出现病态回溯（数百万节点、十几秒），
交互会卡死；与其提供「选了就卡住」的假功能，不如明确限定到 16×16。
"""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ----------------------------------------------------------------------------
# 常量 / 符号
# ----------------------------------------------------------------------------

SYMBOLS = "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"   # value 1..35 -> 单字符
MAX_N = 16
BLANK = "0.xX*_ "                                  # 视为空格的字符
STRATEGIES = ("baseline", "mrv", "mrv_deg")
STRATEGY_CN = {"baseline": "普通回溯", "mrv": "MRV", "mrv_deg": "MRV+度启发"}


def _popcount(x: int) -> int:
    return x.bit_count() if hasattr(int, "bit_count") else bin(x).count("1")


def factor_box(n: int) -> Tuple[int, int]:
    """把边长 n 分解为 (br, bc) 子宫格（br 行 × bc 列），尽量接近正方形。"""
    if n < 4 or n > MAX_N:
        raise ValueError(f"边长 N 需在 4–{MAX_N} 之间，当前为 {n}")
    best: Optional[Tuple[int, int]] = None
    for br in range(2, int(n ** 0.5) + 1):
        if n % br == 0 and n // br >= 2:
            best = (br, n // br)                 # br <= bc，循环取到最大 br（最接近）
    if best is None:
        raise ValueError(
            f"{n} 是质数，无法划分出 ≥2×2 的子宫格；请选择合数边长，"
            "如 4 / 6 / 8 / 9 / 10 / 12 / 15 / 16"
        )
    return best


def presets() -> List[Dict[str, Any]]:
    """前端下拉用的常见规格（含宫形说明）。"""
    out = []
    for n in (4, 6, 8, 9, 10, 12, 15, 16):
        br, bc = factor_box(n)
        tag = "标准 9×9" if n == 9 else ("正方宫" if br == bc else "长方宫")
        out.append({
            "n": n, "br": br, "bc": bc,
            "label": f"{n}×{n}  ·  {br}×{bc} 宫  ·  {tag}",
            "cells": n * n, "max_digit": n,
        })
    return out


def symbol_of(v: int) -> str:
    """整数值 -> 单字符符号（0/空格 -> '.'）。"""
    return "." if not v else SYMBOLS[v - 1]


def value_of(ch: str) -> int:
    """单字符符号 -> 整数值（'.'/'0' 等 -> 0）。"""
    if ch in BLANK or ch == "-":
        return 0
    if "1" <= ch <= "9":
        return int(ch)
    u = ch.upper()
    if "A" <= u <= "Z":
        return 10 + (ord(u) - ord("A"))
    raise ValueError(f"非法字符 {ch!r}")


def to_string(grid: Sequence[int]) -> str:
    """整数盘面 -> 紧凑单字符串（每格一个字符）。"""
    return "".join(symbol_of(v) for v in grid)


def from_string(s: str, n: int) -> List[int]:
    """紧凑串 / 文本（含空白、'|'、'+'）-> N*N 长度整数列表。"""
    s = "".join(c for c in s if not c.isspace() and c not in "|+-")
    return [value_of(c) for c in s]


def normalize_grid(grid: Sequence[Any], n: int) -> List[int]:
    """把 list[int] / 字符串 / 混合 list 规整为 N*N 的整数列表，并做合法性校验。"""
    if isinstance(grid, str):
        vals = from_string(grid, n)
    else:
        vals = []
        for v in grid:
            if isinstance(v, str):
                v = value_of(v) if v.strip() else 0
            vals.append(int(v))
    if len(vals) != n * n:
        raise ValueError(f"{n}×{n} 题目需要恰好 {n * n} 个格子，当前为 {len(vals)} 个")
    for v in vals:
        if not 0 <= v <= n:
            raise ValueError(f"非法数字 {v}，本尺寸只允许 0–{n}")
    return vals


def format_grid(grid: Sequence[int], br: int, bc: int) -> str:
    """把盘面打印成带宫线的文本（调试 / 命令行自测用）。"""
    n = br * bc
    lines = []
    for r in range(n):
        row = [symbol_of(grid[r * n + c]) for c in range(n)]
        parts = []
        for g in range(bc):                        # 每行有 br 个宫（列方向）
            parts.append(" ".join(row[g * br:(g + 1) * br]))
        lines.append(" | ".join(parts))
        if (r + 1) % br == 0 and r + 1 < n:
            lines.append("-+-".join("-" * (2 * br - 1) for _ in range(bc)))
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# 约束引擎（三种策略共用，差异仅在「变量选择」）
# ----------------------------------------------------------------------------

class Board:
    """广义数独状态：盘面 + 行/列/宫位掩码 + 空格集合 + 约束邻居表。"""

    __slots__ = ("n", "br", "bc", "nn", "full", "g", "rows", "cols", "boxes",
                 "box_of", "peers", "empty", "pos")

    def __init__(self, grid: Sequence[int], br: int, bc: int):
        n = br * bc
        nn = n * n
        self.n, self.br, self.bc, self.nn = n, br, bc, nn
        self.full = (1 << (n + 1)) - 2          # 位 1..N 全部置 1
        self.g = [0] * nn
        self.rows = [0] * n
        self.cols = [0] * n
        self.boxes = [0] * n
        # 宫索引：每行有 br 个宫（列方向分组），行方向分 bc 组
        self.box_of = tuple((i // n // br) * br + (i % n) // bc for i in range(nn))
        self.peers = self._build_peers()
        self.empty: List[int] = []
        self.pos = [-1] * nn
        for i, v in enumerate(grid):
            if v:
                r, c = divmod(i, n)
                b = self.box_of[i]
                bit = 1 << v
                if (self.rows[r] | self.cols[c] | self.boxes[b]) & bit:
                    raise ValueError(
                        f"题目非法：第 {r + 1} 行第 {c + 1} 列的 {symbol_of(v)} "
                        "与同行/列/宫冲突"
                    )
                self.g[i] = v
                self.rows[r] |= bit
                self.cols[c] |= bit
                self.boxes[b] |= bit
            else:
                self.pos[i] = len(self.empty)
                self.empty.append(i)

    def _build_peers(self) -> Tuple[Tuple[int, ...], ...]:
        n, br, bc, nn = self.n, self.br, self.bc, self.nn
        out = []
        for i in range(nn):
            r, c = divmod(i, n)
            s = set()
            for cc in range(n):
                s.add(r * n + cc)
            for rr in range(n):
                s.add(rr * n + c)
            r0, c0 = (r // br) * br, (c // bc) * bc
            for rr in range(r0, r0 + br):
                for cc in range(c0, c0 + bc):
                    s.add(rr * n + cc)
            s.discard(i)
            out.append(tuple(s))
        return tuple(out)

    def candidates(self, i: int) -> int:
        r, c = divmod(i, self.n)
        return self.full & ~(self.rows[r] | self.cols[c] | self.boxes[self.box_of[i]])

    def place(self, i: int, d: int) -> None:
        r, c = divmod(i, self.n)
        b = self.box_of[i]
        bit = 1 << d
        self.g[i] = d
        self.rows[r] |= bit
        self.cols[c] |= bit
        self.boxes[b] |= bit
        p = self.pos[i]
        last = self.empty[-1]
        self.empty[p] = last
        self.pos[last] = p
        self.empty.pop()
        self.pos[i] = -1

    def unplace(self, i: int, d: int) -> None:
        r, c = divmod(i, self.n)
        b = self.box_of[i]
        bit = 1 << d
        self.g[i] = 0
        self.rows[r] ^= bit
        self.cols[c] ^= bit
        self.boxes[b] ^= bit
        self.pos[i] = len(self.empty)
        self.empty.append(i)

    def next_empty_from(self, start: int) -> int:
        g = self.g
        for i in range(start, self.nn):
            if g[i] == 0:
                return i
        return self.nn

    def degree(self, i: int) -> int:
        g = self.g
        return sum(1 for p in self.peers[i] if g[p] == 0)

    def select_mrv(self, use_degree: bool = False) -> Tuple[int, int]:
        best_i, best_mask, best_cnt, best_deg = -1, 0, self.n + 1, -1
        for i in self.empty:
            m = self.candidates(i)
            cnt = _popcount(m)
            if cnt == 0:
                return i, 0                       # 死局，立即剪枝
            if cnt < best_cnt:
                best_i, best_mask, best_cnt = i, m, cnt
                best_deg = self.degree(i) if use_degree else 0
                if cnt == 1 and not use_degree:
                    break
            elif cnt == best_cnt and use_degree:
                deg = self.degree(i)
                if deg > best_deg or (deg == best_deg and i < best_i):
                    best_i, best_mask, best_deg = i, m, deg
        return best_i, best_mask


class NodeLimitExceeded(Exception):
    """超过本次设定的搜索节点预算。"""


@dataclass
class SearchOutcome:
    solved: bool
    grid: List[int]
    nodes: int
    assignments: int
    status: str                                  # ok / no_solution / node_limit


def search(grid: Sequence[int], br: int, bc: int, strategy: str = "mrv",
           max_nodes: int = 5_000_000) -> SearchOutcome:
    """核心搜索。三种策略共用 Board，差异仅在变量选择（与 9×9 引擎同口径）。"""
    if strategy not in STRATEGIES:
        raise ValueError(f"未知策略 {strategy}，可选 {STRATEGIES}")
    board = Board(grid, br, bc)
    nn = board.nn
    nodes = 0
    assignments = 0
    status = "no_solution"
    use_degree = strategy == "mrv_deg"

    def dfs_baseline(first: int) -> bool:
        nonlocal nodes, assignments, status
        nodes += 1
        if nodes > max_nodes:
            raise NodeLimitExceeded
        if first == nn:
            status = "ok"
            return True
        mask = board.candidates(first)
        while mask:
            bit = mask & -mask
            d = bit.bit_length() - 1
            mask ^= bit
            assignments += 1
            board.place(first, d)
            if dfs_baseline(board.next_empty_from(first + 1)):
                return True
            board.unplace(first, d)
        return False

    def dfs_mrv() -> bool:
        nonlocal nodes, assignments, status
        nodes += 1
        if nodes > max_nodes:
            raise NodeLimitExceeded
        i, mask = board.select_mrv(use_degree)
        if i == -1:
            status = "ok"
            return True
        while mask:
            bit = mask & -mask
            d = bit.bit_length() - 1
            mask ^= bit
            assignments += 1
            board.place(i, d)
            if dfs_mrv():
                return True
            board.unplace(i, d)
        return False

    try:
        if strategy == "baseline":
            dfs_baseline(board.next_empty_from(0))
        else:
            dfs_mrv()
    except NodeLimitExceeded:
        return SearchOutcome(False, board.g[:], nodes, assignments, "node_limit")
    return SearchOutcome(status == "ok", board.g[:], nodes, assignments, status)


def verify_solution(solution: Sequence[int], puzzle: Sequence[int],
                    br: int, bc: int) -> bool:
    """是否正解：每行/列/宫恰为 1..N，且与原线索一致。"""
    n = br * bc
    if len(solution) != n * n:
        return False
    for i, clue in enumerate(puzzle):
        if clue and solution[i] != clue:
            return False
    target = set(range(1, n + 1))
    g = list(solution)
    for r in range(n):
        if set(g[r * n:(r + 1) * n]) != target:
            return False
    for c in range(n):
        if set(g[c::n]) != target:
            return False
    for b in range(n):
        r0 = (b // br) * br
        c0 = (b % br) * bc
        cells = [g[(r0 + i) * n + c0 + j] for i in range(br) for j in range(bc)]
        if set(cells) != target:
            return False
    return True


def count_solutions(grid: Sequence[int], br: int, bc: int, limit: int = 2) -> int:
    """统计解的个数（最多数到 limit），用于随机出题的唯一解校验。"""
    board = Board(grid, br, bc)
    cnt = 0

    def dfs() -> None:
        nonlocal cnt
        if cnt >= limit:
            return
        i, mask = board.select_mrv(False)
        if i == -1:
            cnt += 1
            return
        while mask and cnt < limit:
            bit = mask & -mask
            d = bit.bit_length() - 1
            mask ^= bit
            board.place(i, d)
            dfs()
            board.unplace(i, d)

    dfs()
    return cnt


def measure(grid: Sequence[int], br: int, bc: int, strategy: str,
            max_nodes: int, max_total: float = 0.8) -> Tuple[float, SearchOutcome]:
    """自适应重复求解取单次平均耗时(ms)，抑制计时噪声（口径同 9×9 引擎）。"""
    t0 = time.perf_counter()
    out = search(grid, br, bc, strategy, max_nodes)
    single = max(time.perf_counter() - t0, 1e-9)
    reps = 3 if single >= 0.02 else min(20, max(2, int(0.05 / single)))
    if single * reps > max_total:
        reps = max(1, int(max_total / single))
    total = 0.0
    for _ in range(reps):
        t = time.perf_counter()
        out = search(grid, br, bc, strategy, max_nodes)
        total += time.perf_counter() - t
    return total / reps * 1000.0, out


# ----------------------------------------------------------------------------
# 随机出题：先求一个随机合法终盘，再逐格挖空 + 唯一解校验
# ----------------------------------------------------------------------------

def _random_full(br: int, bc: int, rng: random.Random) -> List[int]:
    """用「MRV + 随机值序」求空盘的一个解，再叠加随机数字置换，得到随机合法终盘。"""
    n = br * bc
    board = Board([0] * (n * n), br, bc)

    def dfs() -> bool:
        i, mask = board.select_mrv(False)
        if i == -1:
            return True
        vals = []
        while mask:
            bit = mask & -mask
            vals.append(bit.bit_length() - 1)
            mask ^= bit
        rng.shuffle(vals)
        for d in vals:
            board.place(i, d)
            if dfs():
                return True
            board.unplace(i, d)
        return False

    dfs()
    perm = list(range(1, n + 1))
    rng.shuffle(perm)
    return [perm[v - 1] for v in board.g]


def generate_puzzle(n: int, br: int, bc: int, ratio: float = 0.45,
                    rng: Optional[random.Random] = None,
                    time_budget: float = 2.5) -> Dict[str, Any]:
    """生成一道 N×N 题目。挖空时校验唯一解，并设总时限保护避免大尺寸卡顿。

    返回 grid / solution（均为整数列表）、clues、unique（True/False/None=未完全校验）。
    """
    rng = rng or random.Random()
    nn = n * n
    sol = _random_full(br, bc, rng)
    g = sol[:]
    cells = list(range(nn))
    rng.shuffle(cells)
    target = max(n, int(nn * max(0.2, min(0.8, ratio))))
    clues = nn
    t0 = time.monotonic()
    fully_checked = True
    for i in cells:
        if clues <= target:
            break
        if time.monotonic() - t0 > time_budget:
            fully_checked = False
            break
        saved = g[i]
        g[i] = 0
        if count_solutions(g, br, bc, 2) != 1:
            g[i] = saved
        else:
            clues -= 1
    unique: Optional[bool]
    if fully_checked:
        unique = count_solutions(g, br, bc, 2) == 1
    else:
        unique = None                            # 未能完全确认（仍是可解的合法题）
    return {
        "n": n, "br": br, "bc": bc,
        "grid": g, "solution": sol,
        "grid_str": to_string(g), "solution_str": to_string(sol),
        "clues": clues, "blanks": nn - clues, "unique": unique,
        "fully_checked": fully_checked,
    }


# ----------------------------------------------------------------------------
# 多格式文本解析（供「自定义尺寸」下的文本题目录入）
# ----------------------------------------------------------------------------

def _parse_row(line: str, n: int) -> Optional[Tuple[str, List[int]]]:
    """解析一行 -> ('row', N 个值) / ('full', N*N 个值) / None（非题目行）。"""
    s = line.strip()
    if not s or s.startswith("#") or set(s) <= set("-= "):
        return None
    s2 = s.replace("|", "").replace("+", "")
    toks = [t for t in re.split(r"[\s,;]+", s2.strip()) if t]

    if len(toks) == 1:
        comp = toks[0]
        try:
            vals = [value_of(c) for c in comp]
        except ValueError:
            return None
        if not all(0 <= v <= n for v in vals):
            return None
        if len(vals) == n:
            return ("row", vals)
        if len(vals) == n * n:
            return ("full", vals)
        return None

    if len(toks) != n:
        return None
    vals: List[int] = []
    for t in toks:
        if t in ("0", ".", "x", "X", "*", "_", "-"):
            vals.append(0)
            continue
        if len(t) == 1 and (t.upper() in SYMBOLS):
            v = value_of(t)
        elif t.isdigit():
            v = int(t)
        else:
            return None
        if not 0 <= v <= n:
            return None
        vals.append(v)
    return ("row", vals)


def parse_text_general(text: str, n: int) -> List[List[int]]:
    """从文本解析出 1..多道 N×N 题目。

    支持：
      - N 行，每行 N 个单字符符号（'.'/'0' 为空格，1-9/A-Z 为数字）
      - N 行，每行 N 个「空格/逗号分隔」的十进制数字（大尺寸更直观，如 16 3 . ...）
      - N*N 个符号的紧凑单行
      - '#' 注释行、'|' / '+' 装饰、空行与 '---' 分隔多题
    """
    rows: List[int] = []
    puzzles: List[List[int]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or set(line) <= set("-= ") or line.startswith("#"):
            continue
        r = _parse_row(raw, n)
        if r is None:
            continue
        if r[0] == "full":
            puzzles.append(r[1])
            continue
        rows.extend(r[1])
        if len(rows) >= n * n:
            puzzles.append(rows[:n * n])
            rows = []
    if len(rows) >= n * n:
        puzzles.append(rows[:n * n])
    if not puzzles:
        raise ValueError(
            f"未从输入解析到任何 {n}×{n} 题目（需要 {n} 行 × {n} 个值，"
            f"或 {n * n} 个符号的单行）"
        )
    return puzzles


# ----------------------------------------------------------------------------
# 命令行自测
# ----------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== 支持规格 ===")
    for p in presets():
        print(f"  {p['label']}  共 {p['cells']} 格")
    print("\n=== 空盘求一个合法解（各尺寸 × 各算法）===")
    for n in (4, 6, 9, 12, 16):
        br, bc = factor_box(n)
        blank = [0] * (n * n)
        parts = []
        for st in STRATEGIES:
            o = search(blank, br, bc, st, 5_000_000)
            ok = verify_solution(o.grid, blank, br, bc) if o.solved else False
            parts.append(f"{st}:{o.status}/{'正解' if ok else '×'}/{o.nodes}节点")
        print(f"  {n}×{n} ({br}×{bc}宫)  " + "  ".join(parts))
    print("\n=== 随机出题 + 求解回归 ===")
    for n in (4, 6, 12, 16):
        br, bc = factor_box(n)
        p = generate_puzzle(n, br, bc)
        o = search(p["grid"], br, bc, "mrv", 5_000_000)
        ok = o.solved and verify_solution(o.grid, p["grid"], br, bc)
        print(f"  {n}×{n}: 线索 {p['clues']}  唯一解={p['unique']}  "
              f"MRV求解={ok}  {o.nodes} 节点")
