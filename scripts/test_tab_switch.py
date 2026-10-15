"""实测：能不能**可靠地切到「友军」页**。

为什么必须搞清楚
----------------
用户："友军过滤了其他，只有友军" —— **「友军」页只显示友军**。
所以别的页**不能代替**它：切不过去就等于"没友军"的**假阴性**，
而这在安全检查里是最危险的方向。

切页要解决两件事
----------------
1. **点哪里** —— 用户备注：标签是**彩色**的（跃迁淡紫 / 作战红 / 目标黄 /
   生产青 / **友军浅蓝** / 跑蛋绿 / 特殊红）。所以可以**按颜色找**，
   不用标定坐标 ✓（加页删页改顺序都不影响）
2. **切没切成功** —— 标签栏上**没有下划线、没有高亮框**（实测：底部
   三行亮度全是 13，均匀背景；各段亮度 39~46，分不出活跃页）。
   所以只能找**别的**信号 —— 本脚本试的是**总览标题栏**。

用法::

    uv run python scripts/test_tab_switch.py            # 自动找「友军」并点它
    uv run python scripts/test_tab_switch.py --x 1825 --y 213   # 手动给坐标
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import numpy as np  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.human import human_click, human_move_to, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

SHOTS = Path("D:/github/autobot/ui_profiles")

TTY1, TTY2, TTX1, TTX2 = 112, 140, 1440, 1915
"""总览**标题栏**区域 —— 试它是不是跟着页变。"""

TSY1, TSY2, TSX1, TSX2 = 200, 226, 1440, 1915
"""**标签栏**区域 —— 找「友军」那个浅蓝的按钮。"""


def grab(client):
    with input_focus(client.hwnd):
        time.sleep(0.4)
        return grab_frame(client).image


def find_lightblue(x1, y1, x2, y2, img):
    """在标签栏里找"浅蓝色文字"的横向范围（= 友军按钮）。

    「友军」的字是浅蓝，和「生产」的青不一样：青是绿蓝都高，浅蓝是**蓝最高、
    绿居中、红最低**。这里用"蓝明显压过红，但和绿差得不多"来抓它。
    """
    strip = img[y1:y2, x1:x2].astype(int)
    b, g, r = strip[:, :, 0], strip[:, :, 1], strip[:, :, 2]
    hit = (b > 120) & (b - r > 25) & (b - g > 3) & (b - g < 50)
    cols = np.where(hit.sum(axis=0) > 2)[0]
    if len(cols) == 0:
        return []
    segs = []
    start = prev = int(cols[0])
    for x in cols[1:]:
        x = int(x)
        if x - prev > 6:
            segs.append((start, prev))
            start = x
        prev = x
    segs.append((start, prev))
    # 宽一点的更像"一个按钮上的文字"（窄的可能是图标）
    return sorted(segs, key=lambda s: -(s[1] - s[0]))


def main() -> int:
    ap = argparse.ArgumentParser(description="试切「友军」页")
    ap.add_argument("--x", type=int, default=0, help="手动指定点击的 x")
    ap.add_argument("--y", type=int, default=0, help="手动指定点击的 y")
    args = ap.parse_args()

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了 —— 自动还原…")
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        client = find_eve_clients()[0]

    km = JDKeyDevice()
    rng = random.Random()

    img = grab(client)
    title_before = img[TTY1:TTY2, TTX1:TTX2].copy()

    if args.x and args.y:
        cx, cy = args.x, args.y
        print(f"用手动坐标 ({cx}, {cy})")
    else:
        segs = find_lightblue(TSX1, TSY1, TSX2, TSY2, img)
        if not segs:
            print("❌ 标签栏里没找到浅蓝文字 —— 颜色判据要重调")
            print("   先看看标签栏长什么样：把下面的图存出来对一下颜色")
            import cv2
            cv2.imwrite(str(SHOTS / "tabs_debug.png"),
                        img[TSY1:TSY2, TSX1:TSX2] if False else img[190:235, 1440:1915])
            print("   已存 ui_profiles/tabs_debug.png")
            return 1
        print(f"找到 {len(segs)} 段浅蓝文字：")
        for a, b in segs[:5]:
            print(f"    x {TSX1 + a}~{TSX1 + b}   宽 {b - a + 1}")
        a, b = segs[0]
        cx = TSX1 + (a + b) // 2
        cy = (TSY1 + TSY2) // 2
        print(f"-> 用最宽的那段，点 ({cx}, {cy})")

    with input_focus(client.hwnd):
        human_move_to(km, cx, cy, tolerance=5, rng=rng)
        human_click(km, rng=rng)
        human_pause(rng, (0.5, 0.9))

    img2 = grab(client)
    title_after = img2[TTY1:TTY2, TTX1:TTX2].copy()
    import cv2
    diff = int(np.abs(title_before.astype(int) - title_after.astype(int)).sum())
    print()
    print(f"标题栏像素变化量: {diff}")
    if diff > 20000:
        print("  => 标题跟着页变了 **可用作'当前在哪一页'的信号**")
    elif diff < 3000:
        print("  => 标题没变，它不是页名（这条路不通）")
    else:
        print("  => 变了一点点，不确定（可能是抗锯齿/闪烁）")

    cv2.imwrite(str(SHOTS / "title_before.png"),
                cv2.resize(title_before, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_NEAREST))
    cv2.imwrite(str(SHOTS / "title_after.png"),
                cv2.resize(title_after, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_NEAREST))
    print("已存 ui_profiles/title_before.png / title_after.png（对比看看）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
