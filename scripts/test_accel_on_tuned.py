"""加速「开」时，调参数能不能也达到很快的闭环速度？"""

from __future__ import annotations

import statistics
import time

from autobot import JDKeyDevice, cursor
from test_accel_followup import move_to_timing


def main() -> None:
    origin = cursor.position()
    w, h = cursor.screen_size()
    targets = [
        (100, 100), (w // 2, h // 2), (w - 150, h - 150),
        (w // 2, 80), (80, h // 2), (492, 263), (961, 552),
        (81, 899), (1746, 101), (121, 684),
    ]
    with JDKeyDevice() as km:
        print("加速【开】时，不同参数下的闭环耗时（容差 1px）")
        print(f"{'max_step':>9} | {'gain':>5} | {'平均耗时':>9} | {'达标':>5} | 最大误差")
        print("-" * 60)
        for max_step, gain in ((30, 0.6), (30, 0.9), (60, 0.6), (127, 0.6), (127, 0.9)):
            secs, ok, err = move_to_timing(
                km, targets, tolerance=1, max_step=max_step, initial_gain=gain
            )
            print(f"{max_step:>9} | {gain:>5} | {secs * 1000:>7.0f}ms | {ok:>3}/{len(targets)} | {err}px")
    cursor.set_position(*origin)
    print(f"\n光标已还原到 {origin}")


if __name__ == "__main__":
    main()
