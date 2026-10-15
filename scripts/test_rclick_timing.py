"""时序排查：精确复刻 test_rclick.py 变体 C 的送法，逐项对比。

已知：
  · test_rclick.py 变体 C（0.08 / 0.12 / 0.08 的间隔）**成功弹出了菜单**
  · softinput.post_click（0.04 / 0.09 / 0.04）弹不出来

两者送的消息完全一样，只有间隔不同。所以逐个试时序，看是不是时序敏感。
每次点击后**立刻（0.4s）抓一帧** —— 万一菜单弹出来又自己关了，慢抓就抓不到。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.softinput import close_menu, client_point, pack_lparam, post_mouse  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"

WM_MOUSEMOVE, WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0200, 0x0204, 0x0205
WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202
WM_CONTEXTMENU = 0x007B
MK_RBUTTON, MK_LBUTTON = 0x0002, 0x0001

u = ctypes.WinDLL("user32", use_last_error=True)


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.4)
        return np.array(g.latest(), copy=True)


def menu_ratio(before: np.ndarray, after: np.ndarray, fx: int, fy: int) -> float:
    """点击点右下方的"变化像素占比"。菜单会铺满那里，所以真弹出时占比很高。"""
    x0, y0 = max(0, fx + 4), max(0, fy + 4)
    x1, y1 = min(after.shape[1], fx + 220), min(after.shape[0], fy + 180)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    d = np.abs(after[y0:y1, x0:x1].astype(np.int16)
               - before[y0:y1, x0:x1].astype(np.int16)).max(axis=2)
    return float((d > 25).mean())


def save(img: np.ndarray, name: str, scale: int = 2) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", cv2.resize(
        img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST))
    if ok:
        buf.tofile(str(path))
    return path


def send(hwnd, lp, *, d1: float, d2: float, d3: float, ctx: bool, select_first: bool):
    if select_first:
        post_mouse(hwnd, WM_MOUSEMOVE, 0, lp)
        post_mouse(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp)
        time.sleep(0.06)
        post_mouse(hwnd, WM_LBUTTONUP, 0, lp)
        time.sleep(0.35)
    post_mouse(hwnd, WM_MOUSEMOVE, 0, lp)
    time.sleep(d1)
    post_mouse(hwnd, WM_RBUTTONDOWN, MK_RBUTTON, lp)
    time.sleep(d2)
    post_mouse(hwnd, WM_RBUTTONUP, 0, lp)
    if ctx:
        time.sleep(d3)
        post_mouse(hwnd, WM_CONTEXTMENU, hwnd, lp)


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了")
        return 1

    hwnd = client.hwnd   # post_mouse 接受 int，别包成 wintypes.HWND
    finder = WindowFinder.load(PROFILE_DIR)
    base = grab(client)
    win = finder.find_best(base, "scanner")
    rows = find_scan_rows(base, win)
    target = rows[len(rows) // 2]
    fx, fy = target.center
    cx, cy = client_point(client.hwnd, *client.to_screen(fx, fy))
    lp = pack_lparam(cx, cy)
    print(f"扫描器窗口 ({win.x},{win.y})   共 {len(rows)} 行")
    print(f"目标：第 {target.index} 行 画面({fx},{fy}) -> 客户区({cx},{cy}) "
          f"lParam=0x{lp:08X}")

    cases = [
        ("C_原版 0.08-0.12-0.08", dict(d1=0.08, d2=0.12, d3=0.08, ctx=True, select_first=False)),
        ("D_当前 0.04-0.09-0.04", dict(d1=0.04, d2=0.09, d3=0.04, ctx=True, select_first=False)),
        ("E_不带CONTEXTMENU",     dict(d1=0.08, d2=0.12, d3=0.08, ctx=False, select_first=False)),
        ("F_先左键选中再右键",     dict(d1=0.08, d2=0.12, d3=0.08, ctx=True, select_first=True)),
        ("G_长间隔 0.15-0.25-0.15", dict(d1=0.15, d2=0.25, d3=0.15, ctx=True, select_first=False)),
    ]

    print()
    print("=" * 82)
    print("跑两轮 —— 用来区分「这种送法真有效」和「只是排在最后所以成功」")
    print("=" * 82)
    for round_no in (1, 2):
        # 第二轮倒序：如果两轮里成功的都是"当时最后一个"，那就是顺序效应
        order = cases if round_no == 1 else list(reversed(cases))
        print(f"\n第 {round_no} 轮（{'正序' if round_no == 1 else '倒序'}）")
        for name, kw in order:
            close_menu(hwnd)          # 试验**前**也关一次，保证干净起点
            before = grab(client)
            send(hwnd, lp, **kw)
            time.sleep(0.4)
            after = grab(client)
            r = menu_ratio(before, after, fx, fy)
            print(f"  {name:<24} {r * 100:5.1f}%  "
                  f"{'✅ 弹出' if r > 0.25 else '❌ 无'}")
            if r > 0.25:
                x0, x1 = max(0, fx - 30), min(after.shape[1], fx + 360)
                y0, y1 = max(0, fy - 30), min(after.shape[0], fy + 280)
                print(f"      截图 {save(after[y0:y1, x0:x1], f'timing_r{round_no}_{name[:1]}.png')}")
            close_menu(hwnd)

    print()
    print("=" * 82)
    print("结论")
    print("=" * 82)
    print("  两轮里都成功 = 这种送法**真的有效**")
    print("  只有排在最后的那次成功 = 是**顺序效应**（前几次把游戏热身了）")

    print()
    print("=" * 82)
    print("结论")
    print("=" * 82)
    ok = [n for n, r in results if r > 0.25]
    if ok:
        print(f"  能弹出菜单的送法: {ok}")
        print("  -> 用能弹出来的那一种，其余不要用了")
    else:
        print("  没有一种能弹出 —— 不是时序问题，得另找原因")
    return 0


if __name__ == "__main__":
    sys.exit(main())
