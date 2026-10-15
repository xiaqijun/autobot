"""当前方案的端到端性能基准 —— 同一轮内测完，数据可比。

链路：截屏 → 定位 → 执行
并列出各环节当前使用的参数。
"""

from __future__ import annotations

import ctypes
import statistics
import time
from ctypes import wintypes

import cv2
import dxcam
import numpy as np

import sys
sys.path.insert(0, ".")
from test_minimized_capture import PW_RENDERFULLCONTENT, grab  # noqa: E402

from autobot import JDKeyDevice, cursor  # noqa: E402

HWND = 0x3C0882

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
SW_MINIMIZE, SW_SHOWNOACTIVATE = 6, 4


def bench(fn, n: int = 20, warm: int = 3) -> tuple[float, float]:
    for _ in range(warm):
        fn()
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    ts.sort()
    return statistics.median(ts), ts[int(len(ts) * 0.95)]


def next_frame(cam, timeout: float = 2.0):
    """dxcam 在没有新帧时返回 None，这里阻塞等到一帧为止。"""
    end = time.time() + timeout
    while time.time() < end:
        f = cam.grab()
        if f is not None:
            return f
        time.sleep(0.002)
    raise RuntimeError("dxcam 长时间拿不到帧")


def bench_new_frame(cam, n: int = 30) -> tuple[float, float]:
    """测「拿到一帧新画面」的耗时（含等待垂直同步的真实延迟）。"""
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        next_frame(cam)
        ts.append(time.perf_counter() - t0)
    ts.sort()
    return ts[len(ts) // 2], ts[int(len(ts) * 0.95)]


def row(name: str, med: float, p95: float | None = None, extra: str = "") -> None:
    p = f"{p95 * 1000:>8.2f}" if p95 is not None else f"{'-':>8}"
    print(f"  {name:<40} {med * 1000:>8.2f}ms {p:>8}ms   {extra}")


def main() -> None:
    eve = wintypes.HWND(HWND)
    has_eve = bool(user32.IsWindow(eve))
    was_min = bool(user32.IsIconic(eve)) if has_eve else None
    r = wintypes.RECT()

    cam = dxcam.create(output_color="BGR")
    try:
        if has_eve:
            user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
            time.sleep(1.2)
            user32.GetWindowRect(eve, ctypes.byref(r))

        print("=" * 100)
        print("当前使用的参数")
        print("=" * 100)
        print("  设备控制  move_to      max_step=80  gain=0.6  tolerance=2  max_steps=60  settle=5ms")
        print("  拟人化    HumanProfile speed=1.0  curvature=0.12  tremor=0.4  过冲概率=0.3")
        print("  报文      mouse()/keyboard() 每帧 65 字节，设备 1ms 轮询上限 → 1000 条/秒")
        print("  截屏      PrintWindow(PW_RENDERFULLCONTENT) / dxcam(DXGI)")
        print("  定位      OpenCV 模板匹配 / OCR（尚未接入）")
        print()

        print("=" * 100)
        print("① 截屏")
        print("=" * 100)
        med, p95 = bench_new_frame(cam, n=40)
        f = next_frame(cam)
        h, w = f.shape[:2]
        row("dxcam 等到一帧新画面", med, p95, f"{w}x{h}  受桌面刷新率限制")
        med, p95 = bench(lambda: (cam.grab(), cam.grab()), n=40)
        row("dxcam 连续两次 grab（含缓存命中）", med / 2, p95 / 2, "缓存命中时几乎瞬时")
        if has_eve:
            ww, wh = r.right - r.left, r.bottom - r.top
            med, p95 = bench(lambda: grab(eve, ww, wh, PW_RENDERFULLCONTENT), n=20)
            row("PrintWindow(RENDERFULLCONTENT) 抓窗口", med, p95, f"{ww}x{wh}  可抓遮挡")

        print()
        print("=" * 100)
        print("② 定位（OpenCV 模板匹配，模板 100x40）")
        print("=" * 100)
        screen = next_frame(cam)
        tpl = screen[400:440, 600:700].copy()
        region = screen[300:700, 400:1000].copy()
        med, p95 = bench(lambda: cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED), n=15)
        row("全屏 1920x1080  TM_CCOEFF_NORMED", med, p95, "最慢但最稳")
        med, p95 = bench(lambda: cv2.matchTemplate(screen, tpl, cv2.TM_SQDIFF_NORMED), n=15)
        row("全屏 1920x1080  TM_SQDIFF_NORMED", med, p95, "更快")
        med, p95 = bench(lambda: cv2.matchTemplate(region, tpl, cv2.TM_CCOEFF_NORMED), n=30)
        row("局部 600x400    TM_CCOEFF_NORMED", med, p95, "只搜关心的区域 ← 推荐")

        print()
        print("=" * 100)
        print("③ 执行（设备）")
        print("=" * 100)
        stats: dict[str, float] = {}
        with JDKeyDevice() as km:
            med, p95 = bench(lambda: km.mouse(0, 20, 0), n=30)
            stats["mouse"] = med
            row("单条鼠标报文（20px）", med, p95, "含 USB 1ms 轮询")
            med, p95 = bench(lambda: km.mouse(0, 0, 0), n=30)
            row("单条空报文（0px）", med, p95, "对比：位移不影响耗时")
            med, p95 = bench(lambda: km.press("f1"), n=30)
            stats["key"] = med
            row("按一次键（F1，AUTO_10MS）", med, p95, "单条报文")
            med, p95 = bench(lambda: km.click(), n=20)
            stats["click"] = med
            row("拟人点击 click_human()", med, p95, "含随机停顿 40~180ms + 按住 50~130ms")

            targets = [(300, 300), (960, 540), (1600, 800), (500, 900), (1200, 200)]
            ts = []
            for _ in range(4):
                for tx, ty in targets:
                    cursor.set_position(max(0, tx - 300), max(0, ty - 200))
                    time.sleep(0.05)
                    t0 = time.perf_counter()
                    km.move_to(tx, ty, tolerance=2)
                    ts.append(time.perf_counter() - t0)
            ts.sort()
            stats["moveto"] = ts[len(ts) // 2]
            row("move_to 闭环定位（容差 2px）", stats["moveto"], ts[int(len(ts) * 0.95)], f"{len(ts)} 次采样")

        print()
        print("=" * 100)
        print("④ 完整一轮「看到 → 定位 → 点到」")
        print("=" * 100)
        frm = stats.get("mouse", 0.0)
        cap_r, _ = bench_new_frame(cam, n=20)
        match_r, _ = bench(lambda: cv2.matchTemplate(region, tpl, cv2.TM_CCOEFF_NORMED), n=20)
        print(f"  等一帧 + 局部模板匹配            ≈ {(cap_r + match_r) * 1000:>7.1f}ms   高频巡检")
        print(f"  PrintWindow 抓窗 + 局部匹配      ≈ {(0.033 + match_r) * 1000:>7.1f}ms   被遮挡的客户端")
        print(f"  + move_to({stats['moveto'] * 1000:.0f}ms) + 点击({stats['click'] * 1000:.0f}ms)"
              f"        ≈ {(cap_r + match_r + stats['moveto'] + stats['click']) * 1000:>7.1f}ms   完整闭环")
        print(f"  纯按键路径（不移动鼠标）        ≈ {(cap_r + match_r + stats['key']) * 1000:>7.1f}ms   EVE 战斗就是这条")
        print()
        print(f"  7 个客户端巡检一轮               ≈ {(0.033 + match_r) * 7 * 1000:>7.1f}ms   PrintWindow，仅巡检")
    finally:
        cam.release()
        if has_eve and was_min:
            user32.ShowWindow(eve, SW_MINIMIZE)
        print()
        print(f"清理完成（EVE 恢复最小化={was_min}）")


if __name__ == "__main__":
    main()
