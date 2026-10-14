"""实测：用闭环 move_to 做绝对定位，看能精确到什么程度。

会真的移动光标，结束后还原到原位。
"""

from __future__ import annotations

import random
import time

from autobot import JDKeyDevice
from autobot import cursor


def run_target(km: JDKeyDevice, tx: int, ty: int, *, tolerance: int, settle: float) -> tuple[int, int, int, float]:
    """把光标挪到远处再走回目标，返回 (步数, 最终误差x, 最终误差y, 耗时秒)。"""
    # 先离远一点，避免每次都从目标附近出发（那样太容易）
    cursor.set_position(max(0, tx - 300), max(0, ty - 200))
    time.sleep(0.05)

    t0 = time.perf_counter()
    steps = km.move_to(tx, ty, tolerance=tolerance, settle=settle)
    elapsed = time.perf_counter() - t0
    time.sleep(0.02)
    cx, cy = cursor.position()
    return steps, abs(cx - tx), abs(cy - ty), elapsed


def main() -> None:
    origin = cursor.position()
    w, h = cursor.screen_size()
    print(f"屏幕分辨率: {w}x{h}")
    print(f"光标原位: {origin}")
    print(f"系统设置: 指针速度={_speed()}/20")
    print()

    rng = random.Random(20261015)
    targets = [
        (100, 100),
        (w // 2, h // 2),
        (w - 150, h - 150),
        (w // 2, 80),
        (80, h // 2),
    ]
    targets += [(rng.randrange(60, w - 60), rng.randrange(60, h - 60)) for _ in range(5)]

    with JDKeyDevice() as km:
        for tolerance in (2, 1):
            print("=" * 66)
            print(f"容差 tolerance={tolerance}px")
            print("=" * 66)
            print(f"{'目标':>16} | {'步数':>4} | {'误差':>9} | {'耗时':>7} | 结果")
            print("-" * 74)
            ok = 0
            total_steps = 0
            total_time = 0.0
            max_err = 0
            for tx, ty in targets:
                steps, ex, ey, secs = run_target(km, tx, ty, tolerance=tolerance, settle=0.005)
                err = max(ex, ey)
                max_err = max(max_err, err)
                total_steps += steps
                total_time += secs
                good = err <= tolerance
                ok += good
                print(f"{tx:>7},{ty:>7} | {steps:>4} | {ex:>3},{ey:>3} | {secs * 1000:>5.0f}ms | {'OK' if good else '未达标'}")
            print("-" * 74)
            print(
                f"达标 {ok}/{len(targets)}，平均 {total_steps / len(targets):.1f} 步 / "
                f"{total_time / len(targets) * 1000:.0f}ms，最大误差 {max_err}px"
            )
            print()

    cursor.set_position(*origin)
    print(f"光标已还原到 {origin}")


def _speed() -> int:
    import ctypes

    v = ctypes.c_int()
    ctypes.WinDLL("user32").SystemParametersInfoW(0x0070, 0, ctypes.byref(v), 0)
    return v.value


if __name__ == "__main__":
    main()
