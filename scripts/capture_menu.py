"""抓一次右键菜单，量出它相对点击点的偏移和菜单项的位置。

为什么要量而不是猜
------------------
右键菜单是游戏自己画的（不是 Win32 菜单），位置和大小都由游戏决定。
菜单项的坐标只能实测：先右键一次，抓图，找出相对点击点的偏移。

做法：右键前后各抓一帧，**变化的像素**就是菜单所在的范围。
比肉眼找快也准。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.scanner import annotate_rows, find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.softinput import post_click  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def save(img: np.ndarray, name: str, scale: int = 2) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = img if scale == 1 else cv2.resize(
        img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise ValueError("编码失败")
    buf.tofile(str(path))
    return path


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
    before = grab(client)
    win = finder.find_best(before, "scanner")
    if win is None:
        print("没找到扫描器窗口")
        return 1
    rows = find_scan_rows(before, win)
    if not rows:
        print("没切出任何行")
        return 1
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   共 {len(rows)} 行")

    # 挑中间一行，避免贴边时菜单翻到另一边
    target = rows[len(rows) // 2]
    fx, fy = target.center
    print(f"\n右键第 {target.index} 行，中心 画面({fx},{fy})")

    post_click(client.hwnd, *client_to_client(client, fx, fy), button="right")
    time.sleep(1.1)
    after = grab(client)

    # 找变化区域 = 菜单的范围
    diff = np.abs(after.astype(np.int16) - before.astype(np.int16)).max(axis=2)
    changed = diff > 20
    ys, xs = np.where(changed)
    if len(xs) == 0:
        print("右键后画面没有变化 —— 菜单没弹出来")
        return 1

    # 背景（太空）一直在动，全屏 diff 没有意义 —— 直接存点击点附近的区域。
    # 上下文菜单按约定出现在点击点的右下方（贴边时会翻到左上）。
    px0, px1 = max(0, fx - 340), min(after.shape[1], fx + 340)
    py0, py1 = max(0, fy - 120), min(after.shape[0], fy + 420)
    p1 = save(after[py0:py1, px0:px1], "menu_zoom.png", 2)
    print(f"\n点击点附近 画面 x {px0}~{px1}, y {py0}~{py1}")
    print(f"菜单放大图  {p1}")
    p2 = save(after[win.y:win.bottom, win.x:win.right], "menu_window.png", 2)
    print(f"整窗图      {p2}")
    p3 = save(before[win.y:win.bottom, win.x:win.right], "menu_before.png", 2)
    print(f"右键前      {p3}")

    # 关掉菜单：PostMessage 点窗口外的空白
    post_click(client.hwnd, *client_to_client(client, max(4, win.x - 80), win.bottom + 30))
    time.sleep(0.5)
    print("\n已关闭菜单")

    print()
    print("=" * 78)
    print("下一步")
    print("=" * 78)
    print(f"  看 menu_zoom.png，量出「跃迁至 0 m 内」那一项的矩形")
    print(f"  菜单左上角相对点击点约 ({x0 - fx:+d}, {y0 - fy:+d})")
    return 0


def client_to_client(client, fx: int, fy: int) -> tuple[int, int]:
    """画面坐标 -> 客户区坐标（post_click 要的）。"""
    from autobot.softinput import client_point

    return client_point(client.hwnd, *client.to_screen(fx, fy))


if __name__ == "__main__":
    sys.exit(main())
