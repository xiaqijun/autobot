"""追查两件事：
  1. 关闭加速后 40px 那次 3.02x 是否可复现（跑 5 次取分布）
  2. 关闭加速 + 放宽单步上限，闭环能不能更快
同样会还原系统设置。
"""

from __future__ import annotations

import statistics
import time

from autobot import JDKeyDevice, cursor
from test_accel_off import MOUSEKEYS, read, write

SAFE_X, SAFE_Y = 180, 700


def one_move(km: JDKeyDevice, delta: int) -> int:
    cursor.set_position(SAFE_X, SAFE_Y)
    time.sleep(0.04)
    km.mouse(0, delta, 0)
    prev = cursor.position()
    for _ in range(60):
        time.sleep(0.004)
        cur = cursor.position()
        if cur == prev:
            break
        prev = cur
    return cursor.position()[0] - SAFE_X


def move_to_timing(km, targets, tolerance=1, **kw):
    times, ok, max_err = [], 0, 0
    for tx, ty in targets:
        cursor.set_position(max(0, tx - 300), max(0, ty - 200))
        time.sleep(0.05)
        t0 = time.perf_counter()
        km.move_to(tx, ty, tolerance=tolerance, **kw)
        times.append(time.perf_counter() - t0)
        time.sleep(0.02)
        cx, cy = cursor.position()
        err = max(abs(cx - tx), abs(cy - ty))
        max_err = max(max_err, err)
        ok += err <= tolerance
    return statistics.mean(times), ok, max_err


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
            print("=" * 68)
            print("1) 加速开：40px 的 5 次采样")
            print("=" * 68)
            print("  ", [one_move(km, 40) for _ in range(5)])

            write(MOUSEKEYS(original.iThreshold1, original.iThreshold2, 0))
            time.sleep(0.3)
            print(f"\n已关闭加速 (iAcceleration={read().iAcceleration})\n")

            print("=" * 68)
            print("2) 加速关：40px 的 8 次采样（查异常）")
            print("=" * 68)
            samples = [one_move(km, 40) for _ in range(8)]
            print("  ", samples)
            print(f"   中位数 {statistics.median(samples)}  最小 {min(samples)}  最大 {max(samples)}")

            print()
            print("=" * 68)
            print("3) 加速关 + 放宽单步上限：闭环能多快")
            print("=" * 68)
            print(f"{'max_step':>9} | {'gain':>5} | {'平均耗时':>9} | {'达标':>5} | 最大误差")
            print("-" * 60)
            for max_step, gain in ((30, 0.6), (30, 0.9), (80, 0.6), (127, 0.6), (127, 0.9)):
                secs, ok, err = move_to_timing(
                    km, targets, tolerance=1, max_step=max_step, initial_gain=gain
                )
                print(f"{max_step:>9} | {gain:>5} | {secs * 1000:>7.0f}ms | {ok:>3}/{len(targets)} | {err}px")
    finally:
        write(original)
        time.sleep(0.2)
        after = read()
        print(f"\n设置已还原: 加速={after.iAcceleration}")
        cursor.set_position(*origin)
        print(f"光标已还原到 {origin}")


if __name__ == "__main__":
    main()
