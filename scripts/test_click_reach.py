"""诊断：我们发出的鼠标事件，游戏到底收不收得到？

方法：点一下探针扫描器列表里的一行，看那行有没有变成"选中"高亮。
用**同一块区域的像素变化**当判据，并且拿画面另一处当对照组
（太空背景在动，对照组用来扣掉"本来就在变"的噪声）。
"""

from __future__ import annotations

import sys
import time

import numpy as np

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import FrameView  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

PROFILE_DIR = "ui_profiles"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.4)
        return np.array(g.latest(), copy=True)


def region_delta(a: np.ndarray, b: np.ndarray,
                 region: tuple[int, int, int, int]) -> float:
    x1, y1, x2, y2 = region
    ra = a[y1:y2, x1:x2].astype(np.int16)
    rb = b[y1:y2, x1:x2].astype(np.int16)
    return float(np.abs(ra - rb).mean())


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    km = JDKeyDevice()
    finder = WindowFinder.load(PROFILE_DIR)

    frame = grab(client)
    win = finder.find_best(FrameView(frame), "scanner")
    if win is None:
        print("没找到扫描器窗口")
        return 1
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")

    # 列表行区域：标题栏 + 标签行 + 列头之后
    row_top = win.y + 120
    row_h = 22
    row_region = (win.x + 60, row_top, win.right - 40, row_top + row_h)
    # 对照组：窗口右下角的空白
    ctrl_region = (win.x + 60, win.bottom - 90, win.right - 40, win.bottom - 60)
    print(f"  行区域   {row_region}")
    print(f"  对照组   {ctrl_region}")

    target_fx = win.x + 200
    target_fy = row_top + row_h // 2
    sx, sy = client.to_screen(target_fx, target_fy)
    print(f"\n要点：画面 ({target_fx},{target_fy}) -> 屏幕 ({sx},{sy})")

    before = grab(client)
    km.move_to(sx, sy)
    time.sleep(0.3)
    km.click()
    time.sleep(0.8)
    after = grab(client)

    d_row = region_delta(before, after, row_region)
    d_ctrl = region_delta(before, after, ctrl_region)
    print()
    print(f"  点击后 行区域变化 {d_row:6.2f}")
    print(f"        对照组变化 {d_ctrl:6.2f}   （基线噪声）")
    print()
    if d_row > d_ctrl * 2.5 and d_row > 4:
        print("  ✅ 行区域明显变了 —— 鼠标事件**能**送进游戏")
    elif d_row <= d_ctrl * 1.5:
        print("  ❌ 行区域几乎没变 —— 鼠标事件**没有**送进游戏")
        print("     （或者这一行本来就已经是选中的，换个位置再试）")
    else:
        print("  ⚠️ 变化不明显，判不准")

    # 再点另一行做第二次确认
    target_fy2 = row_top + row_h * 3 + row_h // 2
    sx2, sy2 = client.to_screen(target_fx, target_fy2)
    before2 = after
    km.move_to(sx2, sy2)
    time.sleep(0.3)
    km.click()
    time.sleep(0.8)
    after2 = grab(client)
    d2 = region_delta(before2, after2, row_region)
    print(f"\n  再点下一行：行区域变化 {d2:6.2f}（对照组 {region_delta(before2, after2, ctrl_region):6.2f}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
