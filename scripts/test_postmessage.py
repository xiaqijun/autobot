"""实验：能不能**不置顶**就把鼠标输入送进游戏窗口？

为什么需要这个实验
------------------
Windows 的鼠标输入是按 **z 序 + 前台状态**投递的：
硬件鼠标的报文由系统解析后，送给**光标下最顶层的窗口**。
所以硬件方案（我们用的 JDKEY）绕不开"必须先置顶"。

唯一的绕路是 ``PostMessage``：把 ``WM_LBUTTONDOWN/UP`` 直接塞进目标窗口的
**消息队列**，完全绕开 z 序。问题是**游戏认不认** ——
现代 DirectX 游戏多半读的是 Raw Input（``WM_INPUT``），根本不理 ``WM_`` 鼠标消息。

本实验就是来判这一条的。带对照组，结论才可信：

  ① 基线：盖住游戏，抓一帧
  ② **对照组**：用硬件鼠标点同一行 —— 预期**无变化**（证明确实被盖住了）
  ③ **被测**：用 PostMessage 点同一行 —— 看有没有变化

②没变化、③有变化，才说明 PostMessage 真的有效。
"""

from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk
from ctypes import wintypes

import numpy as np

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import FrameView  # noqa: E402
from autobot.window import find_eve_clients, is_clickable  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002

user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ScreenToClient.restype = wintypes.BOOL

PROFILE_DIR = "ui_profiles"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.4)
        return np.array(g.latest(), copy=True)


def delta(a: np.ndarray, b: np.ndarray, region: tuple[int, int, int, int]) -> float:
    x1, y1, x2, y2 = region
    return float(np.abs(
        a[y1:y2, x1:x2].astype(np.int16) - b[y1:y2, x1:x2].astype(np.int16)
    ).mean())


def post_click(hwnd: int, frame_x: int, frame_y: int, client, *, right: bool = False) -> None:
    """用 PostMessage 往窗口消息队列里塞一次点击。

    注意 ``lParam`` 要的是**客户区坐标**，不是屏幕坐标也不是画面坐标。
    """
    sx, sy = client.to_screen(frame_x, frame_y)
    pt = wintypes.POINT(sx, sy)
    user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(pt))
    lp = (pt.y << 16) | (pt.x & 0xFFFF)

    down = WM_RBUTTONDOWN if right else WM_LBUTTONDOWN
    up = WM_RBUTTONUP if right else WM_LBUTTONUP
    flag = MK_RBUTTON if right else MK_LBUTTON

    user32.PostMessageW(wintypes.HWND(hwnd), WM_MOUSEMOVE, 0, lp)
    time.sleep(0.03)
    user32.PostMessageW(wintypes.HWND(hwnd), down, flag, lp)
    time.sleep(0.08)
    user32.PostMessageW(wintypes.HWND(hwnd), up, 0, lp)
    return pt.x, pt.y


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端是最小化状态，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    win = finder.find_best(grab(client), "scanner")
    if win is None:
        print("没找到扫描器窗口 —— 先在游戏里打开它")
        return 1
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")

    # 目标行：列表里的第 5 行左右
    row_top = win.y + 120
    row_region = (win.x + 60, row_top, win.right - 40, row_top + 22)
    target_fx, target_fy = win.x + 200, row_top + 11
    print(f"目标点 画面({target_fx},{target_fy})   监测区 {row_region}")

    software = WinScreen_cover = tk.Tk()
    software.overrideredirect(True)
    sw, sh = software.winfo_screenwidth(), software.winfo_screenheight()
    software.geometry(f"{sw}x{sh}+0+0")
    software.configure(bg="#101010")
    software.attributes("-topmost", True)
    software.update()

    try:
        time.sleep(1.0)
        print()
        print("已铺上全屏盖板（置顶），现在游戏被完全盖住")
        clickable = is_clickable(client, target_fx, target_fy)
        print(f"  该点能否点到游戏（WindowFromPoint）= {clickable}")

        base = grab(client)
        print(f"  抓屏仍然拿得到画面（WGC 穿透遮挡）: shape={base.shape}")

        # ---- 对照组：硬件鼠标点 ----
        km = JDKeyDevice()
        sx, sy = client.to_screen(target_fx, target_fy)
        km.move_to(sx, sy)
        time.sleep(0.2)
        km.click()
        time.sleep(0.8)
        after_hw = grab(client)
        d_hw = delta(base, after_hw, row_region)
        print()
        print("=" * 84)
        print("② 对照组：硬件鼠标点击（预期无效 —— 被盖住了）")
        print("=" * 84)
        print(f"  行区域变化 = {d_hw:.2f}")

        # ---- 被测：PostMessage ----
        before_pm = after_hw
        cx, cy = post_click(client.hwnd, target_fx, target_fy, client)
        time.sleep(0.9)
        after_pm = grab(client)
        d_pm = delta(before_pm, after_pm, row_region)
        print()
        print("=" * 84)
        print("③ 被测：PostMessage 送 WM_LBUTTONDOWN/UP（绕开 z 序）")
        print("=" * 84)
        print(f"  客户区坐标 ({cx},{cy})")
        print(f"  行区域变化 = {d_pm:.2f}")

        print()
        print("=" * 84)
        print("结论")
        print("=" * 84)
        if d_hw < 2 and d_pm > 4:
            print("  ✅ PostMessage **有效** —— 不用置顶也能点")
        elif d_pm <= 2:
            print("  ❌ PostMessage **无效** —— 游戏不理会 WM_ 鼠标消息")
            print("     （现代 DirectX 游戏多半读 Raw Input，只认系统投递的硬件输入）")
        else:
            print(f"  ⚠️ 有变化但说不清（对照 {d_hw:.2f} vs 被测 {d_pm:.2f}），需要复查")
    finally:
        try:
            software.destroy()
        except tk.TclError:
            pass
        time.sleep(0.4)
        print("\n盖板已撤除")
    return 0


if __name__ == "__main__":
    sys.exit(main())
