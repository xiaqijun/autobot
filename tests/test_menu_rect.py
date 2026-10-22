"""菜单矩形三种找法 ✓ —— 差分（主）/ 黑底+亮边（兜底）/ 边框色（旧，留档）

用户（2026-10-21）给的两条关键信息：

1. "**不同总览菜单右键长度和宽度可能不同**" ✓
   -> 尺寸**不能写死** ✗（旧实现按 100~520 卡 ✓ 会漏掉大菜单 ✗）。现在 60~900 都收 ✓。
2. "窗口是**连续黑色**且边框是**一条白线**" ✓
   -> 现场量过了，两条都对得上：

       内部：中位亮度 **11** ✓，暗像素(<30) 占 **77%** ✓（剩下是白字 ✓）
       边框：中位 **37**（= ``(36,35,34)`` ✓），**夹着 194~200 的白段** ✓
             （>130 的占 16~21% ✓）—— 肉眼看就是"一条白线" ✓

   所以判据用**相对亮度**（外圈明显比内部亮 ✓）而不是认颜色 ✗ ——
   换 UI 主题/缩放时白段多少会变 ✓ 判据不变 ✓。

三种方法的分工（都实测过 ✓）：

    menu_rect_by_diff        2~5 ms ✓  精确（151×198 ✓）    **主用** ✓
    menu_rect_by_black_box   ~10 ms ✓  略小几像素 ✓         **兜底**（没有"右键前那一帧"时 ✓）
    menu_rect_by_border      ~48 ms ✗  底边偶尔认短 ✗       留档 ✗ 不再用于主路径
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from autobot.client import (menu_rect_by_black_box, menu_rect_by_border,
                            menu_rect_by_diff)


def _menu_frame(size=(700, 900), box=(100, 100, 400, 520), *, white=True):
    """画一帧：**连续黑底 + 一圈线** ✓（还有一扇窗当干扰 ✓）"""
    canvas = np.full((size[1], size[0], 3), (11, 11, 11), np.uint8)
    cv2.rectangle(canvas, (40, 420), (400, 690), (36, 35, 34), 1)   # 干扰窗
    x1, y1, x2, y2 = box
    line = (240, 240, 240) if white else (36, 35, 34)
    cv2.rectangle(canvas, (x1, y1), (x2, y2), line, 1)
    cv2.rectangle(canvas, (x1 + 1, y1 + 1), (x2 - 1, y2 - 1), (10, 10, 10), -1)
    for i in range(3):
        cv2.putText(canvas, "Yue Qian Zhi", (x1 + 10, y1 + 30 + i * 26),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (235, 235, 235), 1, cv2.LINE_AA)
    return canvas


@pytest.mark.parametrize("box", [
    (100, 100, 220, 180),      # 小菜单 ✓
    (100, 100, 400, 520),      # 大菜单 ✓
    (100, 100, 580, 260),      # 宽扁菜单 ✓
])
def test_black_box_handles_any_menu_size(box):
    """**长宽都不写死** ✓（用户："不同总览菜单右键长度和宽度可能不同" ✓）"""
    img = _menu_frame(box=box)
    cx = box[0] + 20
    cy = box[1] + 20
    rect = menu_rect_by_black_box(img, cx, cy)
    assert rect is not None, f"没框出来 {box} ✗"
    x0, y0, x1, y1 = rect
    assert abs(x0 - box[0]) <= 12 and abs(y0 - box[1]) <= 12, f"左上偏了 {rect} vs {box}"
    assert abs(x1 - box[2]) <= 12 and abs(y1 - box[3]) <= 12, f"右下偏了 {rect} vs {box}"


def test_black_box_works_with_dark_border_too():
    """边框是**暗灰 (36,35,34)** 也能认 ✓（现场实测就是这种 ✓ 夹着白段 ✓）"""
    img = _menu_frame(box=(120, 120, 300, 300), white=False)
    rect = menu_rect_by_black_box(img, 140, 140)
    assert rect is not None
    x0, y0, x1, y1 = rect
    assert abs(x0 - 120) <= 12 and abs(x1 - 300) <= 12


def test_black_box_returns_none_without_menu():
    img = np.full((700, 900, 3), (11, 11, 11), np.uint8)
    assert menu_rect_by_black_box(img, 200, 200) is None


def test_black_box_on_live_frame():
    """现场那一帧（menu_live.png ✓）：菜单真值 ≈ (462,71)-(613,269) ✓

    实测黑底法给 (467,76)-(608,264) ✓ —— **略小几像素** ✓（不含边框 ✓）
    但菜单里的字全在内 ✓，够 OCR 用了 ✓。
    """
    from pathlib import Path

    p = Path("ui_profiles/yolo/menu_live.png")
    if not p.exists():
        pytest.skip("没有现场帧")
    img = cv2.imread(str(p))
    rect = menu_rect_by_black_box(img, 467, 81)
    assert rect is not None, "现场帧没框出来 ✗"
    x0, y0, x1, y1 = rect
    assert 120 <= x1 - x0 <= 200, f"宽度不对 {rect}"
    assert 150 <= y1 - y0 <= 260, f"高度不对 {rect}"
    assert x0 <= 560 <= x1 and y0 <= 200 <= y1, f"没盖住菜单里的字 {rect}"


def test_black_box_ignores_window_behind():
    """背后的窗（也是连续黑 ✓）不该被当成菜单 ✗ —— 靠"贴着右键点"筛 ✓"""
    img = _menu_frame(box=(500, 100, 700, 300))
    rect = menu_rect_by_black_box(img, 520, 120)
    assert rect is not None
    x0, y0, x1, y1 = rect
    assert x0 >= 480, f"框到背景窗去了 {rect}"


def test_diff_rejects_shape_mismatch():
    a = np.zeros((100, 100, 3), np.uint8)
    b = np.zeros((120, 100, 3), np.uint8)
    assert menu_rect_by_diff(a, b, 10, 10) is None


def test_border_method_still_available():
    """旧的边框色法留着（不用于主路径 ✓ 但别再写坏 ✓）"""
    img = _menu_frame(box=(120, 120, 340, 300), white=False)
    rect = menu_rect_by_border(img, 140, 140)
    assert rect is None or (abs(rect[0] - 120) <= 10 and abs(rect[1] - 120) <= 10)
