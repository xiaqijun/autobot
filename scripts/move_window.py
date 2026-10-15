"""把游戏内窗口拖到指定位置（闭环）。

为什么不能一次拖到位
--------------------
设备的相对移动会被 Windows 指针加速**非线性放大**，且放大倍数随单次位移变化
（实测 1px 被吃掉、7~8px 恰好 1:1、127px 时约 2.5 倍）。
所以"想拖 240px 就发 240"必然过冲 —— 第一次试的时候窗口一次冲到了 (589,293)，
而目标是 (254+240, 31+190) = (494, 221)。

做法：拖一小段 → 重新识别窗口位置 → 算残差 → 再拖。
识别是准的（0 像素误差），所以闭环几轮就能收敛。

用法::

    uv run python scripts/move_window.py scanner 254,31      # 复位
    uv run python scripts/move_window.py scanner --show       # 只看现在在哪
"""

from __future__ import annotations

import argparse
import sys
import time

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import FrameView  # noqa: E402
from autobot.window import EveClient, find_eve_clients  # noqa: E402

PROFILE_DIR = "ui_profiles"

# 每次只走残差的一部分。指针加速会把相对位移放大，走满必然过冲。
STEP_RATIO = 0.45
MAX_STEP = 160      # 单次拖动的最大像素，太大就被加速放大得厉害
TOLERANCE = 8       # 收敛判据（像素）


def grab(client: EveClient) -> FrameView:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.35)
        return FrameView(g.latest())


def relative_drag(km: JDKeyDevice, dx: int, dy: int, *, steps: int = 14) -> None:
    """按住左键做一段相对移动。

    用**相对移动**而不是 ``move_to``：后者每步都要读光标位置再决定下一步，
    中间有停顿，整体是"一顿一顿"的；拖拽需要连续移动才稳
    （实测用 move_to 拖，窗口一动不动）。
    """
    if dx == 0 and dy == 0:
        return
    sx, sy = dx // steps, dy // steps
    for _ in range(steps):
        km.move(sx, sy)
        time.sleep(0.02)
    km.move(dx - sx * steps, dy - sy * steps)


def drag_window_to(
    client: EveClient,
    km: JDKeyDevice,
    finder: WindowFinder,
    name: str,
    target: tuple[int, int],
    *,
    max_iter: int = 8,
    verbose: bool = True,
) -> tuple[int, int] | None:
    """闭环把窗口拖到 ``target``（画面坐标）。返回最终位置。"""
    for i in range(1, max_iter + 1):
        win = finder.find_best(grab(client), name)
        if win is None:
            if verbose:
                print(f"  第 {i} 轮：找不到窗口了")
            return None
        dx, dy = target[0] - win.x, target[1] - win.y
        if verbose:
            print(f"  第 {i} 轮：窗口 ({win.x},{win.y})  残差 ({dx:+d},{dy:+d})")
        if abs(dx) <= TOLERANCE and abs(dy) <= TOLERANCE:
            if verbose:
                print(f"  已收敛（容差 {TOLERANCE}px）")
            return win.x, win.y

        step_x = max(-MAX_STEP, min(MAX_STEP, int(dx * STEP_RATIO)))
        step_y = max(-MAX_STEP, min(MAX_STEP, int(dy * STEP_RATIO)))
        # 抓标题栏空白处：标题文字右侧、按钮左侧
        gx = win.x + 140
        gy = win.y + 16
        sx, sy = client.to_screen(gx, gy)
        km.move_to(sx, sy)
        time.sleep(0.15)
        km.button_down()
        try:
            time.sleep(0.25)
            relative_drag(km, step_x, step_y)
            time.sleep(0.25)
        finally:
            km.button_up()
        time.sleep(0.5)

    win = finder.find_best(grab(client), name)
    if win is not None and verbose:
        print(f"  达到最大轮数，停在 ({win.x},{win.y})")
    return (win.x, win.y) if win else None


def main() -> int:
    ap = argparse.ArgumentParser(description="把游戏内窗口拖到指定位置（闭环）")
    ap.add_argument("name", help="档案名，例如 scanner")
    ap.add_argument("target", nargs="?", default=None, help="目标位置 x,y（画面坐标）")
    ap.add_argument("--profiles", default=PROFILE_DIR)
    ap.add_argument("--show", action="store_true", help="只显示当前位置，不移动")
    args = ap.parse_args()

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端窗口是最小化状态，先还原")
        return 1

    finder = WindowFinder.load(args.profiles)
    win = finder.find_best(grab(client), args.name)
    if win is None:
        print(f"没找到 {args.name}（窗口关掉了？）")
        return 1
    print(f"{args.name} 当前位置 ({win.x},{win.y}) {win.w}x{win.h}  分数 {win.score:.3f}")

    if args.show or args.target is None:
        return 0

    tx, ty = (int(v) for v in args.target.split(","))
    print(f"目标位置 ({tx},{ty})\n")
    km = JDKeyDevice()
    got = drag_window_to(client, km, finder, args.name, (tx, ty))
    if got is None:
        print("❌ 拖拽失败")
        return 1
    print(f"\n结果 ({got[0]},{got[1]})  与目标差 ({got[0] - tx:+d},{got[1] - ty:+d})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
