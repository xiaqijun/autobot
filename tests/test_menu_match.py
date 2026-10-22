"""菜单项**严格匹配** ✓ —— 2026-10-20 实弹血案（点了背景地名）✗

日志原文（16:18，本地红名 -> 跑路③）::

    候选：V-1M
    菜单点中：'V-1M' ✓
    ⚠️ 点完了但没看到跃迁迹象 —— 当没跳成

"V-1M" 是背景窗口的地名 ✓ 和菜单被 OCR 并成一行 ✗ ——
里面的 "1M" 按"1 米"换算 = 0.001 km，正好撞进「0 m」的容差 ✗ -> 点到背景上 ✗。
现在要求「跃迁至」/「内」和距离**挨着** ✓ 不挨着不认 ✗（宁可手动跳 ✓）。
"""

from __future__ import annotations

import pytest

from autobot.client import warp_item_matches


@pytest.mark.parametrize("flat", [
    "跃迁至50km内",
    "50km内",
    "跃迁至50km",
    "跃迁至▶50km内",
])
def test_default_distance_items_match(flat):
    assert warp_item_matches(flat, "warp_default", 50.0)


@pytest.mark.parametrize("flat", [
    "跃迁至10km内",
    "10km内",
    "停靠",
    "环绕（60km）",
])
def test_default_distance_items_reject(flat):
    assert not warp_item_matches(flat, "warp_default", 50.0)


@pytest.mark.parametrize("flat", [
    "跃迁至0m内",
    "0m内",
    "跃迁至0m",
    "跃迁至▶0m内",
])
def test_zero_distance_items_match(flat):
    assert warp_item_matches(flat, "warp_0m", 0.0)


@pytest.mark.parametrize("flat", [
    "V-1M",            # 血案本体：背景地名 "1M" 被当成 1 米 ✗
    "跃迁至V-1M",       # 背景和菜单被并成一行 ✗
    "停靠",
    "10km内",
    "跳跃至50km",        # 换个动词就不认（**跳跃** 是过星门 ✗ 不是跃迁 ✓）
])
def test_zero_distance_items_reject(flat):
    assert not warp_item_matches(flat, "warp_0m", 0.0)


# ---------------------------------------------------------------- 只有跃迁才算"距离" ✓
#
# 2026-10-22 01:5x 实弹血案（12 连败、菜单成功率 8% ✗）：
# `click_menu_text` 里**无条件**把 want_km 算成"默认跃迁距离" ✗ ->
# 环绕（pick="orbit"）被当成"要挑距离子菜单" ✗ -> 只敢悬停「环绕（50km）」等子菜单 ✗
# -> 悬停两次啥都没弹 ✗ -> **一次环绕都没点成** ✗。

def test_orbit_keeps_the_callers_distance():
    """环绕：调用方给什么就是什么 ✓（``None`` 就是"直接点那一项" ✓ 不许被改成 50 ✗）"""
    from autobot.client import menu_target_km

    assert menu_target_km("orbit", param=None, warp_default=50.0) is None
    assert menu_target_km("orbit", param=30.0, warp_default=50.0) == 30.0


def test_lock_and_align_never_get_a_distance():
    """「锁定」「朝向」压根没有距离这回事 ✓（别把跃迁距离塞进去 ✗）"""
    from autobot.client import menu_target_km

    assert menu_target_km("lock", param=None, warp_default=50.0) is None
    assert menu_target_km("align", param=None, warp_default=50.0) is None


def test_warp_picks_still_compute_the_distance():
    """跃迁那两种**照旧** ✓（刷怪 = 默认跃迁距离 ✓；跑路/安全点 = 0 m ✓）"""
    from autobot.client import menu_target_km

    assert menu_target_km("warp_default", param=None, warp_default=50.0) == 50.0
    assert menu_target_km("warp_0m", param=None, warp_default=50.0) == 0.0
    assert menu_target_km("warp_0m", param=30.0, warp_default=50.0) == 0.0
