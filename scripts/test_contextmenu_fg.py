"""判断题：EVE 的右键菜单，是不是**只在游戏是前台窗口时**才弹？

线索：`test_rclick.py` 里 PostMessage 送 WM_CONTEXTMENU 成功弹出了菜单；
但之后单独跑（游戏不是前台时）就弹不出来。中间唯一的环境差异就是
**谁在前台**。

如果确实如此，那结论对方案很重要：**左键可以在后台点，右键菜单不行** ——
右键菜单得先把游戏提到前台。

三个实验：
  ① 游戏**不是**前台  + PostMessage 右键   -> 预期弹不出
  ② 游戏**是**前台    + PostMessage 右键   -> 如果弹出，假设成立
  ③ 恢复原前台

每次都把点击点附近存图，肉眼核对。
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
from autobot.softinput import pack_lparam, post_click, client_point  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import (  # noqa: E402
    drop_topmost,
    find_eve_clients,
    raise_window,
)

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"
user32 = ctypes.WinDLL("user32")


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def save(img: np.ndarray, name: str, scale: int = 2) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", out)
    if ok:
        buf.tofile(str(path))
    return path


def menu_score(before: np.ndarray, after: np.ndarray, cx: int, cy: int) -> float:
    """点击点右下方一块区域的平均变化 —— 菜单就在那儿。

    只取这一小块、而且用**中位数**而不是均值，是为了压掉太空背景动画的影响。
    真弹出菜单时这块会整片变暗（菜单底色）。
    """
    x0, y0 = max(0, cx + 2), max(0, cy + 2)
    x1, y1 = min(after.shape[1], cx + 200), min(after.shape[0], cy + 160)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    d = np.abs(after[y0:y1, x0:x1].astype(np.int16)
               - before[y0:y1, x0:x1].astype(np.int16)).mean(axis=2)
    return float((d > 25).mean())   # 变化像素的**占比**，比平均差稳


def trial(client, tag: str, *, raise_first: bool) -> float:
    finder = WindowFinder.load(PROFILE_DIR)
    before = grab(client)
    win = finder.find_best(before, "scanner")
    rows = find_scan_rows(before, win)
    target = rows[len(rows) // 2]
    fx, fy = target.center

    sx, sy = client.to_screen(fx, fy)
    cx, cy = client_point(client.hwnd, sx, sy)
    fg_before = int(user32.GetForegroundWindow())

    if raise_first:
        raise_window(client.hwnd)
        time.sleep(0.8)

    fg = int(user32.GetForegroundWindow())
    print(f"\n  [{tag}] 前台 0x{fg:08X} {'= 游戏' if fg == client.hwnd else '≠ 游戏'}")
    print(f"        右键画面({fx},{fy}) -> 客户区({cx},{cy})  "
          f"lParam=0x{pack_lparam(cx, cy):08X}")

    post_click(client.hwnd, cx, cy, button="right")
    time.sleep(1.0)
    after = grab(client)
    score = menu_score(before, after, fx, fy)
    print(f"        菜单区变化像素占比 {score * 100:5.1f}%  "
          f"{'✅ 弹出菜单' if score > 0.25 else '❌ 没有菜单'}")

    x0, x1 = max(0, fx - 30), min(after.shape[1], fx + 330)
    y0, y1 = max(0, fy - 30), min(after.shape[0], fy + 260)
    save(after[y0:y1, x0:x1], f"fg_{tag}.png", 2)

    # 关菜单
    post_click(client.hwnd, *client_point(client.hwnd, *client.to_screen(
        max(4, win.x - 80), min(1030, win.bottom + 30))))
    time.sleep(0.5)

    if raise_first:
        drop_topmost(client.hwnd)
        time.sleep(0.4)
        if fg_before and fg_before != client.hwnd:
            raise_window(fg_before)
            time.sleep(0.4)
    return score


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了")
        return 1

    print("=" * 78)
    print("EVE 右键菜单是否要求「游戏在前台」？")
    print("=" * 78)

    s1 = trial(client, "1_后台", raise_first=False)
    s2 = trial(client, "2_前台", raise_first=True)

    print()
    print("=" * 78)
    print("结论")
    print("=" * 78)
    print(f"  ① 游戏**不是**前台 + PostMessage 右键 -> 变化 {s1 * 100:5.1f}%")
    print(f"  ② 游戏**是**前台   + PostMessage 右键 -> 变化 {s2 * 100:5.1f}%")
    print()
    if s1 < 0.25 and s2 > 0.25:
        print("  ✅ 假设成立：**右键菜单要求游戏在前台**")
        print("     → 左键可以在后台点（无此限制），但弹右键菜单必须先置顶")
    elif s1 > 0.25 and s2 > 0.25:
        print("  两种都行 —— 前台不是必要条件（那之前失败另有原因）")
    elif s2 < 0.25:
        print("  两种都不行 —— 前台不是原因，得另找")
    return 0


if __name__ == "__main__":
    sys.exit(main())
