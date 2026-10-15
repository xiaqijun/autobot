"""``autobot.ui`` 的单元测试。

用**合成画面**验证"锚点 → 窗口矩形"的换算逻辑 —— 不依赖游戏状态
（真实游戏里窗口会被关掉、拖走、切走，没法稳定复现）。
真机标定由 ``scripts/scan_ui.py calibrate`` 完成。
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from autobot.ui import (
    DEFAULT_ANCHOR_INSET,
    WindowFinder,
    derive_anchor,
)
from autobot.vision import FrameView

FRAME_W, FRAME_H = 900, 700
WINDOW_RECT = (100, 50, 400, 300)   # (x, y, w, h)
ANCHOR_W, ANCHOR_H = 94, 26


def synth_frame() -> np.ndarray:
    """深色背景 + 轻微纹理，模拟游戏画面。"""
    frame = np.full((FRAME_H, FRAME_W, 3), (18, 20, 24), np.uint8)
    rng = np.random.default_rng(0)
    noise = rng.integers(0, 12, (FRAME_H, FRAME_W, 3), dtype=np.uint8)
    return cv2.add(frame, noise)


def draw_buttons(frame: np.ndarray, x: int, y: int) -> None:
    """在 ``(x, y)`` 处画一组像 EVE 窗口按钮的图案（⋮ ▢ — ✕，间距 24）。

    刻意画成**有结构**的样子 —— 模板里如果只有一条长直边，
    匹配到的就是那条边本身，会产生大量假阳性。
    """
    light = (220, 220, 220)
    # ⋮ 三个小方块
    for i in range(3):
        cv2.rectangle(frame, (x + 4, y + 7 + i * 5), (x + 7, y + 9 + i * 5), light, -1)
    # ▢ 方框
    cv2.rectangle(frame, (x + 26, y + 6), (x + 40, y + 20), light, 2)
    # — 横杠
    cv2.rectangle(frame, (x + 50, y + 12), (x + 66, y + 14), light, -1)
    # ✕ 叉
    cv2.line(frame, (x + 74, y + 6), (x + 88, y + 20), light, 2)
    cv2.line(frame, (x + 88, y + 6), (x + 74, y + 20), light, 2)


def anchor_origin(window_rect: tuple[int, int, int, int],
                  inset: tuple[int, int, int, int] = DEFAULT_ANCHOR_INSET) -> tuple[int, int]:
    """默认内缩量下，锚点的左上角在画面里的位置。"""
    wx, wy, ww, _ = window_rect
    return wx + ww - inset[0], wy + inset[1]


def frame_with_window(rect: tuple[int, int, int, int] = WINDOW_RECT) -> np.ndarray:
    """造一帧，里面有一个"窗口"（深色面板 + 右上角按钮组）。"""
    frame = synth_frame()
    x, y, w, h = rect
    # 窗口本体：比背景稍亮一点的深色面板，带 1px 边框
    cv2.rectangle(frame, (x, y), (x + w, y + h), (26, 28, 32), -1)
    cv2.rectangle(frame, (x, y), (x + w, y + h), (70, 70, 70), 1)
    ax, ay = anchor_origin(rect)
    draw_buttons(frame, ax, ay)
    return frame


# ---------------------------------------------------------------- 锚点推导


def test_derive_anchor_size_and_position() -> None:
    frame = frame_with_window()
    anchor = derive_anchor(frame, WINDOW_RECT)
    assert anchor.shape[:2] == (ANCHOR_H, ANCHOR_W)
    ax, ay = anchor_origin(WINDOW_RECT)
    expected = frame[ay:ay + ANCHOR_H, ax:ax + ANCHOR_W]
    assert np.array_equal(anchor, expected)


def test_derive_anchor_is_a_copy_not_a_view() -> None:
    """必须是拷贝 —— 视图会被后续对画面的处理影响。"""
    frame = frame_with_window()
    anchor = derive_anchor(frame, WINDOW_RECT)
    frame[:] = 0
    assert anchor.std() > 10


def test_derive_anchor_rejects_out_of_range() -> None:
    frame = synth_frame()
    with pytest.raises(ValueError):
        derive_anchor(frame, (FRAME_W - 10, 50, 400, 300))


def test_derived_anchor_contains_the_buttons() -> None:
    """锚点必须真的把按钮组框进去，否则它就没有区分度。"""
    frame = frame_with_window()
    anchor = derive_anchor(frame, WINDOW_RECT)
    assert cv2.cvtColor(anchor, cv2.COLOR_BGR2GRAY).std() > 30


# ---------------------------------------------------------------- 定位


def test_add_from_rect_insets_match_geometry() -> None:
    """内缩量相对窗口**右上角**记 —— 锚点贴在右边界上，这样改宽度时右边界仍是准的。"""
    frame = frame_with_window()
    finder = WindowFinder()
    finder.add_from_rect("win", frame, WINDOW_RECT)
    p = finder._profiles["win"]
    ax, ay = anchor_origin(WINDOW_RECT)
    wx, wy, ww, wh = WINDOW_RECT
    assert p.right_inset == (wx + ww) - (ax + p.anchor.shape[1])
    assert p.top_inset == ay - wy
    assert p.size == (ww, wh)


@pytest.mark.parametrize("coarse", [1, 2, 4])
def test_find_returns_exact_window_rect(coarse: int) -> None:
    """**核心断言**：找到窗口后还原出的矩形必须和标定时一模一样。

    锚点坐标经过 coarse 量化又精修回来，offset 一减 —— 任何一步算错都会露出来。
    """
    frame = frame_with_window()
    finder = WindowFinder()
    finder.add_from_rect("win", frame, WINDOW_RECT)
    hits = finder.find(FrameView(frame), "win", coarse=coarse)
    assert len(hits) == 1, hits
    assert hits[0].rect == WINDOW_RECT
    assert hits[0].score > 0.9


def test_find_works_after_window_moves() -> None:
    """窗口被拖到别处，仍然要能找到 —— 这正是做这个模块的原因。"""
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)

    moved = (420, 260, 400, 300)
    hits = finder.find(FrameView(frame_with_window(moved)), "win", coarse=4)
    assert len(hits) == 1
    assert hits[0].rect == moved


def test_width_change_keeps_right_edge_correct_but_needs_recalibration() -> None:
    """窗口改宽度：锚点仍找得到，**右边界仍然准确**，但宽度取自标定值。

    一个锚点只能定位右上角、感知不到宽度变化 —— 所以改窗口大小后要**重新标定**。
    这里断言"右边界仍然对"，正是把内缩量按右上角记的收益：
    若按左上角记，改宽度会让左右边界一起错。

    （想改宽度也不用重标，得在左下角再加一个锚点；EVE 窗口尺寸基本固定，没做。）
    """
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)

    wider = (100, 50, 520, 300)
    hits = finder.find(FrameView(frame_with_window(wider)), "win", coarse=4)
    assert len(hits) == 1
    assert hits[0].right == 100 + 520, "右边界应当仍然准确"
    assert hits[0].w == WINDOW_RECT[2], "宽度取自标定值 —— 改宽度需重新标定"


def test_find_returns_empty_when_window_absent() -> None:
    """窗口不在画面上（被关掉了）就该返回空，而不是硬报一个错位置。"""
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)

    blank = synth_frame()  # 没有任何窗口
    assert finder.find(FrameView(blank), "win", coarse=4) == []


def test_find_rejects_unknown_name() -> None:
    finder = WindowFinder()
    with pytest.raises(KeyError):
        finder.find(FrameView(synth_frame()), "nope")


def test_find_region_restricts_search_and_returns_frame_coords() -> None:
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)
    frame = FrameView(frame_with_window())
    region = (0, 0, 600, 500)   # 包住 (100,50)-(500,350)
    hits = finder.find(frame, "win", region=region, coarse=4)
    assert len(hits) == 1
    assert hits[0].rect == WINDOW_RECT, "区域内的命中没有换算回整幅画面坐标"


def test_find_multiple_windows() -> None:
    finder = WindowFinder()
    finder.add_from_rect("a", frame_with_window((100, 50, 400, 300)), (100, 50, 400, 300))
    # 第二个同名档案换了锚点 —— 用它去找另一个窗口
    finder.add_from_rect("b", frame_with_window((420, 300, 400, 300)), (420, 300, 400, 300))

    frame = frame_with_window((100, 50, 400, 300))
    x, y, w, h = 420, 300, 400, 300
    cv2.rectangle(frame, (x, y), (x + w, y + h), (26, 28, 32), -1)
    cv2.rectangle(frame, (x, y), (x + w, y + h), (70, 70, 70), 1)
    ax, ay = anchor_origin((x, y, w, h))
    draw_buttons(frame, ax, ay)

    hits = finder.find(FrameView(frame), None, coarse=4)
    names = {h.name for h in hits}
    assert names == {"a", "b"}, hits


def test_find_best_returns_none_when_absent() -> None:
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)
    assert finder.find_best(FrameView(synth_frame()), "win") is None


# ---------------------------------------------------------------- 便捷方法


def test_window_rect_and_region_are_different_conventions() -> None:
    """``rect`` 是 (x,y,w,h)，``region`` 是 (x1,y1,x2,y2) —— 很容易搞混。"""
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)
    w = finder.find(FrameView(frame_with_window()), "win", coarse=4)[0]
    assert w.rect == (100, 50, 400, 300)
    assert w.region() == (100, 50, 500, 350)
    assert w.right == 500 and w.bottom == 350
    assert w.center == (300, 200)


def test_inner_insets_all_sides() -> None:
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)
    w = finder.find(FrameView(frame_with_window()), "win", coarse=4)[0]
    assert w.inner(10) == (110, 60, 490, 340)


# ---------------------------------------------------------------- 存取


def test_save_load_roundtrip(tmp_path) -> None:
    frame = frame_with_window()
    finder = WindowFinder()
    finder.add_from_rect("win", frame, WINDOW_RECT)
    finder.save(tmp_path)
    assert (tmp_path / "ui_profiles.json").is_file()
    assert (tmp_path / "win_anchor.png").is_file()

    back = WindowFinder.load(tmp_path)
    assert back.names() == ["win"]
    hits = back.find(FrameView(frame), "win", coarse=4)
    assert len(hits) == 1 and hits[0].rect == WINDOW_RECT


def test_load_missing_raises(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        WindowFinder.load(tmp_path)


def test_describe_lists_profiles() -> None:
    finder = WindowFinder()
    finder.add_from_rect("win", frame_with_window(), WINDOW_RECT)
    text = finder.describe()
    assert "win" in text and "94x26" in text


def test_names_initially_empty() -> None:
    assert WindowFinder().names() == []
    assert WindowFinder().describe() == "  （空）"
