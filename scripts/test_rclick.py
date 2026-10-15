"""右击专项：PostMessage 能不能弹出右键菜单？

左键已经证实可用（且用消息里的 lParam 坐标，不依赖真实光标）。但上一轮
右击没弹出菜单 —— 这件事必须查清，因为"选异常点 → 跃迁"靠的就是右键菜单。

试四种送法：
  A. 朴素的 WM_RBUTTONDOWN / UP
  B. 加 WM_MOUSEMOVE 预热 + 拉长按住时间
  C. 额外补一条 WM_CONTEXTMENU（有些程序靠它弹菜单）
  D. **对照组**：把游戏置顶后用硬件鼠标右键 —— 验证原型里右击本来是好使的

全程盖板铺着（除了 D），用来证明不置顶也能操作。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice, MouseButton  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import (  # noqa: E402
    drop_topmost,
    find_eve_clients,
    raise_window,
)

user32 = ctypes.WinDLL("user32", use_last_error=True)
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0204, 0x0205
WM_CONTEXTMENU = 0x007B
MK_RBUTTON = 0x0002
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ScreenToClient.restype = wintypes.BOOL

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"
ROW_PITCH = 22


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def client_point(client, fx: int, fy: int) -> int:
    sx, sy = client.to_screen(fx, fy)
    pt = wintypes.POINT(sx, sy)
    user32.ScreenToClient(wintypes.HWND(client.hwnd), ctypes.byref(pt))
    return (pt.y << 16) | (pt.x & 0xFFFF)


def whole_delta(a: np.ndarray, b: np.ndarray, win) -> float:
    return float(np.abs(
        a[win.y:win.bottom, win.x:win.right].astype(np.int16)
        - b[win.y:win.bottom, win.x:win.right].astype(np.int16)
    ).mean())


def close_menu(client, win) -> None:
    """点窗口外的空白处关掉菜单。"""
    lp = client_point(client, max(4, win.x - 80), min(1030, win.bottom + 40))
    for msg, wp in ((WM_MOUSEMOVE, 0), (WM_LBUTTONDOWN, 0x0001), (WM_LBUTTONUP, 0)):
        user32.PostMessageW(wintypes.HWND(client.hwnd), msg, wp, lp)
        time.sleep(0.05)
    time.sleep(0.4)


def save(img: np.ndarray, name: str) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", img)
    if ok:
        buf.tofile(str(path))
    return path


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    win = finder.find_best(grab(client), "scanner")
    if win is None:
        print("没找到扫描器窗口")
        return 1

    row_top = win.y + 118
    row_x = win.x + 200
    ty = row_top + 2 * ROW_PITCH + 11
    lp = client_point(client, row_x, ty)
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")
    print(f"右击目标 画面({row_x},{ty})  客户区 lParam=0x{lp:08X}")

    cover = tk.Tk()
    cover.overrideredirect(True)
    cover.geometry(f"{cover.winfo_screenwidth()}x{cover.winfo_screenheight()}+0+0")
    cover.configure(bg="#0d0d0d")
    cover.attributes("-topmost", True)
    cover.update()
    time.sleep(1.0)

    hwnd = wintypes.HWND(client.hwnd)
    results: list[tuple[str, float]] = []

    def trial(name: str, send) -> float:
        before = grab(client)
        send()
        time.sleep(1.0)
        after = grab(client)
        d = whole_delta(before, after, win)
        results.append((name, d))
        print(f"  {name:<30} 整窗变化 {d:6.2f}  "
              f"{'✅ 有东西弹出' if d > 3 else '无变化'}")
        if d > 3:
            save(after[win.y:win.bottom, win.x:win.right], f"rclick_{name}.png")
        close_menu(client, win)
        return d

    try:
        print("\n（盖板铺着，游戏被完全盖住）")

        def variant_a() -> None:
            user32.PostMessageW(hwnd, WM_RBUTTONDOWN, MK_RBUTTON, lp)
            time.sleep(0.09)
            user32.PostMessageW(hwnd, WM_RBUTTONUP, 0, lp)

        def variant_b() -> None:
            user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lp)
            time.sleep(0.12)
            user32.PostMessageW(hwnd, WM_RBUTTONDOWN, MK_RBUTTON, lp)
            time.sleep(0.28)
            user32.PostMessageW(hwnd, WM_RBUTTONUP, 0, lp)

        def variant_c() -> None:
            user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lp)
            time.sleep(0.08)
            user32.PostMessageW(hwnd, WM_RBUTTONDOWN, MK_RBUTTON, lp)
            time.sleep(0.12)
            user32.PostMessageW(hwnd, WM_RBUTTONUP, 0, lp)
            time.sleep(0.08)
            user32.PostMessageW(hwnd, WM_CONTEXTMENU, int(client.hwnd), lp)

        trial("A_朴素RBUTTON", variant_a)
        trial("B_预热+长按", variant_b)
        trial("C_补CONTEXTMENU", variant_c)

        # ---- D 对照组：置顶 + 硬件右键 ----
        print()
        print("  对照组需要置顶（硬件输入的前提）")
        try:
            cover.destroy()
        except tk.TclError:
            pass
        time.sleep(0.4)
        raise_window(client.hwnd)
        time.sleep(0.9)
        km = JDKeyDevice()
        before = grab(client)
        km.move_to(*client.to_screen(row_x, ty))
        time.sleep(0.3)
        km.click(MouseButton.RIGHT)
        time.sleep(1.2)
        after = grab(client)
        d = whole_delta(before, after, win)
        print(f"  {'D_对照组_置顶+硬件右键':<30} 整窗变化 {d:6.2f}  "
              f"{'✅ 有东西弹出' if d > 3 else '无变化'}")
        if d > 3:
            p = save(after[win.y:win.bottom, win.x:win.right], "rclick_D_硬件.png")
            print(f"     截图 {p}")
        drop_topmost(client.hwnd)
        time.sleep(0.3)

        print()
        print("=" * 84)
        print("结论")
        print("=" * 84)
        ok_pm = [n for n, d in results if d > 3]
        print(f"  PostMessage 右击: {ok_pm if ok_pm else '全部无效'}")
        print(f"  置顶+硬件右击:    {'有效' if d > 3 else '也无效（那问题不在 PostMessage）'}")
        if not ok_pm and d > 3:
            print()
            print("  ➡️ 左键可以用 PostMessage，**右键不行** —— 右键走的是另一条路。")
            print("     要弹右键菜单，只能：置顶 + 硬件鼠标右键。")
    finally:
        try:
            cover.destroy()
        except tk.TclError:
            pass
        time.sleep(0.3)
        print("\n盖板已撤除")
    return 0


if __name__ == "__main__":
    sys.exit(main())
