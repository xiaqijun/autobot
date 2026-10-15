"""量右键菜单：它出现在哪、每一项在什么位置。

右键菜单是游戏自己画的（不是 Win32 菜单），位置和项高只能实测。

做法：置顶 -> 硬件右键某一行 -> 抓帧 -> 和右键前对比找出菜单矩形 ->
放大存图，供读出「清除其他结果」那一项的坐标。

顺带验证一件重要的事：**菜单是模态的** —— 它开着的时候后面所有点击都会被它吃掉。
（之前在这个坑上栽过：一个菜单没关掉，之后连续十几个实验全部"失败"，
一度误判成"消息送法不对"。）所以本脚本一定会把菜单关掉再退出。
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
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import drop_topmost, find_eve_clients, raise_window  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def save(img: np.ndarray, name: str, scale: int = 3) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", cv2.resize(
        img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST))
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
    km = JDKeyDevice()

    raise_window(client.hwnd)
    time.sleep(1.0)
    try:
        frame = grab(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(frame, win)
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   共 {len(rows)} 行")

        # 挑中间一行，避免贴边时菜单翻到另一边
        target = rows[len(rows) // 2]
        fx, fy = target.center
        sx, sy = client.to_screen(fx, fy)
        print(f"右键第 {target.index} 行  画面({fx},{fy}) -> 屏幕({sx},{sy})")

        before = grab(client)
        km.move_to(sx, sy)
        time.sleep(0.25)
        km.click(MouseButton.RIGHT)
        time.sleep(1.1)
        after = grab(client)

        # 菜单是一大片新出现的深色矩形。用"变化像素"找它的范围。
        d = np.abs(after.astype(np.int16) - before.astype(np.int16)).max(axis=2)
        x0, x1 = max(0, fx - 260), min(after.shape[1], fx + 460)
        y0, y1 = max(0, fy - 200), min(after.shape[0], fy + 340)
        sub = d[y0:y1, x0:x1] > 25
        ys, xs = np.where(sub)
        if len(xs) == 0:
            print("❌ 右键后附近没有变化 —— 菜单没弹出来")
            save(after[y0:y1, x0:x1], "menu_fail.png")
            return 1

        bx0 = int(np.percentile(xs, 1)) + x0
        bx1 = int(np.percentile(xs, 99)) + x0
        by0 = int(np.percentile(ys, 1)) + y0
        by1 = int(np.percentile(ys, 99)) + y0
        w = bx1 - bx0 + 1
        h = by1 - by0 + 1
        print()
        print("=" * 78)
        print("菜单范围")
        print("=" * 78)
        print(f"  画面 x {bx0}~{bx1}   y {by0}~{by1}   尺寸 {w}x{h}")
        print(f"  相对点击点 ({fx},{fy}) 的偏移:")
        print(f"    左上 ({bx0 - fx:+d}, {by0 - fy:+d})   右下 ({bx1 - fx:+d}, {by1 - fy:+d})")
        print(f"  按 6 项估：每项高 {h / 6:.1f}px")

        p = save(after[by0 - 10:by1 + 10, bx0 - 10:bx1 + 10], "menu_zoom.png", 3)
        print(f"\n  菜单放大图  {p}")
        print(f"  （从图上读「清除其他结果」那一项的 y，就能算出相对偏移）")

        # 一定要关掉菜单 —— 它开着时后面所有点击都会被吃掉，而且不报错
        km.hotkey("esc", mode=3)      # Mode.MANUAL=3 -> 用 esc 关
        time.sleep(0.15)
        km.keyboard(3, 0, [])
        time.sleep(0.6)
        after2 = grab(client)
        still = float(np.abs(
            after[by0:by1, bx0:bx1].astype(np.int16)
            - after2[by0:by1, bx0:bx1].astype(np.int16)).mean())
        print(f"\n  发 Esc 之后菜单区变化 {still:.1f} "
              f"{'✅ 已关掉' if still > 5 else '⚠️ 可能还开着'}")
        return 0
    finally:
        drop_topmost(client.hwnd)
        print("已撤销置顶")


if __name__ == "__main__":
    sys.exit(main())
