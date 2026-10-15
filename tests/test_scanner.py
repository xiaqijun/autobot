"""``autobot.scanner`` 的单元测试。

行切分的逻辑用**合成画面**测：按实测的行距（20px）和图标块（13px 高、2px 分隔线）
搭一个假的扫描器列表，验证切出来的行数、位置、以及"底部那一栏要被排除"。

真机上的效果由 ``scripts/test_rows.py`` 验证（会把行框画出来肉眼核对）。
"""

from __future__ import annotations

import random

import cv2
import numpy as np
import pytest

from autobot.scanner import (
    DEFAULT_FIRST_ROW_HINT,
    ScanRow,
    ScrollState,
    annotate_rows,
    find_scan_rows,
    pick_rows,
    read_scrollbar,
)
from autobot.ui import UiWindow

# 实测参数
PITCH = 20          # 行距
ICON_H = 13         # 图标高
SEP_H = 2           # 行间分隔线高
ICON_X0, ICON_X1 = 14, 30   # 图标在窗口内的横向范围

WIN = UiWindow("test", 100, 50, 446, 424, 1.0, 0, 0)


def synth_window(rows: int = 14, *, extra_bottom_bar: bool = True) -> np.ndarray:
    """搭一个像探针扫描器列表的窗口区域。

    结构照实测复刻：标题栏/列头 -> 若干行（每行一个图标 + 一条分隔线）
    -> 底部那一栏（"未装配发射器"，间隔明显更大）。
    """
    w, h = WIN.w, WIN.h
    img = np.full((h, w, 3), 22, np.uint8)

    y = 80
    for _ in range(rows):
        # 图标：一块亮的方块（合成图里不必画成菱形）
        img[y:y + ICON_H, ICON_X0:ICON_X1] = (60, 200, 90)
        # 行间分隔线。**不能画到最右边** —— 真实窗口里分隔线不会伸进滚动条那一列，
        # 画过去的话会被 read_scrollbar 当成"有滚动条"。
        img[y + ICON_H:y + ICON_H + SEP_H, 4:w - 24] = (48, 48, 48)
        y += PITCH

    if extra_bottom_bar:
        # 底部那一栏：间隔比行距大得多
        y += 26 - PITCH
        img[y:y + ICON_H + 5, ICON_X0:ICON_X1] = (60, 120, 200)
    return img


def full_frame(win_crop: np.ndarray) -> np.ndarray:
    """把窗口区域贴进一幅完整的"画面"里。"""
    frame = np.full((900, 900, 3), 30, np.uint8)
    frame[WIN.y:WIN.y + WIN.h, WIN.x:WIN.x + WIN.w] = win_crop
    return frame


# ---------------------------------------------------------------- 基本切分


def test_finds_expected_number_of_rows() -> None:
    img = full_frame(synth_window(rows=14))
    rows = find_scan_rows(img, WIN)
    assert len(rows) == 14


@pytest.mark.parametrize("count", [3, 8, 14, 17])   # 17 是 424 高的窗口塞得下的上限
def test_row_count_is_robust(count: int) -> None:
    img = full_frame(synth_window(rows=count))
    assert len(find_scan_rows(img, WIN)) == count


def test_rows_are_numbered_from_top() -> None:
    rows = find_scan_rows(full_frame(synth_window(rows=6)), WIN)
    assert [r.index for r in rows] == list(range(6))
    assert all(rows[i].top < rows[i + 1].top for i in range(len(rows) - 1))


def test_row_pitch_matches_source() -> None:
    rows = find_scan_rows(full_frame(synth_window(rows=10)), WIN)
    gaps = [rows[i + 1].top - rows[i].top for i in range(len(rows) - 1)]
    assert all(g == PITCH for g in gaps), gaps


def test_bottom_bar_is_excluded() -> None:
    """底部那一栏（间隔 26px ≠ 行距 20px）必须被排除。

    排不掉的话，刷到最后一"行"就会点到"未装配发射器"上。
    """
    with_bar = find_scan_rows(full_frame(synth_window(rows=8, extra_bottom_bar=True)), WIN)
    without = find_scan_rows(full_frame(synth_window(rows=8, extra_bottom_bar=False)), WIN)
    assert len(with_bar) == len(without) == 8


def test_empty_image_returns_no_rows() -> None:
    assert find_scan_rows(np.full((600, 800, 3), 20, np.uint8), WIN) == []


# ---------------------------------------------------------------- 坐标


def test_rows_are_in_frame_coordinates() -> None:
    """行的坐标必须是**整幅画面**的，不是窗口内的 —— 否则右键会点错地方。"""
    img = full_frame(synth_window(rows=5))
    rows = find_scan_rows(img, WIN)
    for r in rows:
        assert r.top >= WIN.y > 0
        assert r.bottom <= WIN.bottom
        assert r.x1 >= WIN.x
        assert r.x2 <= WIN.right


def test_row_center_is_inside_the_row() -> None:
    rows = find_scan_rows(full_frame(synth_window(rows=5)), WIN)
    for r in rows:
        cx, cy = r.center
        assert r.x1 <= cx <= r.x2
        assert r.top <= cy <= r.bottom


def test_row_height_is_about_one_pitch() -> None:
    rows = find_scan_rows(full_frame(synth_window(rows=6)), WIN)
    for r in rows:
        assert abs(r.height - PITCH) <= 2, r


def test_rows_do_not_overlap() -> None:
    """行框必须严丝合缝地相接，**不能重叠** —— 重叠意味着某一行被算了两次。"""
    rows = find_scan_rows(full_frame(synth_window(rows=8)), WIN)
    for a, b in zip(rows, rows[1:]):
        assert b.top == a.bottom, f"{a} 和 {b} 没有严丝合缝"


def test_rows_fill_exactly_one_pitch() -> None:
    rows = find_scan_rows(full_frame(synth_window(rows=6)), WIN)
    for r in rows:
        assert r.height == PITCH, r


def test_rect_and_center_are_consistent() -> None:
    rows = find_scan_rows(full_frame(synth_window(rows=4)), WIN)
    for r in rows:
        x, y, w, h = r.rect
        assert (x, y) == (r.x1, r.top)
        assert (w, h) == (r.x2 - r.x1, r.height)


def test_start_hint_skips_the_header() -> None:
    """列头区域不该被当成行。合成图里 80 之前是空的，所以影响不大 ——
    但把 start_hint 设得比第一行还靠下，就该切不到东西。"""
    img = full_frame(synth_window(rows=5))
    assert find_scan_rows(img, WIN, start_hint=WIN.h) == []
    assert find_scan_rows(img, WIN, start_hint=DEFAULT_FIRST_ROW_HINT) != []


# ---------------------------------------------------------------- 标注


def test_annotate_does_not_modify_original() -> None:
    img = full_frame(synth_window(rows=4))
    before = img.copy()
    rows = find_scan_rows(img, WIN)
    marked = annotate_rows(img, rows)
    assert np.array_equal(img, before), "标注不该改动原图"
    assert not np.array_equal(marked, before)


def test_annotate_with_no_rows_is_fine() -> None:
    img = np.full((100, 100, 3), 10, np.uint8)
    assert annotate_rows(img, []).shape == img.shape


# ---------------------------------------------------------------- 滚动条


def synth_scrollbar(img: np.ndarray, win: UiWindow, rows: list[ScanRow],                    *, thumb_top: int, thumb_len: int, bright: int = 92,
                    dark: int = 23) -> np.ndarray:
    """在窗口右侧画一条滚动条（滑块亮、轨道暗）。"""
    out = img.copy()
    x0 = win.right - 13
    x1 = win.right - 11
    y0 = rows[0].top
    y1 = rows[-1].bottom
    out[y0:y1, x0:x1] = dark
    out[thumb_top:thumb_top + thumb_len, x0:x1] = bright
    return out


def test_scroll_state_ratios() -> None:
    st = ScrollState(thumb_top=100, thumb_bottom=200, track_top=100, track_bottom=500)
    assert st.thumb_len == 100
    assert st.track_len == 400
    assert st.visible_ratio == pytest.approx(0.25)
    assert st.estimated_total == pytest.approx(4.0)


def test_scroll_state_top_and_bottom_flags() -> None:
    at_top = ScrollState(100, 200, 100, 500)
    assert at_top.at_top and not at_top.at_bottom
    at_bottom = ScrollState(400, 500, 100, 500)
    assert at_bottom.at_bottom and not at_top.at_bottom
    middle = ScrollState(250, 350, 100, 500)
    assert not middle.at_top and not middle.at_bottom


def test_scroll_state_scrollable_flag() -> None:
    """滑块几乎占满轨道 = 一屏装得下，不需要滚。"""
    assert ScrollState(100, 500, 100, 500).scrollable is False
    assert ScrollState(100, 300, 100, 500).scrollable is True


def test_scroll_state_empty_track_is_safe() -> None:
    st = ScrollState(10, 10, 10, 10)
    assert st.visible_ratio == 1.0
    assert st.scrollable is False


def test_read_scrollbar_finds_the_thumb() -> None:
    img = full_frame(synth_window(rows=14))
    rows = find_scan_rows(img, WIN)
    marked = synth_scrollbar(img, WIN, rows, thumb_top=rows[0].top + 3, thumb_len=100)
    st = read_scrollbar(marked, WIN, rows)
    assert st is not None
    assert st.thumb_len == pytest.approx(100, abs=4)
    assert st.at_top


def test_read_scrollbar_detects_bottom() -> None:
    """滑块贴到轨道下缘 = 列表见底了。这是"还要不要继续滚"的判据。"""
    img = full_frame(synth_window(rows=14))
    rows = find_scan_rows(img, WIN)
    last_bottom = rows[-1].bottom
    marked = synth_scrollbar(img, WIN, rows, thumb_top=last_bottom - 100, thumb_len=100)
    st = read_scrollbar(marked, WIN, rows)
    assert st is not None
    assert st.at_bottom
    assert not st.at_top


def test_read_scrollbar_none_when_no_scrollbar() -> None:
    """整列没变化就说明没有滚动条，别硬报一个。"""
    img = full_frame(synth_window(rows=14))
    rows = find_scan_rows(img, WIN)
    assert read_scrollbar(img, WIN, rows) is None


def test_read_scrollbar_none_without_rows() -> None:
    img = full_frame(synth_window(rows=14))
    assert read_scrollbar(img, WIN, []) is None


def test_read_scrollbar_estimates_total() -> None:
    """滑块占 36% 时，总行数应当是可见行数除以 0.36。

    实测探针扫描器就是 36%（14 行可见 -> 约 38 行）。
    """
    img = full_frame(synth_window(rows=14))
    rows = find_scan_rows(img, WIN)
    track = rows[-1].bottom - rows[0].top
    thumb = int(track * 0.36)
    marked = synth_scrollbar(img, WIN, rows, thumb_top=rows[0].top, thumb_len=thumb)
    st = read_scrollbar(marked, WIN, rows)
    assert st is not None
    assert len(rows) / st.visible_ratio == pytest.approx(14 / 0.36, rel=0.08)


# ---------------------------------------------------------------- 挑选


def make_rows(n: int) -> list[ScanRow]:
    return [ScanRow(i, 100 + i * PITCH, 100 + i * PITCH + PITCH, 10, 400) for i in range(n)]


def test_pick_top_and_bottom() -> None:
    rows = make_rows(10)
    assert [r.index for r in pick_rows(rows, which="top", count=3)] == [0, 1, 2]
    assert [r.index for r in pick_rows(rows, which="bottom", count=2)] == [8, 9]


def test_pick_all_preserves_order() -> None:
    rows = make_rows(5)
    assert [r.index for r in pick_rows(rows, which="all")] == [0, 1, 2, 3, 4]


def test_pick_random_is_reproducible_with_seed() -> None:
    rows = make_rows(10)
    a = [r.index for r in pick_rows(rows, which="random", count=3, rng=random.Random(7))]
    b = [r.index for r in pick_rows(rows, which="random", count=3, rng=random.Random(7))]
    assert a == b


def test_pick_random_top_n_stays_within_pool() -> None:
    """拟人化用它：只在最上面几行里随机，不能跑到列表末尾去。"""
    rows = make_rows(20)
    for seed in range(30):
        got = pick_rows(rows, which="random_top_n", count=1, top_n=5,
                        rng=random.Random(seed))
        assert got[0].index < 5, f"seed={seed} 挑到了第 {got[0].index} 行"


def test_pick_count_larger_than_rows_is_clamped() -> None:
    rows = make_rows(2)
    assert len(pick_rows(rows, which="top", count=10)) == 2
    assert len(pick_rows(rows, which="random", count=10, rng=random.Random(1))) == 2


def test_pick_empty_returns_empty() -> None:
    assert pick_rows([], which="top") == []
    assert pick_rows([], which="all") == []


def test_pick_unknown_policy_raises() -> None:
    with pytest.raises(ValueError, match="未知的挑选方式"):
        pick_rows(make_rows(3), which="nearest")


def test_pick_all_ignores_count() -> None:
    """``all`` 的语义是"全都要"，不该被 count 截断。"""
    rows = make_rows(7)
    assert len(pick_rows(rows, which="all", count=2)) == 7
