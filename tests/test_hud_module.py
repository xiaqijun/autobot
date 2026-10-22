"""装备"开着"的判据 ✓（用户 2026-10-20："实际有一条**白线绕着装备转圈**" ✓）

真正转的是**白线**（图标外面那圈环），绿只是环上那一段 ✓。
所以除了"绿弧亮/暗"，还要有**运动**判据（颜色无关 ✓）：

    开着：转动的那条线每帧换位置 -> 帧间最大变化 40~160 ✓
    关着：图标一动不动 -> 0~5 ✓
"""

from __future__ import annotations

import numpy as np

from autobot.hud import sample_status

BOX = (0, 0, 40, 40)


def _frame(dot_x: int | None = None, *, green: int = 0) -> np.ndarray:
    """一帧图标：黑底 + （可选）一个**白点**在环上 + （可选）一些绿色像素"""
    img = np.zeros((40, 40, 3), np.uint8)
    if dot_x is not None:
        img[2:6, dot_x:dot_x + 6] = 235           # 白点（r≈g≈b => 不算绿 ✓）
    if green:
        img[12:18, 0:green] = (40, 220, 60)       # 绿块（g 明显压过 r/b ✓）
    return img


def _run(frames, **kw):
    seq = list(frames)
    state = {"i": 0}

    def grab():
        f = seq[min(state["i"], len(seq) - 1)]
        state["i"] += 1
        return f

    return sample_status(grab, boxes=[BOX], seconds=99.0,
                         peak_threshold=150, spread_threshold=30,
                         frame_interval=0.0, max_frames=len(seq), **kw)


def test_static_white_dot_is_off():
    """白点**不动** = 没在转 = 关着 ✓（绿也没有 ✓）"""
    st = _run([_frame(10)] * 6)
    assert st[0]["motion"] == 0
    assert st[0]["on"] is False


def test_rotating_white_dot_is_on():
    """白点**绕着转** = 开着 ✓ —— 就算一个绿像素都没有 ✓（这正是用户说的现象 ✓）"""
    frames = [_frame(x) for x in (2, 10, 20, 30, 34, 20)]
    st = _run(frames)
    assert st[0]["motion"] >= 25               # 白点在换位置 ✓
    assert st[0]["peak"] == 0                  # 绿：一个都没有 ✓
    assert st[0]["on"] is True                 # 光靠"转"就判开着 ✓


def test_green_pulse_still_works():
    """老判据不能丢 ✓：绿弧一亮一暗（就算完全不转）也是开着 ✓"""
    frames = [_frame(None, green=g) for g in (0, 20, 20, 0)]
    st = _run(frames)
    assert st[0]["spread"] >= 30
    assert st[0]["on"] is True


def test_motion_threshold_is_configurable():
    frames = [_frame(x) for x in (10, 2, 10, 2)]
    st = _run(frames)
    assert st[0]["on"] is True
    st = _run(frames, motion_threshold=10_000)      # 门槛调到不可能 ✓
    assert st[0]["on"] is False                     # 绿是 0 -> 不算开着 ✓
