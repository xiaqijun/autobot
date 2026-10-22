"""**右键子菜单**识别成功率 ✓ —— 用户 2026-10-21："主要是右键打开的子菜单"

    uv run python scripts/test_submenu_recognition.py --go --rounds 5

一轮做四步（**真右键 + 真悬停** ✓ 但**不点任何菜单项** ✗ 不会跃迁 ✓）：

    ① 右键打开第一层 -> 在菜单面板里认「跃迁至…」**父项** ✓
    ② **悬停**父项 -> 子菜单弹出 ✓（这是用户关心的那一步 ✓）
    ③ 在子菜单里认**距离项**（「<N> km 内」/「0 m 内」✓，N = 默认跃迁距离 ✓）
    ④ 点空白收掉 ✓

统计（每项独立算 ✓ 因为失败点可能在任何一步）：

    第一层父项 / 悬停有效（子菜单出现）/ 距离项认到 / 距离项**正好是目标距离**
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import settings  # noqa: E402

from autobot.client import (BotClient, menu_read_region,  # noqa: E402
                            menu_rect_by_black_box, menu_rect_by_diff,
                            menu_sub_region, warp_km_in_line)


def _ocr_region(bot, img, rect):
    x0, y0, x1, y1 = (int(v) for v in rect)
    crop = img[y0:y1, x0:x1]
    if crop.size == 0:
        return []
    big = cv2.resize(crop, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
    return [(t, s, (int(b[0] / 1.5), int(b[1] / 1.5),
                    int(b[2] / 1.5), int(b[3] / 1.5)))
            for t, s, b in bot.ocr.read_fast(big, min_h=10, max_h=60,
                                             min_w=16, max_w=300, max_boxes=16)]


def main() -> int:
    ap = argparse.ArgumentParser(description="右键子菜单识别成功率（不点菜单）")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--rounds", type=int, default=5)
    args = ap.parse_args()

    want_km = float(getattr(settings, "默认跃迁距离_km", 50.0))
    bot = BotClient.connect(settings)
    hit = {"parent": 0, "popup": 0, "item": 0, "exact": 0, "n": 0}
    try:
        bot.windows()
        rows = bot.read_anomalies()
        if not rows:
            print("扫描器没有异常点 ✗")
            return 2
        row = bot.row_box(rows[0])
        cx, cy = (row.x1 + row.x2) // 2, (row.top + row.bottom) // 2
        print(f"目标：{rows[0].get('名字', '?')}  右键点 ({cx}, {cy})  "
              f"目标距离 {want_km:g} km")
        if not args.go:
            print("\n（加 --go 才真做 ✓ 真右键 + 悬停 ✓ 但不点菜单项 ✗）")
            return 0
        print(f"\n3 秒后开始，共 {args.rounds} 轮…")
        time.sleep(3)
        bot.release_all()
        bot.close_menu_safe()

        for i in range(args.rounds):
            hit["n"] += 1
            with bot.focus():
                bot._right_click_at(cx, cy)
                time.sleep(0.35)
                lvl1 = bot.grab()
            pre = getattr(bot, "_pre_click_frame", None)
            rect = (menu_rect_by_diff(pre, lvl1, cx, cy) if pre is not None else None) \
                or menu_rect_by_black_box(lvl1, cx, cy) \
                or menu_read_region(cx, cy, lvl1.shape[1], lvl1.shape[0])
            items1 = _ocr_region(bot, lvl1, rect)
            x0, y0 = int(rect[0]), int(rect[1])
            # **父项要挑不带数字的那一块** ✓（2026-10-21 实测踩过 ✗）：
            # 第一层里常常同时有「跃迁至 0 m 内」（**直接项** ✓ 悬停它子菜单不开 ✗）
            # 和「跃迁至 ▶」（**父项** ✓ 悬停它才开 ✓）。
            # 判据和产品代码一致：带 ▶ / 带括号 / **没有数字** -> 父项 ✓
            import re as _re

            parent = None
            for t, _s, b in items1:
                tt = t.replace(" ", "").replace("　", "")
                if "跃迁至" not in tt:
                    continue
                is_parent = ("▶" in tt or _re.search(r"跃迁至[（(]", tt) is not None
                             or not any(ch.isdigit() for ch in tt))
                if not is_parent:
                    continue
                box = (x0 + b[0], y0 + b[1], x0 + b[2], y0 + b[3])
                if parent is None or not any(ch.isdigit() for ch in tt):
                    parent = box
                    if not any(ch.isdigit() for ch in tt):
                        break
            hit["parent"] += parent is not None
            if parent is None:
                print(f"  第 {i + 1} 轮：第一层就没认到父项 ✗  {[t for t, _s, _b in items1][:6]}")
                bot.close_menu_safe()
                time.sleep(0.5)
                continue

            hx, hy = (parent[0] + parent[2]) // 2, (parent[1] + parent[3]) // 2
            with bot.focus():
                from autobot.human import human_move_to

                human_move_to(bot.km(), *bot.client.to_screen(hx, hy),
                              tolerance=5, rng=bot.rng)
                bot.km().move_to(*bot.client.to_screen(hx, hy))
                time.sleep(0.75)
                lvl2 = bot.grab()
            if not args.go:
                lvl2 = lvl1
            # 子菜单：贴着父项开 ✓（左边或右边 ✓）
            sub_region = menu_sub_region((parent[0], hy - 8, parent[2], hy + 8),
                                         lvl2.shape[1], lvl2.shape[0])
            items2 = _ocr_region(bot, lvl2, sub_region)
            texts2 = [t.replace(" ", "") for t, _s, _b in items2]
            popup = any("内" in t or "km" in t.lower() for t in texts2) or \
                any("清除" in t or "保存" in t for t in texts2)
            hit["popup"] += popup
            # 子菜单里**所有**距离项都收（不能只取第一条 ✗ —— 第一条通常是 0 km ✓）
            kms = []
            for t in texts2:
                km = warp_km_in_line(t, allow_inner=True)
                if km is not None:
                    kms.append(km)
            item_km = kms[0] if kms else None
            hit["item"] += bool(kms)
            exact = any(abs(k - want_km) < 0.01 for k in kms)
            hit["exact"] += exact
            want = f"目标 {want_km:g}km {'✓' if exact else '✗'}"
            print(f"  第 {i + 1} 轮：父项 ✓ 悬停 {'✓' if popup else '✗'} "
                  f"距离项 {'✓' if kms else '✗'}  读到 {sorted(set(kms))[:8]}  "
                  f"{want}  子菜单 {len(items2)} 块")
            bot.close_menu_safe()
            time.sleep(0.5)

        n = max(hit["n"], 1)
        print("\n" + "=" * 62)
        print(f"跑了 {n} 轮（真右键 + 真悬停 ✓ 没点菜单项 ✗）")
        print(f"  ① 第一层认到父项「跃迁至」  {hit['parent']}/{n}  {hit['parent'] / n * 100:.0f}%")
        print(f"  ② 悬停后子菜单弹出          {hit['popup']}/{n}  {hit['popup'] / n * 100:.0f}%")
        print(f"  ③ 子菜单认到距离项          {hit['item']}/{n}  {hit['item'] / n * 100:.0f}%")
        print(f"  ④ 距离项正好是目标 {want_km:g}km  {hit['exact']}/{n}  {hit['exact'] / n * 100:.0f}%")
        print("=" * 62)
        return 0 if hit["item"] else 1
    finally:
        bot.close()


if __name__ == "__main__":
    raise SystemExit(main())
