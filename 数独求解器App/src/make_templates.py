# -*- coding: utf-8 -*-
"""
开发期脚本（不打包进 exe）：
1) 用系统 TrueType 字体渲染 1-9，生成多字体/多字号的数字模板库 digit_templates.npz；
2) 生成几张标准数独题目图片，用于自测 vision.recognize 的识别准确率。

模板库会被打包进 exe，识别时无需任何字体文件。
"""
from __future__ import annotations

import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vision import normalize_digit, recognize, CELL_PX  # noqa: E402

FONTS_DIR = "C:/Windows/Fonts"
HERE = os.path.dirname(os.path.abspath(__file__))

# 尽量覆盖常见印刷体；运行时只打包生成的 npz，不打包字体本身
FONT_FILES = [
    "arial.ttf", "arialbd.ttf", "arialbi.ttf", "ariali.ttf",
    "calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibril.ttf", "calibrili.ttf", "calibriz.ttf",
    "consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf",
    "segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuil.ttf", "segoeuiz.ttf",
    "segoepr.ttf", "segoeprb.ttf", "segoesc.ttf", "segoescb.ttf",
    "tahoma.ttf", "tahomabd.ttf",
    "verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf",
    "times.ttf", "timesbd.ttf", "timesbi.ttf", "timesi.ttf",
    "georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf",
    "trebuc.ttf", "trebucbd.ttf", "trebucbi.ttf", "trebucit.ttf",
    "cour.ttf", "courbd.ttf", "courbi.ttf", "couri.ttf",
    "comic.ttf", "comicbd.ttf",
    "impact.ttf", "cambria.ttc", "constan.ttf", "corbel.ttf", "candara.ttf",
]
SIZES = [40, 48, 56, 64, 76]

# 自测用的一道经典数独题（唯一解）
TEST_PUZZLE = ("530070000600195000098000060800060003400803001"
               "700020006060000280000419005000080079")


def available_fonts() -> list:
    out = []
    for name in FONT_FILES:
        p = os.path.join(FONTS_DIR, name)
        if os.path.isfile(p):
            out.append(p)
    return out


def render_glyph(font_path: str, size: int, ch: str) -> np.ndarray:
    canvas = Image.new("L", (size * 2, size * 2), 0)
    dr = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(font_path, size)
    dr.text((size // 2, size // 3), ch, fill=255, font=font)
    arr = np.asarray(canvas, dtype=np.uint8)
    return arr > 100


def build_templates(out_path: str) -> None:
    fonts = available_fonts()
    templates = []
    labels = []
    for fp in fonts:
        for size in SIZES:
            for d in range(1, 10):
                ink = render_glyph(fp, size, str(d))
                # 过滤渲染失败的空字形
                if ink.sum() < 8:
                    continue
                templates.append(normalize_digit(ink))
                labels.append(d)
    T = np.asarray(templates, dtype=np.float32)
    L = np.asarray(labels, dtype=np.int64)
    np.savez_compressed(out_path, templates=T, labels=L)
    print(f"字体 {len(fonts)} 个 / 字号 {len(SIZES)} 档 -> 模板 {len(L)} 个，"
          f"形状 {T.shape}，已保存 {out_path}  "
          f"({os.path.getsize(out_path) / 1024:.0f} KB)")


def make_test_image(puzzle: str, path: str, font_path: str,
                    cell: int = 64, dark: bool = False) -> None:
    N = 9 * cell
    bg = 30 if dark else 255
    fg = 235 if dark else 0
    line = 200 if dark else 0
    img = Image.new("L", (N, N), bg)
    dr = ImageDraw.Draw(img)
    font = ImageFont.truetype(font_path, int(cell * 0.60))
    for i, ch in enumerate(puzzle):
        if ch in "123456789":
            r, c = divmod(i, 9)
            dr.text((c * cell + cell / 2, r * cell + cell / 2), ch,
                    fill=fg, font=font, anchor="mm")
    for k in range(10):
        w = 3 if k % 3 == 0 else 1
        dr.line([(k * cell, 0), (k * cell, N)], fill=line, width=w)
        dr.line([(0, k * cell), (N, k * cell)], fill=line, width=w)
    img.convert("RGB").save(path)
    print(f"测试图已生成：{path}  (font={os.path.basename(font_path)}, cell={cell}, dark={dark})")


def self_test(images) -> None:
    truth = [0 if ch in "0." else int(ch) for ch in TEST_PUZZLE]
    for path in images:
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as f:
            res = recognize(f.read())
        got = res["flat"]
        hit = sum(1 for a, b in zip(truth, got) if a == b)
        clue_idx = [i for i, v in enumerate(truth) if v]
        clue_hit = sum(1 for i in clue_idx if truth[i] == got[i])
        print(f"\n--- {os.path.basename(path)} --- {res['message']}")
        for r in range(9):
            print("  " + " ".join(str(v) if v else "." for v in res["grid"][r]))
        print(f"  全 81 格匹配 {hit}/81；已知数 {len(clue_idx)} 个中识别正确 {clue_hit} 个 "
              f"({clue_hit / len(clue_idx) * 100:.1f}%)；方法={res['method']}")


def main() -> int:
    npz = os.path.join(HERE, "digit_templates.npz")
    build_templates(npz)

    fonts = available_fonts()
    # 测试 1：模板集内字体（arial）
    arial = os.path.join(FONTS_DIR, "arial.ttf")
    calibri = os.path.join(FONTS_DIR, "calibrib.ttf")
    # 测试 2：换字体 + 换格子尺寸
    # 测试 3：尽量用模板集之外的字体（黑体 simhei），检验泛化
    simhei = os.path.join(FONTS_DIR, "simhei.ttf")
    extra_candidates = [simhei, os.path.join(FONTS_DIR, "msyh.ttc"),
                        os.path.join(FONTS_DIR, "bahnschrift.ttf"),
                        os.path.join(FONTS_DIR, "cambriab.ttf")]
    extra = next((p for p in extra_candidates if os.path.isfile(p)), calibri)

    imgs = []
    p1 = os.path.join(HERE, "test_arial.png")
    p2 = os.path.join(HERE, "test_calibri.png")
    p3 = os.path.join(HERE, "test_extra.png")
    p4 = os.path.join(HERE, "test_dark.png")
    make_test_image(TEST_PUZZLE, p1, arial, 64)
    make_test_image(TEST_PUZZLE, p2, calibri, 56)
    make_test_image(TEST_PUZZLE, p3, extra, 60)
    make_test_image(TEST_PUZZLE, p4, arial, 60, dark=True)
    imgs = [p1, p2, p3, p4]
    self_test(imgs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
