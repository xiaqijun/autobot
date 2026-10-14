"""挑 move_to 默认参数：对候选组合重复测量，取中位数降噪。

分别在「加速开」「加速关」两种系统设置下测，找一组**两边都不错**的默认值。
"""

from __future__ import annotations

import statistics

from autobot import JDKeyDevice, cursor
from test_accel_off import MOUSEKEYS, read, write
from test_accel_followup import move_to_timing

CANDIDATES = [(30, 0.6), (40, 0.6), (60, 0.6), (60, 0.9), (30, 0.9), (80, 0.6)]
ROUNDS = 3


def bench(km, targets, label: str) -> dict[tuple[int, float], float]:
    print(f"  ── {label}")
    print(f"  {'max_step':>8} | {'gain':>5} | {'中位耗时':>9} | {'各轮':>24} | 达标")
    print("  " + "-" * 62)
    out = {}
    for ms, g in CANDIDATES:
        times, oks = [], []
        for _ in range(ROUNDS):
            secs, ok, err = move_to_timing(km, targets, tolerance=1, max_step=ms, initial_gain=g)
            times.append(secs)
            oks.append(ok)
        med = statistics.median(times)
        out[(ms, g)] = med
        detail = ",".join(f"{t * 1000:.0f}" for t in times)
        print(f"  {ms:>8} | {g:>5} | {med * 1000:>7.0f}ms | {detail:>24} | {min(oks)}/{len(targets)}")
    return out


def main() -> None:
    origin = cursor.position()
    original = read()
    w, h = cursor.screen_size()
    targets = [
        (100, 100), (w // 2, h // 2), (w - 150, h - 150),
        (w // 2, 80), (80, h // 2), (492, 263), (961, 552),
        (81, 899), (1746, 101), (121, 684),
    ]
    try:
        with JDKeyDevice() as km:
            on = bench(km, targets, "加速 开")
            write(MOUSEKEYS(original.iThreshold1, original.iThreshold2, 0))
            import time as _t

            _t.sleep(0.3)
            off = bench(km, targets, "加速 关")
            print()
            print("  综合（两种设置下耗时的较大者，越小越好）")
            print(f"  {'max_step':>8} | {'gain':>5} | {'开':>8} | {'关':>8} | 最差")
            print("  " + "-" * 48)
            for key in CANDIDATES:
                a, b = on[key], off[key]
                print(f"  {key[0]:>8} | {key[1]:>5} | {a * 1000:>6.0f}ms | {b * 1000:>6.0f}ms | {max(a, b) * 1000:>6.0f}ms")
    finally:
        write(original)
        import time as _t

        _t.sleep(0.2)
        print(f"\n设置已还原: 加速={read().iAcceleration}")
        cursor.set_position(*origin)
        print(f"光标已还原到 {origin}")


if __name__ == "__main__":
    main()
