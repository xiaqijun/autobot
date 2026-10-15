"""实测 WindowGrabber：按窗口抓屏 + 限帧 + 遮挡 + 帧龄。"""

from __future__ import annotations

import ctypes
import statistics
import sys
import time
import tkinter as tk
from ctypes import wintypes

import numpy as np

sys.path.insert(0, ".")
from autobot.screengrab import GrabberPool, WindowGrabber  # noqa: E402

HWND = 0x3C0882
REGION = (0, 240, 800, 720)   # 只关心一块 800x480

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]


def describe(img: np.ndarray | None, label: str) -> None:
    if img is None:
        print(f"    {label:<20} 拿不到帧")
        return
    a = img.astype(np.int16)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mag = float(max(((r > 200) & (g < 80) & (b > 200)).mean(),
                    ((b > 200) & (g < 80) & (r > 200)).mean()))
    uniq = len(np.unique(img.reshape(-1, 3), axis=0))
    print(f"    {label:<20} shape={str(img.shape):<18} mean={a.mean():>6.1f} uniq={uniq:>7} 洋红={mag*100:>5.1f}%")


def main() -> None:
    eve = wintypes.HWND(HWND)
    if not user32.IsWindow(eve):
        print("句柄无效")
        return
    was_min = bool(user32.IsIconic(eve))
    r = wintypes.RECT()
    root = None
    g = None
    pool = None
    try:
        user32.ShowWindow(eve, 4)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.5)
        user32.GetWindowRect(eve, ctypes.byref(r))
        print(f"EVE 窗口 {r.right - r.left}x{r.bottom - r.top}，只抓区域 {REGION}\n")

        print("=" * 92)
        print("① 基本抓取（fps=5，只保留 800x480 区域）")
        print("=" * 92)
        g = WindowGrabber(HWND, fps=5.0, region=REGION)
        ok = g.wait_ready(6.0)
        print(f"    首帧就绪: {ok}")
        describe(g.latest(), "抓到的画面")
        print(f"    状态: {g.stats}")

        print()
        print("=" * 92)
        print("② 限帧准确性（统计 3 秒内实际帧数与帧龄分布）")
        print("=" * 92)
        ages = []
        t0 = time.monotonic()
        n0 = g.stats["frames"]
        while time.monotonic() - t0 < 3.0:
            g.latest()
            ages.append(g.age)
            time.sleep(0.02)
        n1 = g.stats["frames"]
        ages.sort()
        print(f"    实际帧率 ≈ {(n1 - n0) / 3.0:.1f} fps（目标 5）")
        print(f"    帧龄 中位={ages[len(ages)//2]*1000:.0f}ms  p95={ages[int(len(ages)*0.95)]*1000:.0f}ms")
        print(f"    取帧耗时（用 age 间接反映，latest() 本身零等待）")

        print()
        print("=" * 92)
        print("③ 洋红盖板完全遮挡")
        print("=" * 92)
        root = tk.Tk()
        root.overrideredirect(True)
        root.geometry(f"{r.right - r.left}x{r.bottom - r.top}+{max(0, r.left)}+{max(0, r.top)}")
        root.configure(bg="#FF00FF")
        root.attributes("-topmost", True)
        root.update()
        time.sleep(1.0)
        print("    盖板已铺满")
        describe(g.latest(), "抓到的画面")
        root.destroy()
        root = None
        time.sleep(0.5)

        print()
        print("=" * 92)
        print("④ 多窗口池（模拟多个客户端，各自不同帧率）")
        print("=" * 92)
        pool = GrabberPool()
        pool.add(HWND, fps=2.0, region=REGION)
        time.sleep(1.0)
        for st in pool.report():
            print(f"    0x{st['hwnd']:X}  fps={st['fps']}  frames={st['frames']}  shape={st['shape']}  age={st['age']*1000:.0f}ms")
        describe(pool.latest(HWND), "池子里取帧")

        print()
        print("=" * 92)
        print("⑤ 最小化（预期拿不到）")
        print("=" * 92)
        g.close()
        user32.ShowWindow(eve, 6)
        time.sleep(1.5)
        print(f"    IsIconic={bool(user32.IsIconic(eve))}")
        g2 = WindowGrabber(HWND, fps=2.0, region=REGION, ready_timeout=6.0)
        print(f"    首帧就绪: {g2.wait_ready(3.0)}   latest()={'有' if g2.latest() is not None else '无'}")
        g2.close()
    finally:
        if root is not None:
            root.destroy()
        if pool is not None:
            pool.close()
        if g is not None:
            g.close()
        if was_min:
            user32.ShowWindow(eve, 6)
        print()
        print(f"清理完成（EVE 恢复最小化={was_min}）")


if __name__ == "__main__":
    main()
