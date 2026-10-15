"""判别实验：PostMessage 到底按**哪个坐标**点？

上一轮的结果有混淆：对照组先把硬件鼠标移到了那一行，之后 PostMessage 才点。
所以有两种可能，结论完全不同：

  A. 游戏用消息里的 ``lParam``（客户区坐标）—— 那就能**指哪点哪**，很有用
  B. 游戏用**真实光标位置**（``GetCursorPos``）—— 消息只是个"触发信号"，
     坐标还得靠硬件鼠标挪过去

很多程序是 B（用当前光标位置做命中测试，不信任消息里的坐标）。

三个实验分开测：

  ① 光标在 第2行，PostMessage 点 第2行   -> 应当选中第2行（两种可能都成立）
  ② 光标在 第8行，PostMessage 点 第2行   -> A: 选中第2行 / B: 选中第8行
  ③ 光标在屏幕角落，PostMessage 点 第5行 -> A: 选中第5行 / B: 什么都不发生

判定"哪一行被选中"用**各行背景亮度**：选中行的高亮背景明显更亮。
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

from autobot import cursor  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
MK_LBUTTON = 0x0001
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


def post_click(client, fx: int, fy: int) -> None:
    sx, sy = client.to_screen(fx, fy)
    pt = wintypes.POINT(sx, sy)
    user32.ScreenToClient(wintypes.HWND(client.hwnd), ctypes.byref(pt))
    lp = (pt.y << 16) | (pt.x & 0xFFFF)
    user32.PostMessageW(wintypes.HWND(client.hwnd), WM_MOUSEMOVE, 0, lp)
    time.sleep(0.04)
    user32.PostMessageW(wintypes.HWND(client.hwnd), WM_LBUTTONDOWN, MK_LBUTTON, lp)
    time.sleep(0.09)
    user32.PostMessageW(wintypes.HWND(client.hwnd), WM_LBUTTONUP, 0, lp)


def row_brightness(img: np.ndarray, win, row_top: int, rows: int = 12) -> np.ndarray:
    """逐行的背景亮度（取行左侧一段，避开文字）。"""
    x1, x2 = win.x + 8, win.x + 40   # 最左边一列：图标左侧的纯背景
    out = []
    for i in range(rows):
        y = row_top + i * ROW_PITCH
        if y + ROW_PITCH > win.bottom - 40:
            break
        out.append(float(img[y + 4:y + ROW_PITCH - 4, x1:x2].mean()))
    return np.array(out)


def selected_row(img: np.ndarray, win, row_top: int) -> int:
    b = row_brightness(img, win, row_top)
    if b.size == 0:
        return -1
    return int(np.argmax(b))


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

    # 行区域从列头下面开始。实测列头底边约在 win.y+112
    row_top = win.y + 118
    row_x = win.x + 200
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")
    print(f"行区域起点 y={row_top}，行距 {ROW_PITCH}，点击列 x={row_x}")

    km = JDKeyDevice()
    cover = tk.Tk()
    cover.overrideredirect(True)
    cover.geometry(f"{cover.winfo_screenwidth()}x{cover.winfo_screenheight()}+0+0")
    cover.configure(bg="#0d0d0d")
    cover.attributes("-topmost", True)
    cover.update()
    time.sleep(1.0)

    def show(label: str) -> None:
        img = grab(client)
        b = row_brightness(img, win, row_top)
        sel = int(np.argmax(b)) if b.size else -1
        vals = " ".join(f"{v:5.1f}" for v in b[:10])
        print(f"    {label:<16} 各行亮度 {vals}   -> 选中第 {sel} 行")
        path = SHOTS / f"pm2_{label.replace(' ', '_')}.png"
        ok, buf = cv2.imencode(".png", img[win.y:win.bottom, win.x:win.right])
        if ok:
            buf.tofile(str(path))
        return sel

    try:
        print("\n（全程铺着全屏盖板，游戏被完全盖住）")
        base = show("基线")

        # ① 光标移到第 2 行，PostMessage 也点第 2 行
        print()
        print("① 光标在【第 2 行】+ PostMessage 点【第 2 行】")
        sx, sy = client.to_screen(row_x, row_top + 2 * ROW_PITCH + 11)
        km.move_to(sx, sy)
        time.sleep(0.3)
        print(f"    硬件光标现在 {cursor.position()}")
        post_click(client, row_x, row_top + 2 * ROW_PITCH + 11)
        time.sleep(0.8)
        r1 = show("① 点第2行")

        # ② 光标移到第 8 行（只移，不点），PostMessage 仍点第 2 行
        print()
        print("② 光标移到【第 8 行】+ PostMessage 仍点【第 2 行】")
        sx, sy = client.to_screen(row_x, row_top + 8 * ROW_PITCH + 11)
        km.move_to(sx, sy)
        time.sleep(0.4)
        print(f"    硬件光标现在 {cursor.position()}")
        post_click(client, row_x, row_top + 2 * ROW_PITCH + 11)
        time.sleep(0.8)
        r2 = show("② 点第2行")

        # ③ 光标挪到角落，PostMessage 点第 5 行
        print()
        print("③ 光标移到【屏幕右下角】+ PostMessage 点【第 5 行】")
        km.move_to(1900, 1020)
        time.sleep(0.4)
        print(f"    硬件光标现在 {cursor.position()}")
        post_click(client, row_x, row_top + 5 * ROW_PITCH + 11)
        time.sleep(0.8)
        r3 = show("③ 点第5行")

        print()
        print("=" * 88)
        print("判定")
        print("=" * 88)
        print(f"  ① 光标在第2行、点第2行  -> 选中第 {r1} 行")
        print(f"  ② 光标在第8行、点第2行  -> 选中第 {r2} 行")
        print(f"  ③ 光标在角落、点第5行   -> 选中第 {r3} 行")
        print()
        if r2 == 2 and r3 == 5:
            print("  ✅ A：游戏用消息里的 lParam —— **能指哪点哪**，不依赖光标位置")
        elif r2 == 8 and r3 == r1:
            print("  ➡️ B：游戏用**真实光标位置** —— 消息只是触发信号")
            print("     → 仍然可用！先硬件移动光标到目标，再 PostMessage 送点击")
        elif r3 < 0 or r3 == base:
            print("  ❌ ③ 什么都没发生 —— PostMessage 的坐标不被采用")
        else:
            print("  ⚠️ 结果不一致，需要复查")
            print(f"     （② 选中 {r2}、③ 选中 {r3}）")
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
