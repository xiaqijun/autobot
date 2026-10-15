"""用硬件鼠标量出：右键菜单相对点击点的偏移，以及「跃迁至 0 m 内」的位置。

按决定，全程走硬件（JDKEY），不用 PostMessage。

菜单是游戏自己画的（不是 Win32 菜单），位置和菜单项高度都只能实测。
做法：置顶 → 硬件右键某一行 → 抓帧 → 存点击点附近的放大图，供读数。

顺带诊断"扫描器窗口找不到"的情况 —— 上一轮就遇上了，得知道是什么原因。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice, MouseButton  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder, find_window_buttons  # noqa: E402
from autobot.window import (  # noqa: E402
    drop_topmost,
    find_eve_clients,
    is_minimized,
    list_windows,
    raise_window,
)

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
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", cv2.resize(
        img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST))
    if ok:
        buf.tofile(str(path))
    return path


def diagnose(client) -> None:
    print("  诊断：")
    print(f"    最小化={is_minimized(client.hwnd)}  可见={client.visible}")
    print(f"    窗口几何 {client.geometry.rect}")
    clusters = find_window_buttons(grab(client))
    print(f"    按按钮组自动检测：找到 {len(clusters)} 组")
    for c in clusters:
        print(f"      {c}")
    occ = []
    for w in list_windows(visible_only=True):
        if w["hwnd"] != client.hwnd and w["geometry"].overlaps(client.geometry):
            occ.append(f"{w['class'][:22]}{w['title'][:14]!r}")
    print(f"    与游戏重叠的可见窗口 {len(occ)} 个: {occ[:6]}")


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

    # **先置顶再定位。** 实测：EVE 只在**活动窗口**上显示标题栏按钮组
    # （⋮ ▢ — ✕），而锚点就是那组按钮。游戏不是前台时，按钮不显示，
    # 锚点检测直接返回 0 组 —— 表现为"突然找不到窗口了"。
    # 反正动作本来就要先置顶（硬件输入的前提），所以顺序上是顺的。
    import ctypes

    u = ctypes.WinDLL("user32")
    prev_fg = int(u.GetForegroundWindow())
    print("先置顶游戏窗口（硬件输入的前提，也让标题栏按钮显示出来）…")
    raise_window(client.hwnd)
    time.sleep(1.0)

    frame = grab(client)
    win = finder.find_best(frame, "scanner")
    if win is None:
        print("❌ 置顶后仍然找不到扫描器窗口 —— 它可能被关掉了")
        diagnose(client)
        drop_topmost(client.hwnd)
        return 1

    rows = find_scan_rows(frame, win)
    if not rows:
        print(f"❌ 找到窗口 ({win.x},{win.y}) 但切不出行")
        diagnose(client)
        drop_topmost(client.hwnd)
        return 1
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   共 {len(rows)} 行")

    target = rows[len(rows) // 2]
    fx, fy = target.center
    sx, sy = client.to_screen(fx, fy)
    print(f"\n目标：第 {target.index} 行  画面({fx},{fy}) -> 屏幕({sx},{sy})")

    km = JDKeyDevice()

    before = grab(client)
    km.move_to(sx, sy)
    time.sleep(0.3)
    km.click(MouseButton.RIGHT)
    time.sleep(1.2)
    after = grab(client)

    # 菜单是一整块深色矩形 —— 找"相对点击点"哪里变化最集中
    d = np.abs(after.astype(np.int16) - before.astype(np.int16)).max(axis=2)
    x0, x1 = max(0, fx - 200), min(after.shape[1], fx + 420)
    y0, y1 = max(0, fy - 220), min(after.shape[0], fy + 300)
    sub = d[y0:y1, x0:x1]
    changed = (sub > 25)
    ys, xs = np.where(changed)
    if len(xs) == 0:
        print("\n❌ 右键后点击点附近没有任何变化 —— 菜单没弹出来")
        save(after[y0:y1, x0:x1], "hw_menu_fail.png", 2)
        return 1

    # 用分位数定边界，避开零星噪声
    bx0, bx1 = int(np.percentile(xs, 2)) + x0, int(np.percentile(xs, 98)) + x0
    by0, by1 = int(np.percentile(ys, 2)) + y0, int(np.percentile(ys, 98)) + y0
    print(f"\n✅ 变化区域（就是菜单）画面 x {bx0}~{bx1}, y {by0}~{by1}  "
          f"= {bx1 - bx0 + 1}x{by1 - by0 + 1}")
    print(f"  相对点击点 ({fx},{fy}):")
    print(f"    左上 ({bx0 - fx:+d}, {by0 - fy:+d})   右下 ({bx1 - fx:+d}, {by1 - fy:+d})")
    print(f"    行高估算 {(by1 - by0 + 1) / 6:.1f}px（菜单里 6 项）")

    p = save(after[by0 - 16:by1 + 16, bx0 - 16:bx1 + 16], "hw_menu.png", 3)
    print(f"\n菜单放大图  {p}")

    # 关掉菜单：硬件按 Escape 需要窗口有焦点，先点一下远处再按
    km.move_to(*client.to_screen(max(6, win.x - 60), min(1030, win.bottom + 40)))
    time.sleep(0.2)
    km.click()
    time.sleep(0.4)
    print("已点远处关闭菜单")

    drop_topmost(client.hwnd)
    time.sleep(0.4)
    if prev_fg and prev_fg != client.hwnd:
        raise_window(prev_fg)
    print("已撤销置顶")
    return 0


if __name__ == "__main__":
    sys.exit(main())
