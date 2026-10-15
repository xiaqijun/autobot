"""决定性对比：把它置顶之后，硬件点击和 PostMessage 点击**交替**跑。

背景
----
我先前得出过"PostMessage 可用"的结论（有截图为证：真的弹出了跃迁菜单）。
但现在同一套代码 0/8 全部失效 —— 连左键也是。所以那个结论**不可靠**，
必须查清"什么时候行、什么时候不行"，否则会给出会随机失效的方案。

这个测试把变量压到最少：**窗口置顶**（排除 z 序和前台因素），
然后硬件点击和 PostMessage 点击交替执行，看各自能否选中列表行。

判据：被点的那一行背景会变亮（选中态）。逐行量亮度，变化最大的是被选中的。
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

import numpy as np

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.softinput import close_menu, post_click  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import drop_topmost, find_eve_clients, raise_window  # noqa: E402

PROFILE_DIR = "ui_profiles"
user32 = ctypes.WinDLL("user32")


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.4)
        return np.array(g.latest(), copy=True)


def row_brightness(img: np.ndarray, win, rows) -> np.ndarray:
    """逐行量"行左侧背景"的亮度 —— 选中的那行会变亮。"""
    x1, x2 = win.x + 6, win.x + 52
    return np.array([
        float(img[r.top + 3:r.bottom - 3, x1:x2].mean()) for r in rows
    ])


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
    print(f"扫描器窗口 ({win.x},{win.y})  共 {len(rows)} 行")
    print(f"前台窗口 0x{int(user32.GetForegroundWindow()):08X}  游戏 0x{client.hwnd:08X}")

    km = JDKeyDevice()
    prev_fg = int(user32.GetForegroundWindow())

    print("\n把游戏置顶…")
    raise_window(client.hwnd)
    time.sleep(0.9)
    print(f"  置顶后前台 0x{int(user32.GetForegroundWindow()):08X}")

    checks: list[tuple[str, bool]] = []
    try:
        for i, row_idx in enumerate([7, 10, 3, 12]):
            target = rows[row_idx]
            fx, fy = target.center
            sx, sy = client.to_screen(fx, fy)
            use_hw = i % 2 == 0          # 交替：硬件 / PostMessage

            before = grab(client)
            if use_hw:
                km.move_to(sx, sy)
                time.sleep(0.25)
                km.click()
            else:
                post_click(client.hwnd, *__import__(
                    "autobot.softinput", fromlist=["client_point"]
                ).client_point(client.hwnd, sx, sy), button="left")
            time.sleep(0.7)
            after = grab(client)

            d = row_brightness(after, win, rows) - row_brightness(before, win, rows)
            hit = int(np.argmax(d))
            ok = hit == row_idx and d[hit] > 5
            checks.append((("硬件" if use_hw else "PostMessage"), ok))
            print(f"  {'硬件' if use_hw else 'PostMsg':<10} 点第 {row_idx:>2} 行 -> "
                  f"选中第 {hit:>2} 行（亮度 {d[hit]:+5.1f}）{'✅' if ok else '❌'}")
            close_menu(client.hwnd)
    finally:
        drop_topmost(client.hwnd)
        time.sleep(0.4)
        if prev_fg and prev_fg != client.hwnd:
            raise_window(prev_fg)
            time.sleep(0.4)
        print("\n已撤销置顶并恢复前台")

    print()
    print("=" * 72)
    print("结果")
    print("=" * 72)
    for kind in ("硬件", "PostMessage"):
        got = [ok for k, ok in checks if k == kind]
        print(f"  {kind:<12} {sum(got)}/{len(got)} 次成功")
    print()
    hw = [ok for k, ok in checks if k == "硬件"]
    pm = [ok for k, ok in checks if k == "PostMessage"]
    if all(hw) and not any(pm):
        print("  ➡️ 置顶状态下硬件有效、PostMessage 无效")
        print("     -> 结论：PostMessage 这条路不可靠，动作一律走硬件")
    elif all(hw) and any(pm):
        print("  ➡️ 两者都能工作（PostMessage 时好时坏）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
