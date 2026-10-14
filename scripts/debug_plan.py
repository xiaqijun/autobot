"""调试 plan_move 的输出。"""

from __future__ import annotations

import math
import random

from autobot.human import HumanProfile, plan_move


def show(dx: int, dy: int, profile: HumanProfile, seed: int, label: str) -> None:
    steps = plan_move(dx, dy, profile=profile, rng=random.Random(seed))
    x = y = 0.0
    length = math.hypot(dx, dy)
    devs = []
    for sdx, sdy, _ in steps:
        x += sdx
        y += sdy
        devs.append(abs(dx * y - x * dy) / length)
    print(f"=== {label} ===")
    print(f"  请求 ({dx},{dy})  步数 {len(steps)}")
    print(f"  累计 ({x:.0f},{y:.0f})  误差 ({x - dx:+.1f},{y - dy:+.1f})")
    print(f"  最大侧偏 {max(devs):.1f}px")
    print(f"  前 8 步: {[ (a,b) for a,b,_ in steps[:8] ]}")
    print(f"  中 8 步: {[ (a,b) for a,b,_ in steps[len(steps)//2:len(steps)//2+8] ]}")
    print()


def main() -> None:
    show(600, 300, HumanProfile(path_curvature=0.0, tremor=0.0), 9, "curvature=0, tremor=0 (应为直线)")
    show(800, -100, HumanProfile(), 11, "默认参数 (应明显弯曲)")

    # 多试几个种子看弯曲的分布
    print("=== 默认参数下 20 个种子的最大侧偏分布 ===")
    vals = []
    for s in range(20):
        steps = plan_move(800, -100, rng=random.Random(s))
        x = y = 0.0
        length = math.hypot(800, -100)
        dev = 0.0
        for sdx, sdy, _ in steps:
            x += sdx
            y += sdy
            dev = max(dev, abs(800 * y - x * (-100)) / length)
        vals.append(dev)
    print("  ", [f"{v:.0f}" for v in vals])
    print(f"   最小 {min(vals):.1f}  中位 {sorted(vals)[len(vals)//2]:.1f}  最大 {max(vals):.1f}")


if __name__ == "__main__":
    main()
