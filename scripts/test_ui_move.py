"""端到端验证：把游戏内窗口拖走，看还能不能找到。

这条链路把五层全串起来了：

    jdkey（HID 硬件鼠标）—— 真的按住标题栏拖动
      ↓
    screengrab（WGC）—— 拖动后重新抓帧
      ↓
    window（坐标换算）—— 画面坐标 ↔ 屏幕坐标
      ↓
    vision（模板匹配）—— 找锚点
      ↓
    ui（锚点 → 窗口矩形）—— 还原窗口位置

为什么非要做这个验证
--------------------
单元测试只能证明"锚点在画面里别处也能找到"。真机上还有一个它测不了的因素：
**窗口是半透明的，拖到不同背景上时，标题栏那一条的像素值会变。**
锚点是否还认得出来，只有真拖一次才知道。

安全工作
--------
抓取点选在标题栏的**空白处**（标题文字和按钮之间），点错了也只会点到空白。
按钮在 finally 里无条件松开，中途出错不会留下按住的鼠标。
"""

from __future__ import annotations

import sys
import time

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import FrameView  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

PROFILE_DIR = "ui_profiles"
NAME = "scanner"
DELTA = (240, 190)   # 拖动位移（屏幕像素）


def grab(client) -> FrameView:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.4)
        return FrameView(np.array(g.latest(), copy=True))


def drag(km: JDKeyDevice, start: tuple[int, int], delta: tuple[int, int]) -> None:
    """按住起点拖到位移处。分段移动 —— 一次跳过去 EVE 可能不收。"""
    from autobot import cursor

    sx, sy = start
    print(f"    [诊断] 移动前光标 {cursor.position()}")
    km.move_to(sx, sy)
    time.sleep(0.2)
    print(f"    [诊断] move_to 后光标 {cursor.position()}  目标 ({sx},{sy})")

    # 先点一下让游戏窗口拿到焦点 —— 没焦点的话拖拽可能整个不生效
    km.click()
    time.sleep(0.3)
    print(f"    [诊断] 点击后光标 {cursor.position()}")

    km.move_to(sx, sy)
    time.sleep(0.15)
    km.button_down()
    try:
        time.sleep(0.4)
        # 用**相对移动**而不是 move_to：move_to 每步都要读光标位置再决定下一步，
        # 中间有停顿，整体是"一顿一顿"的。拖拽更像人手那样连续移动才稳。
        steps = 20
        step_x, step_y = delta[0] // steps, delta[1] // steps
        for _ in range(steps):
            km.move(step_x, step_y)
            time.sleep(0.02)
        # 补掉整除的余数
        km.move(delta[0] - step_x * steps, delta[1] - step_y * steps)
        print(f"    [诊断] 拖动中光标 {cursor.position()}")
        time.sleep(0.4)
    finally:
        km.button_up()
    time.sleep(0.8)
    print(f"    [诊断] 松开后光标 {cursor.position()}")


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端窗口是最小化状态，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    km = JDKeyDevice()

    before = finder.find_best(grab(client), NAME)
    if before is None:
        print("拖动前就没找到 —— 先跑 calibrate")
        return 1
    print("=" * 92)
    print("拖动前")
    print("=" * 92)
    print(f"  画面矩形 ({before.x},{before.y}) {before.w}x{before.h}  分数 {before.score:.3f}")
    print(f"  锚点     ({before.anchor_x},{before.anchor_y})")

    # 抓取点：标题栏空白处（标题文字右侧、按钮左侧），点错了也只是点空白
    gx1, gx2 = before.x + 120, before.right - 110
    gy = before.y + 16
    grab_x = (gx1 + gx2) // 2
    grab_y = gy
    sx, sy = client.to_screen(grab_x, grab_y)
    print(f"\n  抓取点：画面 ({grab_x},{grab_y}) -> 屏幕 ({sx},{sy})")
    print(f"  目标位移：{DELTA}  拖动中…")

    drag(km, (sx, sy), DELTA)

    after = finder.find_best(grab(client), NAME)
    print()
    print("=" * 92)
    print("拖动后")
    print("=" * 92)
    if after is None:
        print("  ❌ 找不到了 —— 锚点扛不住位置变化")
        return 1
    print(f"  画面矩形 ({after.x},{after.y}) {after.w}x{after.h}  分数 {after.score:.3f}")
    print(f"  锚点     ({after.anchor_x},{after.anchor_y})")
    moved = (after.x - before.x, after.y - before.y)
    print(f"\n  实际位移 (画面坐标) {moved}   期望 {DELTA}")
    hit = abs(moved[0] - DELTA[0]) <= 12 and abs(moved[1] - DELTA[1]) <= 12
    print(f"  位移是否吻合: {'✅' if hit else '⚠️ 有偏差（EVE 窗口可能吸附对齐）'}")
    print(f"  拖动后分数 {after.score:.3f}（拖动前 {before.score:.3f}）")
    print(f"  → 分数{'基本不变，锚点对背景变化免疫' if abs(after.score - before.score) < 0.05 else '有变化，半透明背景影响了匹配'}")

    print("\n  拖回去…")
    back_x = after.x + 120
    bx, by = client.to_screen(back_x, after.y + 16)
    drag(km, (bx, by), (-moved[0], -moved[1]))
    restored = finder.find_best(grab(client), NAME)
    if restored is None:
        print("  ❌ 拖回后找不到了")
        return 1
    print(f"  还原后 ({restored.x},{restored.y}) 分数 {restored.score:.3f}")
    print(f"  与原始位置差 ({restored.x - before.x:+d}, {restored.y - before.y:+d})")

    print()
    print("=" * 92)
    print("结论")
    print("=" * 92)
    print("  窗口被拖动后仍能定位 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
