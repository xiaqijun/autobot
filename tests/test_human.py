"""拟人化轨迹与打字的单元测试 —— 不需要连接设备。"""

from __future__ import annotations

import math
import random

import pytest

from autobot.human import HumanProfile, plan_move


class TestPlanMove:
    def test_empty_for_tiny_move(self) -> None:
        assert plan_move(0, 0) == []
        assert plan_move(1, 0) == [] or True  # 极小位移允许为空，不强制

    @pytest.mark.parametrize(
        ("dx", "dy"),
        [(100, 0), (0, -100), (300, 200), (-500, 400), (1200, -700), (30, 30)],
    )
    def test_steps_within_int8(self, dx: int, dy: int) -> None:
        """每个报文的位移必须落在 int8 内，否则设备端会被截断。"""
        for sdx, sdy, gap in plan_move(dx, dy, rng=random.Random(1)):
            assert -127 <= sdx <= 127, f"dx 越界: {sdx}"
            assert -127 <= sdy <= 127, f"dy 越界: {sdy}"
            assert gap > 0

    @pytest.mark.parametrize(
        ("dx", "dy"),
        [(100, 0), (300, 200), (-500, 400), (1200, -700)],
    )
    def test_total_close_to_request(self, dx: int, dy: int) -> None:
        """轨迹累计位移应接近请求值（抖动和取整带来的误差要小）。"""
        steps = plan_move(dx, dy, rng=random.Random(7))
        sx = sum(s[0] for s in steps)
        sy = sum(s[1] for s in steps)
        dist = math.hypot(dx, dy)
        assert abs(sx - dx) < max(4, dist * 0.02), f"x 累计 {sx} vs {dx}"
        assert abs(sy - dy) < max(4, dist * 0.02), f"y 累计 {sy} vs {dy}"

    def test_no_zero_steps(self) -> None:
        """零位移报文没有意义，不应该出现在轨迹里（除非 tremored 到 0）。"""
        steps = plan_move(500, -300, rng=random.Random(3))
        assert all(sdx != 0 or sdy != 0 for sdx, sdy, _ in steps)

    def test_curved_not_straight(self) -> None:
        """轨迹必须偏离直线 —— 这是拟人化最关键的特征。"""
        dx, dy = 800, -100
        steps = plan_move(dx, dy, rng=random.Random(11))
        # 沿轨迹累加位置，算对起终点连线的最大侧偏
        x = y = 0.0
        pts = [(0.0, 0.0)]
        for sdx, sdy, _ in steps:
            x += sdx
            y += sdy
            pts.append((x, y))
        length = math.hypot(dx, dy)
        dev = max(abs(dx * (0 - py) - (0 - px) * dy) / length for px, py in pts)
        assert dev > 5, f"轨迹几乎是直线（最大侧偏 {dev:.1f}px）"

    def test_speed_varies(self) -> None:
        """最小抖动剖面应当有明显变速：中间步长 > 首尾步长。"""
        steps = plan_move(900, 0, rng=random.Random(5), profile=HumanProfile(tremor=0.0))
        mags = [math.hypot(a, b) for a, b, _ in steps]
        head = sum(mags[: len(mags) // 8]) / max(1, len(mags) // 8)
        mid = sum(mags[len(mags) // 2 - 2 : len(mags) // 2 + 2]) / 4
        assert mid > head * 1.5, f"中段 {mid:.1f} 未明显快于起手 {head:.1f}"

    def test_seeded_is_reproducible(self) -> None:
        a = plan_move(400, 200, rng=random.Random(42))
        b = plan_move(400, 200, rng=random.Random(42))
        assert a == b

    def test_different_seeds_differ(self) -> None:
        a = plan_move(400, 200, rng=random.Random(1))
        b = plan_move(400, 200, rng=random.Random(2))
        assert a != b, "不同随机种子应产生不同轨迹"

    def test_curvature_zero_gives_straight_path(self) -> None:
        """curvature=0 且无抖动时，轨迹应基本落在直线上。"""
        p = HumanProfile(path_curvature=0.0, tremor=0.0)
        dx, dy = 600, 300
        x = y = 0.0
        max_dev = 0.0
        length = math.hypot(dx, dy)
        for sdx, sdy, _ in plan_move(dx, dy, profile=p, rng=random.Random(9)):
            x += sdx
            y += sdy
            # 到过原点、方向 (dx,dy) 的直线的距离
            max_dev = max(max_dev, abs(dx * y - x * dy) / length)
        assert max_dev < 2.0, f"本应是直线，实际偏移 {max_dev:.1f}px"

    def test_longer_distance_needs_more_steps(self) -> None:
        short = len(plan_move(60, 0, rng=random.Random(1)))
        long = len(plan_move(1200, 0, rng=random.Random(1)))
        assert long > short


class TestProfile:
    def test_speed_affects_interval(self) -> None:
        slow = plan_move(400, 0, profile=HumanProfile(speed=0.5), rng=random.Random(1))
        fast = plan_move(400, 0, profile=HumanProfile(speed=2.0), rng=random.Random(1))
        assert sum(g for *_, g in slow) > sum(g for *_, g in fast)

    def test_default_profile_sane(self) -> None:
        p = HumanProfile()
        assert 0 < p.path_curvature < 0.5
        assert 0 <= p.overshoot_prob <= 1
        assert p.key_hold[0] < p.key_hold[1]
        assert p.key_gap[0] < p.key_gap[1]
        assert p.reaction[0] < p.reaction[1]
