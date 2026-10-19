"""HUD 状态文字解析（实测原文回归 ✓）。

2026-10-19 实弹日志里读到的原文（已去空格/小写）——

* 「跃迁引擎启动08b1-glorynavywelcomesyou距离：5.39au」
* 「跃迁引擎启动…距离：29.613km」
* 「跃迁引擎启动…距离：82km」
* 「可被攻击跃迁引擎启动…距离：2.099km」

落地判据 = 距离 <= 50 km ✓（用户："由跃迁中变成 <50km 就是落地" ✓）
"""

from autobot.client import parse_hud_distance


def test_au_to_km():
    d = parse_hud_distance("跃迁引擎启动08b1-glorynavywelcomessyou距离：5.39au")
    assert d is not None
    assert abs(d - 5.39 * 149_597_870.7) < 1.0


def test_km_text():
    d = parse_hud_distance("跃迁引擎启动08b1-glorynavywelcomesyou距离：29.613km")
    assert d == 29.613


def test_km_no_decimal():
    assert parse_hud_distance("跃迁引擎启动xx距离：82km") == 82.0


def test_meters_to_km():
    d = parse_hud_distance("距离：450m")
    assert d is not None and abs(d - 0.45) < 1e-9


def test_colon_variants_and_prefix_noise():
    assert parse_hud_distance("可被攻击跃迁引擎启动…距离:2.099km") == 2.099


def test_no_distance():
    assert parse_hud_distance("观察点击目标") is None
    assert parse_hud_distance("") is None


def test_threshold_50km():
    """落地判据的边界：50km 落地 ✓，82km 不算 ✓。"""
    ok = parse_hud_distance("距离：49.999km")
    no = parse_hud_distance("距离：82km")
    assert ok is not None and ok <= 50.0
    assert no is not None and no > 50.0
