# -*- coding: utf-8 -*-
"""
基于回溯搜索与 MRV 启发式的数独求解器设计与对比试验
================================================================
单文件、零第三方依赖（仅 Python 标准库），Python 3.8+ 可运行。

实现内容
--------
1) 三种求解策略（共用同一套位掩码约束引擎，唯一差别是「变量选择」策略，
   从而保证对比实验的公平性）：
     - baseline : 普通回溯，按行优先固定顺序选择第一个空格，数值 1..9 升序尝试
     - mrv      : MRV（Minimum Remaining Values，最少剩余值）启发式，
                  每步选择候选数字个数最少的空格
     - mrv_deg  : MRV + 度启发式（候选数相同时优先选约束邻居最多的格子）
2) 每道题记录：求解时间(ms)、搜索节点数、赋值尝试次数、是否正解、
   在给定搜索预算内是否求解成功（用于统计求解成功率）。
3) 内置 10 道分难度题库（简单/中等/困难/极难，均为唯一解题目）。
4) 支持从文件 / 命令行读入题目并输出答案。
5) --experiment 运行完整对比试验，导出长表 CSV 并打印分难度汇总表。

命令行示例
--------
    python sudoku_solver.py                          # 演示：解一道内置题并输出答案
    python sudoku_solver.py --list                   # 列出内置题库
    python sudoku_solver.py --solve sample_input.txt # 读入外部题目文件，输出答案
    python sudoku_solver.py --puzzle "530070000..."  # 直接解一道 81 字符题目
    python sudoku_solver.py --solve sample_input.txt --algorithm baseline
    python sudoku_solver.py --experiment             # 完整对比试验（导出 CSV）
    python sudoku_solver.py --experiment --max-nodes 1000000 --out results.csv

题目文本格式：每道题 9 行，每行 9 个字符（1-9 为已知数，0/. 为空格），
也支持 81 字符单行、'#' 注释行、'|' 分隔符、空行与 '---' 分隔多道题。
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Sequence, Tuple

# ----------------------------------------------------------------------------
# 常量与工具
# ----------------------------------------------------------------------------

FULL = 0b1111111110                      # 数字 1..9 对应的位全部置 1
ALL_DIGITS = frozenset(range(1, 10))

try:
    (1).bit_count                         # Python 3.8/3.10+ 的整数位计数（更快）
    def popcount(x: int) -> int:
        return x.bit_count()
except AttributeError:                    # pragma: no cover - 老版本兼容
    def popcount(x: int) -> int:
        return bin(x).count("1")

BOX_OF = tuple((i // 9 // 3) * 3 + (i % 9) // 3 for i in range(81))

# 每个格子的「约束邻居」（同行/同列/同宫，共 20 个），用于度启发式
PEERS: Tuple[Tuple[int, ...], ...] = tuple(
    tuple(
        p for p in range(81)
        if p != i and (p // 9 == i // 9 or p % 9 == i % 9 or BOX_OF[p] == BOX_OF[i])
    )
    for i in range(81)
)

STRATEGIES = ("baseline", "mrv", "mrv_deg")
STRATEGY_CN = {
    "baseline": "普通回溯",
    "mrv": "MRV",
    "mrv_deg": "MRV+度启发",
}
DIFFICULTIES = ("简单", "中等", "困难", "极难")


def parse_grid(grid: Sequence[int]) -> List[int]:
    """把 81 长度的整数序列规整化，非法输入直接报错。"""
    if len(grid) != 81:
        raise ValueError(f"题目必须恰好 81 个格子，当前为 {len(grid)} 个")
    out = []
    for v in grid:
        if isinstance(v, str):
            if v in ("0", ".", "x", "X", "*", "_", " "):
                v = 0
            else:
                v = int(v)
        v = int(v)
        if not 0 <= v <= 9:
            raise ValueError(f"非法数字 {v}，只允许 0-9")
        out.append(v)
    return out


def from_string(s: str) -> List[int]:
    """81 字符题目串 -> 整数列表（'.'/'0' 表示空格）。"""
    s = "".join(ch for ch in s if not ch.isspace() and ch not in "|+-")
    return parse_grid([0 if ch in "0.xX*_" else int(ch) for ch in s])


def to_string(grid: Sequence[int]) -> str:
    return "".join(str(v) if v else "." for v in grid)


def format_grid(grid: Sequence[int], marks: str = "") -> str:
    """把盘面打印成带宫线的 9x9 文本。"""
    lines = []
    for r in range(9):
        row = grid[r * 9: (r + 1) * 9]
        cells = [str(v) if v else "." for v in row]
        lines.append(" ".join(cells[0:3]) + " | " + " ".join(cells[3:6]) +
                     " | " + " ".join(cells[6:9]))
        if r in (2, 5):
            lines.append("------+-------+------")
    return "\n".join(lines)


def verify_solution(solution: Sequence[int], puzzle: Sequence[int]) -> bool:
    """是否正解：所有行/列/宫均为 1..9 且与原题目给定数字完全一致。"""
    if len(solution) != 81:
        return False
    for i, clue in enumerate(puzzle):
        if clue and solution[i] != clue:
            return False
    grid = list(solution)
    for r in range(9):
        if set(grid[r * 9:(r + 1) * 9]) != ALL_DIGITS:
            return False
    for c in range(9):
        if set(grid[c::9]) != ALL_DIGITS:
            return False
    for b in range(9):
        br, bc = divmod(b, 3)
        cells = [grid[(br * 3 + i) * 9 + bc * 3 + j] for i in range(3) for j in range(3)]
        if set(cells) != ALL_DIGITS:
            return False
    return True


# ----------------------------------------------------------------------------
# 约束引擎（两种算法共用，保证对比只反映「启发式」本身的效果）
# ----------------------------------------------------------------------------

class Board:
    """数独状态：盘面 + 行/列/宫位掩码 + 未填格子集合。"""

    __slots__ = ("g", "rows", "cols", "boxes", "empty", "pos")

    def __init__(self, grid: Sequence[int]):
        grid = parse_grid(grid)
        self.g = [0] * 81
        self.rows = [0] * 9
        self.cols = [0] * 9
        self.boxes = [0] * 9
        self.empty: List[int] = []       # 仍为空的格子下标（顺序无关紧要）
        self.pos = [-1] * 81             # 下标 -> 在 empty 中的位置，用于 O(1) 删除
        for i, v in enumerate(grid):
            r, c = divmod(i, 9)
            b = BOX_OF[i]
            if v:
                bit = 1 << v
                if (self.rows[r] | self.cols[c] | self.boxes[b]) & bit:
                    raise ValueError(
                        f"题目非法：第 {r + 1} 行第 {c + 1} 列的数字 {v} 与同行/列/宫冲突"
                    )
                self.g[i] = v
                self.rows[r] |= bit
                self.cols[c] |= bit
                self.boxes[b] |= bit
            else:
                self.pos[i] = len(self.empty)
                self.empty.append(i)

    def candidates(self, i: int) -> int:
        """返回格子 i 当前可用数字的位掩码。"""
        r, c = divmod(i, 9)
        return FULL & ~(self.rows[r] | self.cols[c] | self.boxes[BOX_OF[i]])

    def place(self, i: int, d: int) -> None:
        r, c = divmod(i, 9)
        b = BOX_OF[i]
        bit = 1 << d
        self.g[i] = d
        self.rows[r] |= bit
        self.cols[c] |= bit
        self.boxes[b] |= bit
        # 从 empty 中 O(1) 删除（用末尾元素填补空位）
        p = self.pos[i]
        last = self.empty[-1]
        self.empty[p] = last
        self.pos[last] = p
        self.empty.pop()
        self.pos[i] = -1

    def unplace(self, i: int, d: int) -> None:
        r, c = divmod(i, 9)
        b = BOX_OF[i]
        bit = 1 << d
        self.g[i] = 0
        self.rows[r] ^= bit
        self.cols[c] ^= bit
        self.boxes[b] ^= bit
        self.pos[i] = len(self.empty)
        self.empty.append(i)

    def next_empty_from(self, start: int) -> int:
        """普通回溯用：找下标 >= start 的第一个空格，81 表示已填满。"""
        g = self.g
        for i in range(start, 81):
            if g[i] == 0:
                return i
        return 81

    def degree(self, i: int) -> int:
        """度启发式：该格子同行/列/宫中仍为空的邻居个数。"""
        g = self.g
        return sum(1 for p in PEERS[i] if g[p] == 0)

    def select_mrv(self, use_degree: bool = False) -> Tuple[int, int]:
        """MRV：遍历所有空格，选候选数最少者；相同则（可选）按度最大者、行优先打破平局。"""
        best_i, best_mask, best_cnt, best_deg = -1, 0, 10, -1
        for i in self.empty:
            m = self.candidates(i)
            n = popcount(m)
            if n == 0:                       # 出现死局，立即返回剪枝
                return i, 0
            if n < best_cnt:
                best_i, best_mask, best_cnt = i, m, n
                best_deg = self.degree(i) if use_degree else 0
                if n == 1 and not use_degree:
                    break                    # 1 已是最小可能值，无需再遍历
            elif n == best_cnt and use_degree:
                deg = self.degree(i)
                if deg > best_deg or (deg == best_deg and i < best_i):
                    best_i, best_mask, best_deg = i, m, deg
        return best_i, best_mask


class NodeLimitExceeded(Exception):
    """超过本次实验设定的搜索节点预算。"""


@dataclass
class SearchOutcome:
    solved: bool
    grid: List[int]
    nodes: int            # 搜索节点数 = dfs() 调用次数，即搜索树中被展开的状态数
    assignments: int      # 赋值尝试次数（含被回溯撤销的分支）
    status: str           # ok / no_solution / node_limit


def search(grid: Sequence[int], strategy: str = "mrv",
           max_nodes: int = 1_000_000) -> SearchOutcome:
    """核心搜索。baseline 与 mrv* 共用 Board，差异仅在变量选择。"""
    if strategy not in STRATEGIES:
        raise ValueError(f"未知策略 {strategy}，可选 {STRATEGIES}")
    board = Board(grid)
    nodes = 0
    assignments = 0
    status = "no_solution"
    use_degree = strategy == "mrv_deg"

    def dfs_baseline(first: int) -> bool:
        """first = 当前行优先顺序下的第一个空格下标（81 表示完成）。"""
        nonlocal nodes, assignments, status
        nodes += 1
        if nodes > max_nodes:
            raise NodeLimitExceeded
        if first == 81:
            status = "ok"
            return True
        mask = board.candidates(first)
        while mask:
            bit = mask & -mask               # 取最低位，即升序尝试 1..9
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
        if i == -1:                         # 无空格，搜索成功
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


def count_solutions(grid: Sequence[int], limit: int = 2) -> int:
    """统计解的个数（最多数到 limit），用于题库生成阶段的唯一解校验。"""
    board = Board(grid)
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


# ----------------------------------------------------------------------------
# 输入解析
# ----------------------------------------------------------------------------

def _line_to_ints(line: str) -> Optional[List[int]]:
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    for ch in "|+ -":
        s = s.replace(ch, "")
    vals: List[int] = []
    for ch in s:
        if ch in "123456789":
            vals.append(int(ch))
        elif ch in "0.xX*_":
            vals.append(0)
        else:
            return None                     # 非题目行（标题等）
    return vals if len(vals) in (9, 81) else None


def parse_puzzles(text: str) -> List[Dict[str, object]]:
    """从文本中解析出一到多道题（支持 9 行式、81 字符单行式、注释、分隔符）。"""
    puzzles: List[Dict[str, object]] = []
    rows: List[int] = []
    pending_name = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            if "name=" in line:
                pending_name = line.split("name=", 1)[1].strip()
            continue
        vals = _line_to_ints(raw)
        if vals is None:
            continue
        if len(vals) == 81:
            puzzles.append({"name": pending_name or f"题目{len(puzzles) + 1}", "grid": vals})
            pending_name = ""
            continue
        rows.extend(vals)
        if len(rows) == 81:
            puzzles.append({"name": pending_name or f"题目{len(puzzles) + 1}", "grid": rows})
            rows = []
            pending_name = ""
    if rows:
        raise ValueError(f"末尾剩余 {len(rows)} 个格子，不足 81（题目不完整）")
    if not puzzles:
        raise ValueError("未从输入中解析到任何数独题目")
    return puzzles


# ----------------------------------------------------------------------------
# 内置题库（10 题，4 个难度；均由完整盘面挖空 + 唯一解校验生成，
# 难度按「普通回溯所需搜索节点数」标定，见实验报告）
# ----------------------------------------------------------------------------

BUILTIN_PUZZLES: List[Dict[str, object]] = [
    {"id": "E1", "difficulty": "简单", "grid":
     "29347168.......3.9.56..2......8964...8..43...3241...6.5..62914...2.1...74....5..."},  # 36 已知数 / baseline 51 节点 / MRV 46 节点
    {"id": "E2", "difficulty": "简单", "grid":
     "239..6..44.5...7...76..5.9...8...9.7...7..6....2168...5......7..43......6..58...."},  # 28 已知数 / baseline 302 节点 / MRV 75 节点
    {"id": "M1", "difficulty": "中等", "grid":
     ".738..2........8.6..5.4.........2.91...39..7....5..4.26.8..3....3..15.......8.9.."},  # 25 已知数 / baseline 2,124 节点 / MRV 125 节点
    {"id": "M2", "difficulty": "中等", "grid":
     "6.1.....8.5.......2..46..7..1....46.8.23...9143.........4.1..89.....8...7..2....."},  # 25 已知数 / baseline 5,516 节点 / MRV 124 节点
    {"id": "M3", "difficulty": "中等", "grid":
     "92............3.1..874...9...4172.6.....6.....5...4....6......72.....5.3..5...18."},  # 24 已知数 / baseline 16,106 节点 / MRV 69 节点
    {"id": "H1", "difficulty": "困难", "grid":
     "..9...86..5.7.......6.....2..3.5....6....2..1.75.....9...8..1.3.9..2..75.1..7...."},  # 24 已知数 / baseline 50,760 节点 / MRV 140 节点
    {"id": "H2", "difficulty": "困难", "grid":
     "...62.4...9.....5..56.7...1..........8....743..7.5.26.61.9........3...1..73.....4"},  # 25 已知数 / baseline 75,745 节点 / MRV 240 节点
    {"id": "H3", "difficulty": "困难", "grid":
     "...27.........4.65.....93..4..........8..6..4.6..27.89.5.1.2..61......3...9..5.4."},  # 25 已知数 / baseline 144,717 节点 / MRV 231 节点
    {"id": "X1", "difficulty": "极难", "grid":
     ".62.73.9....84.......6...3.296.....................175.4...1.......96....2.73.96."},  # 24 已知数 / baseline 超 120 万节点 / MRV 723 节点
    {"id": "X2", "difficulty": "极难", "grid":
     ".........3.....7.6.14..9....8...2....698.....2......7385..1436...7...........65.."},  # 23 已知数 / baseline 超 120 万节点 / MRV 146 节点
]


def builtin_as_grid(item: Dict[str, object]) -> List[int]:
    return from_string(str(item["grid"]))


# ----------------------------------------------------------------------------
# 计时与实验
# ----------------------------------------------------------------------------

def measure(grid: Sequence[int], strategy: str, max_nodes: int,
           min_total: float = 0.06, max_repeats: int = 60,
           max_total: float = 1.5) -> Tuple[float, SearchOutcome]:
    """重复求解取单次平均耗时(ms)；自适应重复次数以抑制计时噪声。"""
    t0 = time.perf_counter()
    out = search(grid, strategy, max_nodes)
    single = max(time.perf_counter() - t0, 1e-9)

    if single < 0.02:
        reps = min(max_repeats, max(3, int(min_total / single)))
    else:
        reps = 3
    if single * reps > max_total:
        reps = max(1, int(max_total / single))

    total = 0.0
    for _ in range(reps):
        t = time.perf_counter()
        out = search(grid, strategy, max_nodes)
        total += time.perf_counter() - t
    return total / reps * 1000.0, out


@dataclass
class Record:
    puzzle_id: str
    difficulty: str
    blanks: int
    clues: int
    strategy: str
    time_ms: float
    nodes: int
    assignments: int
    solved: bool
    correct: bool
    status: str


def solve_and_record(grid: Sequence[int], strategy: str, max_nodes: int,
                      puzzle_id: str = "-", difficulty: str = "-") -> Record:
    t, out = measure(grid, strategy, max_nodes)
    correct = bool(out.solved and verify_solution(out.grid, grid))
    return Record(
        puzzle_id=puzzle_id,
        difficulty=difficulty,
        blanks=81 - sum(1 for v in grid if v),
        clues=sum(1 for v in grid if v),
        strategy=strategy,
        time_ms=round(t, 4),
        nodes=out.nodes,
        assignments=out.assignments,
        solved=out.solved,
        correct=correct,
        status=out.status,
    )


def run_experiment(max_nodes: int = 1_000_000,
                   strategies: Sequence[str] = ("baseline", "mrv", "mrv_deg"),
                   csv_path: str = "实验结果对比表.csv") -> List[Record]:
    records: List[Record] = []
    print(f"开始对比实验：{len(BUILTIN_PUZZLES)} 道题 × {len(strategies)} 种算法，"
          f"节点预算 = {max_nodes:,} 节点/题\n", flush=True)
    for item in BUILTIN_PUZZLES:
        grid = builtin_as_grid(item)
        pid = str(item["id"])
        diff = str(item["difficulty"])
        for s in strategies:
            rec = solve_and_record(grid, s, max_nodes, pid, diff)
            records.append(rec)
            print(f"  {pid:<3} {diff:<4} {STRATEGY_CN[s]:<12} "
                  f"{rec.time_ms:>10.3f} ms  {rec.nodes:>10,} 节点  "
                  f"{'正解' if rec.correct else rec.status}", flush=True)
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(asdict(records[0]).keys()))
        writer.writeheader()
        for r in records:
            writer.writerow(asdict(r))
    print(f"\n长表已导出：{csv_path}")
    return records


def _avg(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def print_summary(records: Sequence[Record], max_nodes: int) -> str:
    """打印并返回一个 Markdown 格式的对比表（按题目 + 按难度汇总）。"""
    by_key = {(r.puzzle_id, r.strategy): r for r in records}
    puzzles = [str(p["id"]) for p in BUILTIN_PUZZLES]
    meta = {str(p["id"]): p for p in BUILTIN_PUZZLES}
    lines: List[str] = []

    lines.append("### 表 1  逐题对比（budget = %s 节点）\n" % f"{max_nodes:,}")
    lines.append("| 题号 | 难度 | 空格 | 普通回溯耗时(ms) | MRV耗时(ms) | MRV+度(ms) "
                 "| 加速比(回溯/MRV) | 普通回溯节点 | MRV节点 | 节点缩减率 | 正解(回溯/MRV) |")
    lines.append("|:--|:--|--:|--:|--:|--:|--:|--:|--:|--:|:--:|")
    for pid in puzzles:
        b = by_key.get((pid, "baseline"))
        m = by_key.get((pid, "mrv"))
        d = by_key.get((pid, "mrv_deg"))
        if not (b and m):
            continue
        speed = (f"{b.time_ms / m.time_ms:.1f}×" if m.time_ms > 0 and b.solved
                else (f"≥{b.time_ms / m.time_ms:.0f}×*" if m.time_ms > 0 else "-"))
        reduct = f"{(1 - m.nodes / b.nodes) * 100:.2f}%" if b.nodes else "-"
        ok = f"{'✓' if b.correct else '✗'}/{'✓' if m.correct else '✗'}"
        dtime = f"{d.time_ms:.3f}" if d else "-"
        lines.append(
            f"| {pid} | {meta[pid]['difficulty']} | {b.blanks} | {b.time_ms:.3f} | "
            f"{m.time_ms:.3f} | {dtime} | {speed} | {b.nodes:,} | "
            f"{m.nodes:,} | {reduct} | {ok} |"
        )
    lines.append("\n> `*` 普通回溯在节点预算内未求解，其耗时为「达到预算上限」的时间，"
                 "故加速比与节点缩减率均为下界；`✗/✓` 表示普通回溯未求解而 MRV 求得正解。\n")

    lines.append("### 表 2  分难度汇总（平均值 / 求解成功率）\n")
    lines.append("| 难度 | 题数 | 普通回溯平均耗时(ms) | MRV平均耗时(ms) | 平均加速比 "
                 "| 平均节点缩减率 | 普通回溯成功率 | MRV成功率 |")
    lines.append("|:--|--:|--:|--:|--:|--:|--:|--:|")
    for diff in DIFFICULTIES:
        rows = [r for r in records if r.difficulty == diff]
        if not rows:
            continue
        bs = [by_key[(str(p["id"]), "baseline")] for p in BUILTIN_PUZZLES
              if p["difficulty"] == diff and (str(p["id"]), "baseline") in by_key]
        ms = [by_key[(str(p["id"]), "mrv")] for p in BUILTIN_PUZZLES
              if p["difficulty"] == diff and (str(p["id"]), "mrv") in by_key]
        # 未求解的普通回溯耗时是「撞上预算上限」的时间，只能给出加速比下界
        speedups = [(b.time_ms / m.time_ms, b.solved) for b, m in zip(bs, ms)
                    if m.time_ms > 0]
        lower_bound = any(not solved for _, solved in speedups)
        sp_text = (("≥" if lower_bound else "") +
                   f"{_avg([v for v, _ in speedups]):.1f}×") if speedups else "-"
        reducts = [(1 - m.nodes / b.nodes) * 100 for b, m in zip(bs, ms) if b.nodes]
        sr_b = sum(1 for r in bs if r.solved) / len(bs) * 100 if bs else 0
        sr_m = sum(1 for r in ms if r.solved) / len(ms) * 100 if ms else 0
        lines.append(
            f"| {diff} | {len(bs)} | {_avg([r.time_ms for r in bs]):.3f} | "
            f"{_avg([r.time_ms for r in ms]):.3f} | {sp_text} | "
            f"{(_avg(reducts) if reducts else 0):.2f}% | {sr_b:.0f}% | {sr_m:.0f}% |"
        )
    all_b = [r for r in records if r.strategy == "baseline"]
    all_m = [r for r in records if r.strategy == "mrv"]
    lines.append(
        f"| **总计** | {len(BUILTIN_PUZZLES)} | {_avg([r.time_ms for r in all_b]):.3f} | "
        f"{_avg([r.time_ms for r in all_m]):.3f} | - | - | "
        f"{sum(1 for r in all_b if r.solved) / len(all_b) * 100:.0f}% | "
        f"{sum(1 for r in all_m if r.solved) / len(all_m) * 100:.0f}% |"
    )

    # 表 3：叠加「度启发式」后的边际效果（MRV 与 MRV+度启发对比）
    ds = [by_key[(str(p["id"]), "mrv_deg")] for p in BUILTIN_PUZZLES
          if (str(p["id"]), "mrv_deg") in by_key]
    if ds and len(ds) == len(puzzles):
        lines.append("\n### 表 3  额外叠加度启发式的边际效果（MRV vs MRV+度）\n")
        lines.append("| 难度 | 题数 | MRV平均节点 | MRV+度平均节点 | 节点变化 "
                     "| MRV平均耗时(ms) | MRV+度平均耗时(ms) | 耗时变化 |")
        lines.append("|:--|--:|--:|--:|--:|--:|--:|--:|")
        for diff in DIFFICULTIES:
            ids = [str(p["id"]) for p in BUILTIN_PUZZLES if p["difficulty"] == diff]
            mm = [by_key[(i, "mrv")] for i in ids if (i, "mrv") in by_key]
            dd = [by_key[(i, "mrv_deg")] for i in ids if (i, "mrv_deg") in by_key]
            if not (mm and dd):
                continue
            an, dn = _avg([r.nodes for r in mm]), _avg([r.nodes for r in dd])
            at, dt = _avg([r.time_ms for r in mm]), _avg([r.time_ms for r in dd])
            lines.append(
                f"| {diff} | {len(mm)} | {an:.0f} | {dn:.0f} | "
                f"{(dn / an - 1) * 100:+.1f}% | {at:.3f} | {dt:.3f} | "
                f"{(dt / at - 1) * 100:+.1f}% |"
            )
        an = _avg([r.nodes for r in all_m]); dn = _avg([r.nodes for r in ds])
        at = _avg([r.time_ms for r in all_m]); dt = _avg([r.time_ms for r in ds])
        lines.append(
            f"| **总计** | {len(ds)} | {an:.0f} | {dn:.0f} | "
            f"{(dn / an - 1) * 100:+.1f}% | {at:.3f} | {dt:.3f} | "
            f"{(dt / at - 1) * 100:+.1f}% |"
        )
    table = "\n".join(lines)
    print("\n" + table)
    return table


# ----------------------------------------------------------------------------
# 命令行
# ----------------------------------------------------------------------------

def print_answer(name: str, grid: Sequence[int], strategy: str,
                 max_nodes: int) -> None:
    t0 = time.perf_counter()
    out = search(grid, strategy, max_nodes)
    elapsed = (time.perf_counter() - t0) * 1000
    print(f"\n===== {name} | {STRATEGY_CN[strategy]} =====")
    if out.solved:
        print(format_grid(out.grid))
        print(f"答案串: {to_string(out.grid)}")
        print(f"是否正解: {'是' if verify_solution(out.grid, grid) else '否'} | "
              f"搜索节点: {out.nodes:,} | 赋值尝试: {out.assignments:,} | "
              f"耗时: {elapsed:.3f} ms")
    else:
        print(f"未求解（{out.status}）；搜索节点 {out.nodes:,}，耗时 {elapsed:.3f} ms")


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="基于回溯搜索与 MRV 启发式的数独求解器（含对比实验）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("命令行示例")[-1] if __doc__ else "",
    )
    ap.add_argument("--solve", metavar="FILE", help="读入题目文件并输出答案；'-' 表示 stdin")
    ap.add_argument("--puzzle", metavar="STR", help="直接给定 81 字符题目串")
    ap.add_argument("--algorithm", choices=STRATEGIES, default="mrv",
                    help="求解算法（默认 mrv）")
    ap.add_argument("--max-nodes", type=int, default=1_000_000,
                    help="单题搜索节点预算（默认 1000000）")
    ap.add_argument("--list", action="store_true", help="列出内置题库")
    ap.add_argument("--demo", action="store_true", help="演示解一道内置题")
    ap.add_argument("--experiment", action="store_true", help="运行完整对比实验")
    ap.add_argument("--out", default="实验结果对比表.csv", help="实验 CSV 输出路径")
    ap.add_argument("--strategies", default=",".join(STRATEGIES),
                    help="参与实验的算法，逗号分隔")
    args = ap.parse_args(argv)

    if args.experiment:
        strategies = tuple(s.strip() for s in args.strategies.split(",") if s.strip())
        for s in strategies:
            if s not in STRATEGIES:
                ap.error(f"未知算法 {s}")
        records = run_experiment(args.max_nodes, strategies, args.out)
        print_summary(records, args.max_nodes)
        return 0

    if args.list:
        print(f"内置题库共 {len(BUILTIN_PUZZLES)} 道题：")
        for p in BUILTIN_PUZZLES:
            g = builtin_as_grid(p)
            print(f"\n[{p['id']}] {p['difficulty']}  已知数 {sum(1 for v in g if v)}  "
                  f"空格 {81 - sum(1 for v in g if v)}")
            print(format_grid(g))
        return 0

    if args.solve:
        text = sys.stdin.read() if args.solve == "-" else open(
            args.solve, "r", encoding="utf-8-sig").read()
        puzzles = parse_puzzles(text)
    elif args.puzzle:
        puzzles = [{"name": "命令行题目", "grid": from_string(args.puzzle)}]
    else:
        # 未指定输入源时默认演示内置题库第 1 题
        p = BUILTIN_PUZZLES[0]
        puzzles = [{"name": f"内置题 {p['id']}（{p['difficulty']}）",
                    "grid": builtin_as_grid(p)}]

    for p in puzzles:
        print_answer(str(p["name"]), parse_grid(p["grid"]),
                     args.algorithm, args.max_nodes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
