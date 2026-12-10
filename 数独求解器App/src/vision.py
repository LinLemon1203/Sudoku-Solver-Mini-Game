# -*- coding: utf-8 -*-
"""
数独题目图片自动识别模块（numpy + Pillow，零外部模型）
======================================================
流程：
  灰度化 -> Otsu 自适应二值 -> 行/列投影检测 10 条等间距网格线（失败则整图九等分兜底）
  -> 切出 81 格并去掉边框 -> 判断空格 -> 数字外接框归一化到 28x28
  -> 与「预生成的多字体数字模板库」做带位移对齐的余弦相似度匹配 -> 输出 9x9 盘面 + 每格信心度

数字模板由 make_templates.py 用系统字体离线生成并打包进 exe（digit_templates.npz），
运行时不依赖任何字体文件。识别结果在界面上可人工修正，兼顾准确率与鲁棒性。
"""
from __future__ import annotations

import base64
import io
import os
import sys
from typing import Dict, List, Optional, Tuple, Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

CELL_PX = 28          # 归一化画布边长
_LIB_CACHE: Dict[str, Tuple[np.ndarray, np.ndarray]] = {}


def resource_path(rel: str) -> str:
    """兼容源码运行与 PyInstaller 打包（资源在 sys._MEIPASS）。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def load_templates(path: Optional[str] = None) -> Tuple[np.ndarray, np.ndarray]:
    """返回 (templates, labels)：templates 形状 (N, 28, 28) float32，labels 形状 (N,)。"""
    path = path or resource_path("digit_templates.npz")
    if path not in _LIB_CACHE:
        d = np.load(path)
        T = d["templates"].astype(np.float32)
        L = d["labels"].astype(np.int64)
        _LIB_CACHE[path] = (T, L)
    return _LIB_CACHE[path]


# ----------------------------------------------------------------------------
# 图像预处理
# ----------------------------------------------------------------------------

def _to_gray(img_bytes: bytes, max_side: int = 1000) -> Image.Image:
    im = Image.open(io.BytesIO(img_bytes))
    # 透明图先合成到白底
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        bg.alpha_composite(rgba)
        im = bg.convert("L")
    else:
        im = im.convert("L")
    w, h = im.size
    if max(w, h) > max_side:
        s = max_side / max(w, h)
        im = im.resize((max(1, int(w * s)), max(1, int(h * s))), Image.Resampling.LANCZOS)
    elif max(w, h) < 360:
        s = 540 / max(w, h)
        im = im.resize((max(1, int(w * s)), max(1, int(h * s))), Image.Resampling.LANCZOS)
    return im


def _otsu_threshold(arr: np.ndarray) -> int:
    hist = np.bincount(arr.ravel(), minlength=256).astype(np.float64)
    total = arr.size
    sum_all = float(np.dot(np.arange(256), hist))
    w0 = 0.0
    sum0 = 0.0
    best = -1.0
    thr = 127
    for t in range(256):
        w0 += hist[t]
        if w0 == 0:
            continue
        w1 = total - w0
        if w1 == 0:
            break
        sum0 += t * hist[t]
        m0 = sum0 / w0
        m1 = (sum_all - sum0) / w1
        var = w0 * w1 * (m0 - m1) ** 2
        if var > best:
            best = var
            thr = t
    return thr


def _binarize(gray: np.ndarray) -> np.ndarray:
    """返回 bool 前景掩码（True = 笔画/网格线）。自动适配深色背景截图。"""
    thr = _otsu_threshold(gray)
    dark_ratio = float((gray < thr).mean())
    ink = (gray > thr) if dark_ratio > 0.5 else (gray < thr)
    return ink


# ----------------------------------------------------------------------------
# 网格线检测
# ----------------------------------------------------------------------------

def _projection_centers(proj: np.ndarray, thresh: float) -> List[float]:
    """把投影中连续超阈值的段合并，返回各段中心坐标。"""
    mask = proj >= thresh
    centers: List[float] = []
    n = len(mask)
    i = 0
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]:
                j += 1
            centers.append((i + j - 1) / 2.0)
            i = j
        else:
            i += 1
    return centers


def _fit_equidistant(centers: List[float], target: int, length: int
                     ) -> Optional[List[float]]:
    """RANSAC 式等间距拟合：从候选中心里找出最像 target 条等距线的一组。"""
    if len(centers) < 4:
        return None
    cs = np.array(centers, dtype=float)
    best = None
    lo_step = length / (target * 2.2)
    hi_step = length / (target - 2.0)
    for i in range(len(cs)):
        for j in range(i + 1, len(cs)):
            for k in range(1, target):
                step = (cs[j] - cs[i]) / k
                if step < lo_step or step > hi_step:
                    continue
                for p in range(0, target - k):
                    start = cs[i] - p * step
                    if start < -step * 0.6 or start + (target - 1) * step > length + step * 0.6:
                        continue
                    ideal = start + np.arange(target) * step
                    tol = 0.28 * step
                    support = 0
                    err = 0.0
                    for q in ideal:
                        d = float(np.min(np.abs(cs - q)))
                        if d < tol:
                            support += 1
                            err += d
                    score = support * 1000.0 - err
                    if best is None or score > best[0]:
                        best = (score, start, step, support)
    if best and best[3] >= max(6, int(target * 0.7)):
        return list(best[1] + np.arange(target) * best[2])
    return None


def _detect_lines(proj: np.ndarray, length: int, target: int = 10
                  ) -> Optional[List[float]]:
    hi = float(np.percentile(proj, 99))
    base = float(np.median(proj))
    thresh = max(0.32 * hi, base + 0.32 * (hi - base), 0.12)
    centers = _projection_centers(proj, thresh)
    # 最理想：恰好 10 条，且间距均匀
    if len(centers) == target:
        steps = np.diff(np.array(centers))
        if steps.min() > 0 and float(np.std(steps) / np.mean(steps)) < 0.20:
            return centers
    fit = _fit_equidistant(centers, target, length)
    if fit is not None:
        return fit
    # 候选过多（例如数字行被误判）时，退化为取最外侧等分
    if len(centers) >= target:
        return list(np.linspace(centers[0], centers[-1], target))
    return None


def _fallback_grid(ink: np.ndarray, W: int, H: int
                   ) -> Tuple[List[float], List[float]]:
    """线检测失败：用前景外接框（或整图）九等分。"""
    ys, xs = np.where(ink)
    if len(xs) and (xs.max() - xs.min()) * (ys.max() - ys.min()) > 0.55 * W * H:
        x0, x1 = float(xs.min()), float(xs.max() + 1)
        y0, y1 = float(ys.min()), float(ys.max() + 1)
        # 轻微外扩，避免切掉最外侧数字的边缘
        px = (x1 - x0) * 0.01
        py = (y1 - y0) * 0.01
        x0, x1, y0, y1 = x0 - px, x1 + px, y0 - py, y1 + py
    else:
        x0, x1, y0, y1 = 0.0, float(W), 0.0, float(H)
    return list(np.linspace(x0, x1, 10)), list(np.linspace(y0, y1, 10))


def _split_cells(ink: np.ndarray, xs: List[float], ys: List[float]
                 ) -> List[List[np.ndarray]]:
    H, W = ink.shape
    cells: List[List[np.ndarray]] = []
    for r in range(9):
        row: List[np.ndarray] = []
        for c in range(9):
            x0 = max(0, int(xs[c])); x1 = min(W, int(xs[c + 1]))
            y0 = max(0, int(ys[r])); y1 = min(H, int(ys[r + 1]))
            if x1 <= x0 or y1 <= y0:
                row.append(np.zeros((1, 1), bool))
                continue
            mx = max(1, int((x1 - x0) * 0.13))
            my = max(1, int((y1 - y0) * 0.13))
            cell = ink[y0 + my:y1 - my, x0 + mx:x1 - mx]
            row.append(cell)
        cells.append(row)
    return cells


# ----------------------------------------------------------------------------
# 数字归一化与模板匹配
# ----------------------------------------------------------------------------

def normalize_digit(ink_bool: np.ndarray, size: int = CELL_PX, pad: int = 3) -> np.ndarray:
    """把单格前景裁剪数字外接框、等比缩放居中到 size x size，并做轻微模糊。"""
    ys, xs = np.where(ink_bool)
    if len(xs) == 0:
        return np.zeros((size, size), np.float32)
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    crop = (ink_bool[y0:y1 + 1, x0:x1 + 1].astype(np.uint8)) * 255
    im = Image.fromarray(crop, mode="L")
    avail = size - 2 * pad
    scale = min(avail / crop.shape[1], avail / crop.shape[0])
    nw = max(1, int(round(crop.shape[1] * scale)))
    nh = max(1, int(round(crop.shape[0] * scale)))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("L", (size, size), 0)
    canvas.paste(im, ((size - nw) // 2, (size - nh) // 2))
    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    blurred = np.asarray(
        Image.fromarray((arr * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.55)),
        dtype=np.float32) / 255.0
    return blurred


def _match_digit(norm: np.ndarray, templates: np.ndarray, labels: np.ndarray
                 ) -> Tuple[int, float, float]:
    """返回 (数字, 信心度=最高余弦相似度, 与第二名的差值)。含 ±1px 位移对齐。"""
    T = templates.reshape(len(templates), -1)
    Tn = T / (np.linalg.norm(T, axis=1, keepdims=True) + 1e-8)
    per_digit_best: Dict[int, float] = {}
    shifts = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)]
    for dy, dx in shifts:
        v = np.roll(np.roll(norm, dy, axis=0), dx, axis=1)
        a = v.ravel()
        a = a / (np.linalg.norm(a) + 1e-8)
        sims = Tn @ a
        for lab, s in zip(labels, sims):
            lab = int(lab)
            if s > per_digit_best.get(lab, -1.0):
                per_digit_best[lab] = float(s)
    ranked = sorted(per_digit_best.items(), key=lambda kv: -kv[1])
    top_lab, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    return top_lab, top, top - second


def _cell_to_digit(cell: np.ndarray, templates: np.ndarray, labels: np.ndarray
                   ) -> Tuple[int, float, float]:
    if cell.size == 0:
        return 0, 1.0, 1.0
    h, w = cell.shape
    ink_count = int(cell.sum())
    if ink_count < max(6, int(0.010 * cell.size)):
        return 0, 1.0, 1.0
    ys, xs = np.where(cell)
    bw = int(xs.max() - xs.min() + 1)
    bh = int(ys.max() - ys.min() + 1)
    # 太小：多为残留网格线或噪点，判为空格
    if bw < 0.16 * w or bh < 0.16 * h:
        return 0, 0.9, 1.0
    norm = normalize_digit(cell)
    return _match_digit(norm, templates, labels)


# ----------------------------------------------------------------------------
# 可视化调试图
# ----------------------------------------------------------------------------

def _draw_debug(gray_im: Image.Image, xs: List[float], ys: List[float],
                grid: List[List[int]], conf: List[List[float]]) -> str:
    rgb = gray_im.convert("RGB")
    dr = ImageDraw.Draw(rgb)
    for x in xs:
        dr.line([(x, ys[0]), (x, ys[-1])], fill=(255, 70, 70), width=1)
    for y in ys:
        dr.line([(xs[0], y), (xs[-1], y)], fill=(255, 70, 70), width=1)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 15)
    except Exception:
        font = ImageFont.load_default()
    for r in range(9):
        for c in range(9):
            v = grid[r][c]
            if v:
                cx = (xs[c] + xs[c + 1]) / 2.0
                cy = (ys[r] + ys[r + 1]) / 2.0
                color = (0, 235, 120) if conf[r][c] >= 0.55 else (255, 195, 0)
                dr.text((cx + 3, cy + 2), str(v), fill=color, font=font)
    buf = io.BytesIO()
    rgb.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _conflict_cells(grid: List[List[int]]) -> List[List[int]]:
    """返回违反行/列/宫唯一性的格子坐标（识别可能出错），供界面高亮。"""
    bad: List[List[int]] = []
    for r in range(9):
        for c in range(9):
            v = grid[r][c]
            if not v:
                continue
            conflict = False
            for k in range(9):
                if k != c and grid[r][k] == v:
                    conflict = True
                if k != r and grid[k][c] == v:
                    conflict = True
            br, bc = 3 * (r // 3), 3 * (c // 3)
            for i in range(br, br + 3):
                for j in range(bc, bc + 3):
                    if (i != r or j != c) and grid[i][j] == v:
                        conflict = True
            if conflict:
                bad.append([r, c])
    return bad


# ----------------------------------------------------------------------------
# 对外主入口
# ----------------------------------------------------------------------------

def recognize(img_bytes: bytes, template_path: Optional[str] = None,
              with_debug: bool = True) -> Dict[str, Any]:
    templates, labels = load_templates(template_path)
    gray_im = _to_gray(img_bytes)
    gray = np.asarray(gray_im, dtype=np.uint8)
    ink = _binarize(gray)
    H, W = ink.shape
    row_proj = ink.mean(axis=1)
    col_proj = ink.mean(axis=0)
    xs = _detect_lines(col_proj, W)
    ys = _detect_lines(row_proj, H)
    method = "网格线检测"
    if xs is None or ys is None:
        xs, ys = _fallback_grid(ink, W, H)
        method = "整图九等分（未检出网格线）"

    cells = _split_cells(ink, xs, ys)
    grid = [[0] * 9 for _ in range(9)]
    conf = [[1.0] * 9 for _ in range(9)]
    margins = [[1.0] * 9 for _ in range(9)]
    for r in range(9):
        for c in range(9):
            d, cf, mg = _cell_to_digit(cells[r][c], templates, labels)
            grid[r][c], conf[r][c], margins[r][c] = d, cf, mg

    clues = sum(1 for row in grid for v in row if v)
    low_conf = [[r, c] for r in range(9) for c in range(9)
                if grid[r][c] and (conf[r][c] < 0.55 or margins[r][c] < 0.025)]
    conflicts = _conflict_cells(grid)
    flat = [grid[r][c] for r in range(9) for c in range(9)]

    msgs = [f"识别完成（{method}），共识别到 {clues} 个已知数。"]
    if low_conf or conflicts:
        msgs.append(f"有 {len(set(map(tuple, low_conf)) | set(map(tuple, conflicts)))} 个格子"
                    "置信度较低或存在冲突（界面中已标黄），请核对后手动修正。")
    msgs.append("提示：黄色格子多为识别不确定处，点击格子即可用数字键盘改正。")

    result: Dict[str, Any] = {
        "success": True,
        "grid": grid,
        "flat": flat,
        "clues": clues,
        "confidence": conf,
        "margin": margins,
        "low_conf": low_conf,
        "conflicts": conflicts,
        "method": method,
        "lines_x": [round(float(v), 1) for v in xs],
        "lines_y": [round(float(v), 1) for v in ys],
        "message": "  ".join(msgs),
    }
    if with_debug:
        try:
            result["debug_image"] = _draw_debug(gray_im, xs, ys, grid, conf)
        except Exception:
            result["debug_image"] = ""
    return result


def recognize_base64(b64: str, **kw: Any) -> Dict[str, Any]:
    if "," in b64 and b64.strip().startswith("data:"):
        b64 = b64.split(",", 1)[1]
    return recognize(base64.b64decode(b64), **kw)


if __name__ == "__main__":
    # 简单命令行自测：python vision.py <图片路径>
    if len(sys.argv) > 1:
        with open(sys.argv[1], "rb") as f:
            res = recognize(f.read())
        print(res["message"])
        for r in range(9):
            print(" ".join(str(v) if v else "." for v in res["grid"][r]))
    else:
        print("用法：python vision.py <图片路径>")
