"""对比实测：关闭「提高指针精确度」前后的差异。

会临时改系统设置，**无论成功失败都会在 finally 里还原**。
"""

from __future__ import annotations

import ctypes
import statistics
import time

from autobot import JDKeyDevice, cursor

SPI_GETMOUSE = 0x0003
SPI_SETMOUSE = 0x0004
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

_user32 = ctypes.WinDLL("user32")


class MOUSEKEYS(ctypes.Structure):
    _fields_ = [
        ("iThreshold1", ctypes.c_uint),
        ("iThreshold2", ctypes.c_uint),
        ("iAcceleration", ctypes.c_uint),
    ]


def read() -> MOUSEKEYS:
    mk = MOUSEKEYS()
    _user32.SystemParametersInfoW(SPI_GETMOUSE, 0, ctypes.byref(mk), 0)
    return mk


def write(mk: MOUSEKEYS) -> bool:
    return bool(
        _user32.SystemParametersInfoW(
            SPI_SETMOUSE, 0, ctypes.byref(mk), SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
        )
    )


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


def curve(km: JDKeyDevice, deltas: list[int], repeats: int = 3) -> dict[int, int]:
    return {d: int(statistics.median([one_move(km, d) for _ in range(repeats)])) for d in deltas}


def move_to_timing(km: JDKeyDevice, targets, tolerance: int = 1) -> tuple[float, int, int]:
    """返回 (平均耗时秒, 达标数, 最大误差)。"""
    times, ok, max_err = [], 0, 0
    for tx, ty in targets:
        cursor.set_position(max(0, tx - 300), max(0, ty - 200))
        time.sleep(0.05)
        t0 = time.perf_counter()
        km.move_to(tx, ty, tolerance=tolerance)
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
    print(
        f"原始设置: 阈值1={original.iThreshold1} 阈值2={original.iThreshold2} "
        f"加速={original.iAcceleration}"
    )
    print()

    w, h = cursor.screen_size()
    targets = [
        (100, 100), (w // 2, h // 2), (w - 150, h - 150),
        (w // 2, 80), (80, h // 2), (492, 263), (961, 552),
        (81, 899), (1746, 101), (121, 684),
    ]
    deltas = [7, 10, 20, 40, 80, 127]

    try:
        with JDKeyDevice() as km:
            print("=" * 68)
            print("【加速 开】基线")
            print("=" * 68)
            on_curve = curve(km, deltas)
            print("单次位移 -> 实际:", on_curve)
            secs, ok, err = move_to_timing(km, targets)
            print(f"move_to: 平均 {secs * 1000:.0f}ms，达标 {ok}/{len(targets)}，最大误差 {err}px")
            print()

            # 关闭加速
            off = MOUSEKEYS(original.iThreshold1, original.iThreshold2, 0)
            if not write(off):
                print("!! 无法修改设置，放弃测试")
                return
            time.sleep(0.3)
            now = read()
            print(f"已关闭加速 (iAcceleration now = {now.iAcceleration})")
            print()

            print("=" * 68)
            print("【加速 关】对比")
            print("=" * 68)
            off_curve = curve(km, deltas)
            print("单次位移 -> 实际:", off_curve)
            secs2, ok2, err2 = move_to_timing(km, targets)
            print(f"move_to: 平均 {secs2 * 1000:.0f}ms，达标 {ok2}/{len(targets)}，最大误差 {err2}px")
            print()

            print("=" * 68)
            print("对比")
            print("=" * 68)
            print(f"{'单次位移':>8} | {'加速开':>7} | {'加速关':>7} | 加速关的比例")
            print("-" * 46)
            for d in deltas:
                a, b = on_curve[d], off_curve[d]
                print(f"{d:>8} | {a:>7} | {b:>7} | {b / d:>5.2f}x")
            print("-" * 46)
            print(f"move_to 耗时: {secs * 1000:.0f}ms -> {secs2 * 1000:.0f}ms"
                  f"  （{(secs - secs2) / secs * 100:+.0f}%）")
            print(f"move_to 精度: 最大误差 {err}px -> {err2}px")
    finally:
        write(original)
        time.sleep(0.2)
        after = read()
        print(f"设置已还原: 阈值1={after.iThreshold1} 阈值2={after.iThreshold2} 加速={after.iAcceleration}")
        cursor.set_position(*origin)
        print(f"光标已还原到 {origin}")


if __name__ == "__main__":
    main()
