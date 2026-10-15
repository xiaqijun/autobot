"""量一下：PostMessage 右键的**可靠性**到底是多少。

之前的观察是矛盾的：有时弹出菜单（有截图为证），有时连续十几次都弹不出。
"有时行"比"稳定不行"更麻烦 —— 因为**它会在真机上表现为随机失效**。

所以这里不猜机制，只统计命中率：同一种送法重复 N 次，数几次弹出了菜单。
同时跑一组 PostMessage 左键选中，作为对照（左键是之前验证过可用的）。

每次试验**前后都发 Escape 关菜单**，避免互相污染 —— 这是之前踩过的坑：
一个菜单没关掉，后面十几个实验全部"失败"，一度误判成"消息送法不对"。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.softinput import close_menu, client_point, post_click  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"
ROUNDS = 8


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.4)
        return np.array(g.latest(), copy=True)


def region_change(a: np.ndarray, b: np.ndarray, cx: int, cy: int,
                  dx: int = 240, dy: int = 200) -> float:
    """点击点右下方一块里"变化像素"的占比。菜单会整片盖住那里。"""
    x0, y0 = max(0, cx + 4), max(0, cy + 4)
    x1, y1 = min(a.shape[1], cx + dx), min(a.shape[0], cy + dy)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    d = np.abs(b[y0:y1, x0:x1].astype(np.int16) - a[y0:y1, x0:x1].astype(np.int16)).max(axis=2)
    return float((d > 25).mean())


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    base = grab(client)
    win = finder.find_best(base, "scanner")
    rows = find_scan_rows(base, win)
    target = rows[len(rows) // 2]
    fx, fy = target.center
    cx, cy = client_point(client.hwnd, *client.to_screen(fx, fy))
    print(f"扫描器窗口 ({win.x},{win.y})  共 {len(rows)} 行")
    print(f"目标 第 {target.index} 行  画面({fx},{fy}) -> 客户区({cx},{cy})")
    print(f"每种送法重复 {ROUNDS} 次\n")

    # 先在**行区域**上定义"选中态"，用左侧一段的亮度
    def row_bright(img: np.ndarray) -> float:
        x1, x2 = win.x + 6, win.x + 56
        y1, y2 = target.top + 2, target.bottom - 2
        return float(img[y1:y2, x1:x2].mean())

    results: dict[str, int] = {}

    # ---- 右键：弹菜单 ----
    for label, kw in [
        ("右键 长间隔", dict(button="right", hold=0.25, warmup=True)),
        ("右键 短间隔", dict(button="right", hold=0.09, warmup=True)),
    ]:
        hit = 0
        for i in range(ROUNDS):
            close_menu(client.hwnd)
            before = grab(client)
            post_click(client.hwnd, cx, cy, **kw)
            time.sleep(0.5)
            after = grab(client)
            r = region_change(before, after, fx, fy)
            ok = r > 0.25
            hit += ok
            print(f"  {label} #{i + 1}: {r * 100:5.1f}%  {'✅' if ok else '·'}")
            close_menu(client.hwnd)
        results[label] = hit

    # ---- 左键：选中行 ----
    hit = 0
    for i in range(ROUNDS):
        close_menu(client.hwnd)
        before = grab(client)
        post_click(client.hwnd, cx, cy, button="left")
        time.sleep(0.5)
        after = grab(client)
        # 选中态：行左侧背景变亮
        delta = row_bright(after) - row_bright(before)
        ok = delta > 6
        hit += ok
        print(f"  左键选中 #{i + 1}: 行亮度变化 {delta:+6.1f}  {'✅' if ok else '·'}")
        close_menu(client.hwnd)
    results["左键 选中行"] = hit

    print()
    print("=" * 74)
    print(f"命中率（各 {ROUNDS} 次）")
    print("=" * 74)
    for label, h in results.items():
        bar = "█" * h + "·" * (ROUNDS - h)
        print(f"  {label:<14} {h}/{ROUNDS}  {bar}")
    print()
    print("  左键高、右键低 => 右键这条路不可靠，弹菜单该换硬件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
