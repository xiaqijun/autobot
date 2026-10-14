"""实测 Windows 指针加速：放大倍数到底取决于什么。

测三件事：
  1. 系统当前的加速参数（指针速度、两个阈值、加速开关）
  2. 单次位移与放大倍数的关系（加速曲线）
  3. 发送节奏（间隔时间）对放大的影响（速度相关性）

会真的移动光标，结束后还原原位。
"""

from __future__ import annotations

import ctypes
import statistics
import time

from autobot import JDKeyDevice, cursor

SPI_GETMOUSE = 0x0003
SPI_GETMOUSESPEED = 0x0070

# Windows 的指针速度档位 -> 实际倍率（1~20 档）
SPEED_SCALE = {
    1: 0.03125, 2: 0.0625, 3: 0.125, 4: 0.25, 5: 0.375,
    6: 0.5, 7: 0.625, 8: 0.75, 9: 0.875, 10: 1.0,
    11: 1.25, 12: 1.5, 13: 1.75, 14: 2.0, 15: 2.25,
    16: 2.5, 17: 2.75, 18: 3.0, 19: 3.25, 20: 3.5,
}


class MOUSEKEYS(ctypes.Structure):
    _fields_ = [
        ("iThreshold1", ctypes.c_uint),
        ("iThreshold2", ctypes.c_uint),
        ("iAcceleration", ctypes.c_uint),
    ]


def settings() -> tuple[int, MOUSEKEYS]:
    u = ctypes.WinDLL("user32")
    speed = ctypes.c_int()
    u.SystemParametersInfoW(SPI_GETMOUSESPEED, 0, ctypes.byref(speed), 0)
    mk = MOUSEKEYS()
    u.SystemParametersInfoW(SPI_GETMOUSE, 0, ctypes.byref(mk), 0)
    return speed.value, mk


SAFE_X, SAFE_Y = 180, 700


def measure_once(km: JDKeyDevice, delta: int) -> int:
    """复位到安全起点，发一次位移，返回实际像素位移。"""
    cursor.set_position(SAFE_X, SAFE_Y)
    time.sleep(0.04)
    km.mouse(0, delta, 0)
    # 等落定
    prev = cursor.position()
    for _ in range(60):
        time.sleep(0.004)
        cur = cursor.position()
        if cur == prev:
            break
        prev = cur
    return cursor.position()[0] - SAFE_X


def curve(km: JDKeyDevice, deltas: list[int], repeats: int = 3) -> dict[int, tuple[int, float]]:
    out = {}
    for d in deltas:
        samples = [measure_once(km, d) for _ in range(repeats)]
        actual = int(statistics.median(samples))
        out[d] = (actual, actual / d if d else 0.0)
    return out


def rhythm(km: JDKeyDevice, steps: int, size: int, delay: float) -> int:
    """连续 steps 次 size 位移，间隔 delay 秒，返回总位移。"""
    cursor.set_position(SAFE_X, SAFE_Y)
    time.sleep(0.04)
    for _ in range(steps):
        km.mouse(0, size, 0)
        if delay:
            time.sleep(delay)
    prev = cursor.position()
    for _ in range(80):
        time.sleep(0.004)
        cur = cursor.position()
        if cur == prev:
            break
        prev = cur
    return cursor.position()[0] - SAFE_X


def main() -> None:
    origin = cursor.position()
    speed, mk = settings()
    print("=" * 70)
    print("1) 系统加速参数")
    print("=" * 70)
    print(f"  指针速度 SPI_GETMOUSESPEED = {speed}/20  → 基础倍率约 {SPEED_SCALE.get(speed, '?')}x")
    print(f"  提高指针精确度（加速）= {'开' if mk.iAcceleration else '关'}")
    print(f"  阈值1 iThreshold1 = {mk.iThreshold1}   （低于此值不加速）")
    print(f"  阈值2 iThreshold2 = {mk.iThreshold2}")
    print(f"  加速档位 iAcceleration = {mk.iAcceleration}")
    print()

    with JDKeyDevice() as km:
        print("=" * 70)
        print("2) 单次位移 → 实际位移（加速曲线）")
        print("=" * 70)
        print(f"{'发送':>6} | {'实际':>6} | {'放大':>7} | 柱状")
        print("-" * 70)
        deltas = [1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 30, 40, 60, 80, 100, 127]
        data = curve(km, deltas)
        for d in deltas:
            actual, ratio = data[d]
            bar = "#" * min(40, int(ratio * 16))
            print(f"{d:>6} | {actual:>6} | {ratio:>6.2f}x | {bar}")
        print()

        print("=" * 70)
        print("3) 发送节奏的影响")
        print("=" * 70)
        for size, steps in ((10, 10), (30, 4), (60, 2)):
            print(f"  ── 每次 {size}px × {steps} 次（合计 {size * steps}px 报文）")
            print(f"  {'间隔':>10} | {'实际位移':>8} | 相对报文量")
            print("  " + "-" * 40)
            for delay in (0.0, 0.005, 0.02, 0.1, 0.3):
                total = rhythm(km, steps=steps, size=size, delay=delay)
                label = f"{delay * 1000:.0f}ms"
                print(f"  {label:>10} | {total:>8} | {total / (size * steps):>7.2f}x")
            print()

    cursor.set_position(*origin)
    print(f"光标已还原到 {origin}")


if __name__ == "__main__":
    main()
