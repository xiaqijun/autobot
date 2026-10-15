"""深入验证 PostMessage：左键能不能选中行、右键能不能弹出菜单。

上一轮已经证明 PostMessage 能引起画面变化（13.10），但"有变化"不等于
"真的点到了"。这一轮做两件更严格的事：

  ① **左键**：连点两行，看是不是"前一行取消高亮、后一行高亮"（真选中才有这行为）
  ② **右键**：看会不会弹出右键菜单 —— 这才是"选异常点 → 跃迁"真正需要的

全程铺着全屏盖板（游戏被完全盖住），用来证明**不需要置顶**。
两处都存图，供肉眼确认。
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

from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, is_clickable  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0204, 0x0205
MK_LBUTTON, MK_RBUTTON = 0x0001, 0x0002

user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ScreenToClient.restype = wintypes.BOOL

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def post_click(client, fx: int, fy: int, *, right: bool = False) -> None:
    sx, sy = client.to_screen(fx, fy)
    pt = wintypes.POINT(sx, sy)
    user32.ScreenToClient(wintypes.HWND(client.hwnd), ctypes.byref(pt))
    lp = (pt.y << 16) | (pt.x & 0xFFFF)
    down, up = (WM_RBUTTONDOWN, WM_RBUTTONUP) if right else (WM_LBUTTONDOWN, WM_LBUTTONUP)
    flag = MK_RBUTTON if right else MK_LBUTTON
    user32.PostMessageW(wintypes.HWND(client.hwnd), WM_MOUSEMOVE, 0, lp)
    time.sleep(0.04)
    user32.PostMessageW(wintypes.HWND(client.hwnd), down, flag, lp)
    time.sleep(0.09)
    user32.PostMessageW(wintypes.HWND(client.hwnd), up, 0, lp)


def crop(img: np.ndarray, region: tuple[int, int, int, int],
         expand: int = 0) -> np.ndarray:
    x1, y1, x2, y2 = region
    return img[max(0, y1 - expand):y2 + expand, max(0, x1 - expand):x2 + expand]


def save(img: np.ndarray, name: str, scale: int = 2) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise ValueError("编码失败")
    buf.tofile(str(path))
    return path


def row_delta(a: np.ndarray, b: np.ndarray, row_top: int, win) -> np.ndarray:
    """逐行的变化量，用来判断"哪一行变了"。"""
    x1, x2 = win.x + 60, win.right - 40
    return np.array([
        float(np.abs(a[y:y + 22, x1:x2].astype(np.int16)
                    - b[y:y + 22, x1:x2].astype(np.int16)).mean())
        for y in range(row_top, min(row_top + 22 * 16, win.bottom - 30), 22)
    ])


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
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")

    row_top = win.y + 120
    row_x = win.x + 200

    cover = tk.Tk()
    cover.overrideredirect(True)
    cover.geometry(f"{cover.winfo_screenwidth()}x{cover.winfo_screenheight()}+0+0")
    cover.configure(bg="#101010")
    cover.attributes("-topmost", True)
    cover.update()
    time.sleep(1.0)

    try:
        print(f"\n盖板已铺满。该点能否点到游戏 = {is_clickable(client, row_x, row_top + 11)}")
        print("（False = 确认被盖住，下面全部靠 PostMessage）")

        # ---------------- ① 左键选行 ----------------
        print()
        print("=" * 84)
        print("① 左键：连点两行，看是不是「前一行取消、后一行高亮」")
        print("=" * 84)
        base = grab(client)
        post_click(client, row_x, row_top + 11)
        time.sleep(0.7)
        after_a = grab(client)
        d_a = row_delta(base, after_a, row_top, win)
        hit_a = int(np.argmax(d_a))
        print(f"  点第 {hit_a} 行后，各行变化量: "
              f"{[round(v, 1) for v in d_a[:8]]}")
        print(f"    → 变化最大的是第 {hit_a} 行（{d_a[hit_a]:.1f}）"
              f"{'  ✅ 就是被点的那行' if hit_a == 0 else ''}")

        post_click(client, row_x, row_top + 22 * 5 + 11)
        time.sleep(0.7)
        after_b = grab(client)
        d_b = row_delta(after_a, after_b, row_top, win)
        hit_b = int(np.argmax(d_b))
        print(f"  再点第 5 行后，各行变化量: "
              f"{[round(v, 1) for v in d_b[:8]]}")
        print(f"    → 变化最大的是第 {hit_b} 行（{d_b[hit_b]:.1f}）")
        selected = hit_b == 5 and d_b[hit_a] > 1
        print(f"  {'✅' if selected else '⚠️'} 第 {hit_a} 行也变了（"
              f"{d_b[hit_a]:.1f}）= 前一行取消高亮；"
              f"第 5 行变化最大 = 新行高亮")
        p1 = save(crop(after_b, win.region(), 0), "pm_select.png", 1)
        print(f"  选中态截图  {p1}")

        # ---------------- ② 右键菜单 ----------------
        print()
        print("=" * 84)
        print("② 右键：看会不会弹出菜单（「选异常点 → 跃迁」真正需要的）")
        print("=" * 84)
        before_r = grab(client)
        post_click(client, row_x, row_top + 11, right=True)
        time.sleep(1.0)
        after_r = grab(client)
        d_r = row_delta(before_r, after_r, row_top, win)
        # 菜单会盖住一大片，所以看整个窗口区域的平均变化
        wx1, wy1, wx2, wy2 = win.region()
        whole = float(np.abs(
            before_r[wy1:wy2, wx1:wx2].astype(np.int16)
            - after_r[wy1:wy2, wx1:wx2].astype(np.int16)).mean())
        print(f"  整窗平均变化 = {whole:.2f}")
        print(f"  各行变化量 = {[round(v, 1) for v in d_r[:8]]}")
        menu = whole > 3
        print(f"  {'✅ 有东西弹出来了 —— 右键菜单生效' if menu else '❌ 整窗几乎没变，没弹菜单'}")
        p2 = save(crop(after_r, win.region(), 0), "pm_menu.png", 1)
        p3 = save(crop(before_r, win.region(), 0), "pm_before_menu.png", 1)
        print(f"  右键后截图  {p2}")
        print(f"  右键前截图  {p3}")

        # 关掉可能弹出的菜单：点窗口外一处空白（用 PostMessage）
        post_click(client, win.x - 60, win.bottom + 40)
        time.sleep(0.5)
        print("\n已尝试关闭菜单")
    finally:
        try:
            cover.destroy()
        except tk.TclError:
            pass
        time.sleep(0.4)
        print("盖板已撤除")
    return 0


if __name__ == "__main__":
    sys.exit(main())
