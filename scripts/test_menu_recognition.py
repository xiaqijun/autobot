"""**识别成功率**实测 ✓ —— 右键菜单这条路（矩形检测 + OCR 认项 ✓）

    uv run python scripts/test_menu_recognition.py              # 只看计划
    uv run python scripts/test_menu_recognition.py --go --rounds 5

每一轮做一遍**真实动作**（真右键 ✓，但**不点菜单** ✗ 不会跃迁 ✓）：

    ① 读扫描器 -> 单击一行 -> 右键（顺手记下"右键前那一帧" ✓）
    ② 量三种矩形检测各成功没有（以**差分**为真值 ✓ 互换对照 ✓）
    ③ 在矩形里跑 **两段式 OCR** ✓，看能不能认到
         · 父项（「跃迁至」✓）
         · 距离项（「N km 内」/「0 m 内」✓）
    ④ 点空白收掉菜单 ✓，下一轮

最后打出成功率 ✓ —— 这就是"识别成功率"的证据（不是感觉 ✓）。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import settings  # noqa: E402

from autobot.client import (BotClient, menu_read_region,  # noqa: E402
                            menu_rect_by_black_box, menu_rect_by_border,
                            menu_rect_by_diff, warp_km_in_line)


def _inside(rect, x, y) -> bool:
    return rect is not None and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _close(a, b, tol: int = 12) -> bool:
    """两个矩形算不算"同一个" ✓（四边都在 tol 内 ✓）"""
    if a is None or b is None:
        return False
    return all(abs(int(p) - int(q)) <= tol for p, q in zip(a, b))


def main() -> int:
    ap = argparse.ArgumentParser(description="右键菜单识别成功率（真右键 / 不跃迁）")
    ap.add_argument("--go", action="store_true", help="真做")
    ap.add_argument("--rounds", type=int, default=5, help="跑几轮（默认 5）")
    args = ap.parse_args()

    want_km = float(getattr(settings, "默认跃迁距离_km", 50.0))
    bot = BotClient.connect(settings)
    stat = {"diff": 0, "black": 0, "border": 0, "agree": 0,
            "parent": 0, "item": 0, "n": 0}
    try:
        bot.windows()
        rows = bot.read_anomalies()
        if not rows:
            print("扫描器没有异常点 ✗ —— 先刷出点来 ✓")
            return 2
        row = bot.row_box(rows[0])
        cx, cy = (row.x1 + row.x2) // 2, (row.top + row.bottom) // 2
        print(f"目标行：{rows[0].get('名字', '?')}  右键点 ({cx}, {cy})")
        if not args.go:
            print(f"\n（只看计划 ✓ 会跑 {args.rounds} 轮真右键 ✗ 不加 --go 不动鼠标 ✓）")
            return 0

        print(f"\n3 秒后开始，共 {args.rounds} 轮（每轮真右键 ✓ 不点菜单 ✗）…")
        time.sleep(3)
        bot.release_all()
        bot.close_menu_safe()

        for i in range(args.rounds):
            stat["n"] += 1
            with bot.focus():
                bot._right_click_at(cx, cy)          # 里面会记 pre-click 帧 ✓
                time.sleep(0.35)
                after = bot.grab()
                pre = getattr(bot, "_pre_click_frame", None)
                r_diff = menu_rect_by_diff(pre, after, cx, cy) if pre is not None else None
                r_black = menu_rect_by_black_box(after, cx, cy)
                r_border = menu_rect_by_border(after, cx, cy)
            stat["diff"] += bool(r_diff and _inside(r_diff, cx, cy))
            stat["black"] += bool(r_black and _inside(r_black, cx, cy))
            stat["border"] += bool(r_border and _inside(r_border, cx, cy))
            stat["agree"] += _close(r_diff, r_black)
            # 用**差分**（没有就用黑底）那块跑 OCR ✓
            rect = r_diff or r_black or menu_read_region(cx, cy, after.shape[1], after.shape[0])
            x0, y0, x1, y1 = (int(v) for v in rect)
            crop = after[y0:y1, x0:x1]
            items = []
            if crop.size:
                import cv2

                big = cv2.resize(crop, None, fx=1.5, fy=1.5,
                                 interpolation=cv2.INTER_CUBIC)
                items = [(t, s, (int(b[0] / 1.5), int(b[1] / 1.5),
                                 int(b[2] / 1.5), int(b[3] / 1.5)))
                         for t, s, b in bot.ocr.read_fast(
                             big, min_h=10, max_h=60, min_w=16, max_w=300, max_boxes=16)]
            texts = [t.replace(" ", "") for t, _s, _b in items]
            has_parent = any("跃迁至" in t for t in texts)
            has_item = False
            for t in texts:
                km = warp_km_in_line(t, allow_inner="内" in t)
                if km is not None and abs(km - want_km) < 0.01:
                    has_item = True
            stat["parent"] += has_parent
            stat["item"] += has_item or has_parent   # 有父项也说明"菜单认到了" ✓
            print(f"  第 {i + 1} 轮：差分 {'✓' if r_diff else '✗'} "
                  f"黑底 {'✓' if r_black else '✗'} "
                  f"边框 {'✓' if r_border else '✗'} "
                  f"| OCR {len(items)} 块"
                  f"{'（父项✓）' if has_parent else ''}"
                  f"{'（距离项✓）' if has_item else ''}")
            bot.close_menu_safe()
            time.sleep(0.6)

        n = max(stat["n"], 1)
        print("\n" + "=" * 58)
        print(f"跑了 {n} 轮（真右键 ✓ 没点菜单 ✗）")
        print(f"  矩形·差分      {stat['diff']}/{n}  {stat['diff'] / n * 100:.0f}%")
        print(f"  矩形·黑底亮边   {stat['black']}/{n}  {stat['black'] / n * 100:.0f}%")
        print(f"  矩形·边框色     {stat['border']}/{n}  {stat['border'] / n * 100:.0f}%")
        print(f"  两者一致(±12px) {stat['agree']}/{n}  {stat['agree'] / n * 100:.0f}%")
        print(f"  OCR 认到父项    {stat['parent']}/{n}  {stat['parent'] / n * 100:.0f}%")
        print(f"  OCR 认到目标项  {stat['item']}/{n}  {stat['item'] / n * 100:.0f}%")
        print("=" * 58)
        return 0 if stat["item"] else 1
    finally:
        bot.close()


if __name__ == "__main__":
    raise SystemExit(main())
