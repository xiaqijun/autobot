"""跃迁到总览里**蓝色的那一条** —— 发现红名后的"跑路"动作。

    uv run python scripts/warp_safe.py             # 演练：只说要点哪一行
    uv run python scripts/warp_safe.py --yes       # 真跳

用户："跃迁页中蓝色的条" —— 要跳去的安全建筑，在总览（跃迁页）里显示为
**蓝色底纹的一条**。

为什么这个设计很省事
--------------------
"蓝色底纹的行"这个检测在 :mod:`friendly_check` 里已经**实测跑通**（正负样本
都验过），而且它**顺便给出 y 坐标** —— 于是可以直接右键那一行，
**完全不需要认字、不需要认行号、也不需要新的标定**。

如果总览里蓝色的条有好几条，取**最上面那条**（距离排序下最近的那个）。

优先级（用户指定，2026-10-15）
------------------------------
    安全点  >  铁壁  >  空堡  >  阿塔诺

.. important::
   **这一版还没实现优先级。** 因为这四样在总览上**都是蓝色的** ——
   而现在的检测只认得出"有一条蓝色的"，**认不出它是哪一类**。

   要实现得先能区分类型，可行路线（择一）：

   1. **专用总览页，按优先级依次试**（最稳，推荐）
      建几个页，每页只留一类：``安全点`` / ``铁壁`` / ``空堡`` / ``阿塔诺``。
      跑路时按优先级依次看：那一页有蓝条就跳它，没有就看下一页。
      每页第一条蓝条都是无歧义的 ✓ 不需要认字 ✓
   2. **认图标**：总览行的类型图标形状不同（建筑 / 书签）—— 要模板匹配，
      而且得先截模板
   3. **认类型列的字**：那要 OCR（本项目已否决）
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import friendly_check as fc  # noqa: E402

from autobot.actions import grab_frame, warp_to_row  # noqa: E402
from autobot.human import human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.scanner import ScanRow  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import Matcher  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

PROFILE_DIR = _HERE.parent / "ui_profiles"

ROW_H = 22
"""总览行高（像素），只用来造一个够高的行框给 right_click_row 用。"""

SAFE_ROW = (263, 530, 455, 549)
"""「安全点」窗口里那一行的屏幕范围 ``(x1, y1, x2, y2)``。

实测（2026-10-15，1920x1032）：窗口标题「安全点 (角色名) [0]」在 y≈460，
列头（标记/类型/跳跃/恒星系）在 y≈500，唯一那行
「📍 安全点-1  坐标 0  S-0B8I*」在 **y≈530~549**，x 从 263 到 455。

.. important::
   这是个**一次性标定值**，而且是整条跑路链上最脆的一块：窗口挪了、或者
   里面多了一行，这个坐标就不对了。

   好在**错了是安全的** —— 右击到空白处根本不会出菜单，
   :func:`~autobot.actions.warp_to_row` 找不到「跃迁至 0 m 内」就返回 False，
   于是自动退到总览那条路（见 main）。不会瞎跳。

   窗口挪了就用 ``--safe-row x1,y1,x2,y2`` 覆盖。
"""


def warp_safe_spot(client, km, matcher, *, region, rng) -> bool:
    """试「安全点」窗口：右击那一行 -> 跃迁到 0 m 内。成功返回 True。"""
    x1, y1, x2, y2 = region
    row = ScanRow(index=0, top=y1, bottom=y2, x1=x1, x2=x2)
    print(f"  试「安全点」窗口那一行（{x1},{y1})-({x2},{y2}）…")
    return warp_to_row(client, km, matcher, row)


def blue_rows_now(client, region=fc.DEFAULT_REGION):
    """抓一帧，返回总览里蓝色底纹的行 ``[(y1, y2, 占比), ...]``（从上到下）。"""
    img = grab_frame(client).image
    tint, (x1, y1, x2, y2) = fc.tint_of(img, region, "blue")
    rows = fc.blue_rows(tint, y1, x2 - x1)
    return rows, (x1, y1, x2, y2)


def main() -> int:
    ap = argparse.ArgumentParser(description="跃迁到总览里蓝色的那一条（跑路用）")
    ap.add_argument("--region", type=fc.parse_region, default=fc.DEFAULT_REGION,
                    help=f"总览区域 x1,y1,x2,y2（默认 {fc.DEFAULT_REGION}）")
    ap.add_argument("--which", type=int, default=1,
                    help="蓝色的条有好几条时，跳第几条（从上往下数，默认 1 = 最上面那条）")
    ap.add_argument("--safe-row", type=fc.parse_region, default=SAFE_ROW,
                    help=f"「安全点」窗口里那一行的位置（默认 {SAFE_ROW}）")
    ap.add_argument("--no-safe", action="store_true",
                    help="不试「安全点」窗口，直接走总览那条路")
    ap.add_argument("--yes", action="store_true", help="真跳（不加就是演练）")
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
        if not client.capturable:
            print("  ❌ 还原后还是抓不到画面")
            return 1

    km = JDKeyDevice()
    rng = random.Random()
    matcher = Matcher(str(PROFILE_DIR), scales=(1.0,))

    # ---- ① 先试「安全点」窗口（优先级最高的那个） ----
    if args.yes and not args.no_safe:
        with input_focus(client.hwnd):
            human_pause(rng, (0.2, 0.4))
            if warp_safe_spot(client, km, matcher, region=args.safe_row, rng=rng):
                print("  ✅ 跃迁指令已发（安全点）")
                return 0
        print("  「安全点」窗口没点到（窗口挪了？里面空了？）—— 退到总览")

    with input_focus(client.hwnd):
        time.sleep(0.5)
        rows, (x1, y1, x2, y2) = blue_rows_now(client, args.region)

    print(f"总览区域 ({x1},{y1})-({x2},{y2})")
    if not args.no_safe:
        print(f"先试「安全点」窗口：{args.safe_row}")
    if not rows:
        print("  ❌ 没有蓝色底纹的行 —— 总览上没看到要跳的目标")
        print("     （「跃迁」页选对了吗？蓝色的条要真的在列表里）")
        return 1

    print(f"  找到 {len(rows)} 条蓝色底纹的行：")
    for n, (a, b, f) in enumerate(rows, 1):
        mark = "  ← 跳这条" if n == args.which else ""
        print(f"    {n}. y {a}~{b}   最宽占比 {f:.0%}{mark}")

    if args.which < 1 or args.which > len(rows):
        print(f"  ❌ --which {args.which} 超了（只有 {len(rows)} 条）")
        return 1

    a, b, _ = rows[args.which - 1]
    mid = (a + b) // 2
    row = ScanRow(index=args.which - 1, top=mid - ROW_H // 2, bottom=mid + ROW_H // 2,
                  x1=x1 + 20, x2=x2 - 20)

    if not args.yes:
        print()
        print(f"  演练：会先试「安全点」窗口（{args.safe_row}），")
        print(f"        没点到才退到总览、对 y={mid} 那一行右键 -> 跃迁到 0 m 内")
        print("  确认无误后加 --yes 真跳。")
        return 0

    print()
    print(f"  右键 y={mid} 那一行 -> 跃迁到 0 m 内…")
    matcher = Matcher(str(PROFILE_DIR), scales=(1.0,))
    with input_focus(client.hwnd):
        human_pause(rng, (0.2, 0.4))
        if not warp_to_row(client, km, matcher, row):
            print("  ❌ 没点到「跃迁至 0 m 内」—— 手动看一眼")
            return 1
    print("  ✅ 跃迁指令已发")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
