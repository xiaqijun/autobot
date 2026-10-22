"""稳定性看板 ✓ —— 每个动作的成功/失败都要**数得出来** ✓

用户（2026-10-21）："需要**极高的稳定性**" ✓ ——
稳定的第一步是**能看见**：哪个动作失败几次、连续失败几次、失败原因 ✓
（最容易出事的不是"偶发失败" ✗ 而是"死循环里一直失败" ✗✗）。
"""

from __future__ import annotations

from autobot.health import Health


def test_counts_and_rate():
    h = Health()
    for _ in range(3):
        h.ok("menu")
    h.fail("menu", "HUD 没反应")
    assert h.rate("menu") == 0.75
    assert h.streak("menu") == 1
    assert "menu 3/4 75%" in h.summary()


def test_streak_resets_on_success():
    h = Health()
    h.fail("lock", "没锁上")
    h.fail("lock", "没锁上")
    assert h.streak("lock") == 2
    h.ok("lock")
    assert h.streak("lock") == 0
    assert h.rate("lock") == 1 / 3


def test_summary_marks_bad_streak():
    h = Health()
    h.fail("menu", "x")
    h.fail("menu", "x")
    assert "✗连2" in h.summary()


def test_empty_summary():
    assert "没有动作" in Health().summary()


def test_worst_sorts_by_rate():
    h = Health()
    for _ in range(9):
        h.ok("menu")
    h.fail("menu")
    for _ in range(2):
        h.fail("warp")
    h.ok("warp")
    worst = h.worst(min_n=2)
    assert worst[0][0] == "warp"          # 成功率更低 ✓
    assert worst[0][1] == 1 / 3
    assert h.rate("nothing") == 1.0        # 没跑过 = 1.0 ✓


def test_ops_listed():
    h = Health()
    h.ok("a")
    h.fail("b")
    assert h.ops() == ["a", "b"]
