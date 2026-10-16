"""看总览里有没有**友军**（按颜色认 ✓）—— CLI 壳子 ✓

逻辑搬到 :mod:`autobot.tint` 了 ✓（local_watch / warp_safe / where_am_i 还在
``from friendly_check import ...``，所以这里把名字**原样转发**出来 ✓）

    uv run python scripts/friendly_check.py                # 判定：有友军 / 没友军
    uv run python scripts/friendly_check.py --calibrate    # 标定：看看现在有几块蓝
    uv run python scripts/friendly_check.py --enemy        # 改查本地名单里的红名

判据摘要：总览友军 = **整行蓝色底纹**（占比 >= 45%）✓
          本地红名 = **名字前那个红色小图标**（这一带红像素 >= 20）✓ —— 两个不一样 ✗
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.tint import (  # noqa: E402,F401  —— 老名字全部转发 ✓
    BLUE_MIN_B,
    DEFAULT_REGION,
    LOCAL_REGION,
    MIN_ENEMY_PIXELS,
    MIN_ROW_FRAC,
    MIN_ROW_LINES,
    RED_MIN_R,
    _fmt,
    blue_rows,
    blue_tint,
    enemy_rows,
    has_friendly,
    parse_region,
    tint_of,
)
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="看总览里有没有友军（按蓝色底纹认）")
    ap.add_argument("--region", type=parse_region, default=DEFAULT_REGION,
                    help=f"判定区域 x1,y1,x2,y2（默认 {DEFAULT_REGION}）")
    ap.add_argument("--enemy", action="store_true",
                    help="改查**本地名单里的敌人**（偏红底纹），区域自动换成 Local")
    ap.add_argument("--calibrate", action="store_true",
                    help="标定：把每一行的偏色占比打出来，方便看阈值合不合适")
    args = ap.parse_args()
    if args.enemy and args.region == DEFAULT_REGION:
        args.region = LOCAL_REGION          # 没显式给 --region 就按用途挑区域
    kind = "red" if args.enemy else "blue"
    what = "敌人（本地名单）" if args.enemy else "友军（总览）"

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

    with input_focus(client.hwnd):
        time.sleep(0.5)
        img = grab_frame(client).image

    tint, (x1, y1, x2, y2) = tint_of(img, args.region, kind)
    rows = enemy_rows(tint, y1) if args.enemy else blue_rows(tint, y1, x2 - x1)
    frac = tint.mean(axis=1) if tint.size else np.zeros(0)

    print(f"区域 ({x1},{y1})-({x2},{y2})  {x2 - x1}x{y2 - y1}")
    print(f"  偏色像素 {int(tint.sum())} 个（{100 * tint.mean() if tint.size else 0:.2f}%）"
          f"   整行阈值：占比 >= {MIN_ROW_FRAC:.0%} 且连续 >= {MIN_ROW_LINES} 条线")

    if args.calibrate:
        if len(frac) == 0:
            print("  ⚠️ 区域是空的 —— 框错了")
        else:
            top = sorted(range(len(frac)), key=lambda i: -frac[i])[:8]
            print("  偏色占比最高的 8 条扫描线：")
            for i in top:
                if frac[i] <= 0:
                    break
                bar = "█" * int(frac[i] * 30)
                print(f"    y {y1 + i:>4}   {frac[i]:>5.1%}  {bar}")
            print()
            print("  怎么读：")
            print("    · 如果**一整条连续的带**（>= 10 条线）占比都过半 —— 那就是友军行")
            print("    · 只有零星几条线占比高 —— 那是文字/图标边缘，不算")
            print("    · 全是 0 —— 总览上确实没有友军（或者你在站里，总览是空的）")
        print()
        if rows:
            print(f"  → 判定：有{what} ✅（{len(rows)} 条偏色底纹的行）")
            for a, b, f in rows:
                print(f"      y {a}~{b}（{b - a + 1} 条线，最宽占比 {_fmt(f)}）")
            return 0
        print(f"  → 判定：没有{what}")
        return 2

    if rows:
        print(f"  → 有{what} ✅（{len(rows)} 条偏色底纹的行）")
        for a, b, f in rows:
            print(f"      y {a}~{b}（{b - a + 1} 条线，最宽占比 {_fmt(f)}）")
        return 0
    print(f"  → 没有{what}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
