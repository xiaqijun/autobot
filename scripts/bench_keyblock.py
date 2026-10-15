"""验证：`press()` 的耗时是不是被设备的自动弹起模式拖住了。

假设：MODE_AUTO_10MS(0x04) 会在设备侧保持 10ms 才完成，
      导致 WriteFile 阻塞到自动弹起结束。
若成立，则：
  MANUAL(0x05)  ≈ 1ms     （不自动弹起，立刻完成）
  AUTO_10MS(0x04) ≈ 11ms
  AUTO_100MS(0x03) ≈ 101ms
"""

from __future__ import annotations

import statistics
import time

from autobot import JDKeyDevice, Mode

REPEAT = 20


def bench(fn, n: int = REPEAT) -> tuple[float, float]:
    for _ in range(3):
        fn()
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    ts.sort()
    return ts[len(ts) // 2], ts[-1]


def main() -> None:
    with JDKeyDevice() as km:
        print(f"{'操作':<44} {'中位':>9} {'最大':>9}")
        print("-" * 68)

        for name, fn in (
            ("鼠标报文 mouse(0, 0, 0)", lambda: km.mouse(0, 0, 0)),
            ("鼠标报文 mouse(0, 20, 0)", lambda: km.mouse(0, 20, 0)),
            ("键盘 MANUAL(0x05) 按下 a", lambda: km.keyboard(Mode.MANUAL, 0, ["a"])),
            ("键盘 AUTO_10MS(0x04) 按下 a", lambda: km.keyboard(Mode.AUTO_10MS, 0, ["a"])),
            ("键盘 AUTO_100MS(0x03) 按下 a", lambda: km.keyboard(Mode.AUTO_100MS, 0, ["a"])),
            ("键盘 HUMAN(0x01) 按下 a", lambda: km.keyboard(Mode.HUMAN, 0, ["a"])),
            ("press('a') 默认=AUTO_10MS", lambda: km.press("a")),
            ("press('a', mode=MANUAL, hold=0.05)", lambda: km.press("a", mode=Mode.MANUAL, hold=0.05)),
        ):
            med, mx = bench(fn)
            print(f"  {name:<42} {med * 1000:>7.2f}ms {mx * 1000:>7.2f}ms")

        print()
        print("  说明：MANUAL 模式不自动弹起，所以 benchmark 每轮都会留下按下的键；")
        print("        下一轮的同键报文会覆盖它，不会真的卡住键盘。测试结束后统一释放。")
        km.keyboard(Mode.MANUAL, 0, [])
        km.mouse(0)
        print("  已释放全部按键。")


if __name__ == "__main__":
    main()
