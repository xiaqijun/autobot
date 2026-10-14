"""测量控制通道的报文吞吐能力 —— 拟人化轨迹能用多细的步长。

发的是「零位移」报文（dx=dy=0，不移动光标、不按键），完全无害。
"""

from __future__ import annotations

import time

from autobot import JDKeyDevice


def main() -> None:
    with JDKeyDevice() as km:
        print("控制通道报文吞吐测量（空报文，无副作用）\n")
        print(f"{'报文数':>8} | {'耗时':>9} | {'速率':>12} | 平均每条")
        print("-" * 56)
        for n in (100, 500, 2000, 5000):
            km.mouse(0, 0, 0)  # 预热
            t0 = time.perf_counter()
            for _ in range(n):
                km.mouse(0, 0, 0)
            dt = time.perf_counter() - t0
            print(f"{n:>8} | {dt * 1000:>7.0f}ms | {n / dt:>9.0f} 条/秒 | {dt / n * 1e6:>6.0f}µs")

        print()
        print("结论参考：")
        print("  · 拟人轨迹通常每个动作发 20~60 条报文")
        print("  · 按上面速率，发送本身的开销远小于人类动作的时间尺度")


if __name__ == "__main__":
    main()
