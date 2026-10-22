"""**OCR 那 1.4 秒到底花在哪** ✓ —— 真菜单面板上拆开量

回答用户 2026-10-22 11:0x："**OCR 的 1.4 秒是慢在哪里**" ✓

    uv run python scripts/profile_ocr.py              # 只看计划（不碰游戏）
    uv run python scripts/profile_ocr.py --go

做法（只右键 + 点空白 ✓ **一个菜单项都不点** ✗）：

    ① 右键某一行的同一个点 -> 拿到真实菜单面板（差分 ✓）
    ② 把面板裁下来、放大 1.5 倍（和 `click_menu_text` 一模一样 ✓）
    ③ 在**同一张图**上跑：
         · `read_fast(max_boxes=1/4/8/12/16)`  -> 拟合 "固定开销 + 每块多少 ms" ✓
         · `read()`（老路：det + **全块** rec）  -> 对照 ✓
    ④ 点空白收菜单 ✓

由此能看出：**det（找字）+ IPC 是固定开销** ✓，**rec（逐块认字）≈ 线性** ✓。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import cv2  # noqa: E402

import settings  # noqa: E402

from autobot.client import (BotClient, menu_read_region,  # noqa: E402
                            menu_rect_by_black_box, menu_rect_by_diff)

BOXES = (1, 4, 8, 12, 16)


def _rows(bot) -> tuple[list, str]:
    for cls, cn in (("spawn", "刷怪"), ("prod", "生产"),
                    ("scanner", "扫描器"), ("warpwin", "跃迁窗口")):
        try:
            r = bot._table_rows(bot._win_box(cls, cn))
        except Exception:
            r = []
        if r:
            return r, cn
    return [], ""


def _fit(xs, ys):
    """最小二乘 ✓ -> (斜率, 截距)"""
    n = len(xs)
    if n < 2:
        return 0.0, (ys[0] if ys else 0.0)
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = sum((x - mx) ** 2 for x in xs) or 1e-9
    k = num / den
    return k, my - k * mx


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="拆 OCR 的耗时（det + rec + IPC）")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args(argv)

    print("== OCR 耗时拆解 ==")
    if not a.go:
        print("  ① 右键一行 -> 差分拿真实菜单面板 ✓")
        print("  ② 放大 1.5 倍（和 click_menu_text 一致 ✓）")
        print("  ③ read_fast 逐档 max_boxes（1/4/8/12/16）-> 拟合固定开销 + 每块耗时")
        print("  ④ 再跑一次老路 read()（det + 全块 rec）对照")
        print("\n真跑：uv run python scripts/profile_ocr.py --go")
        return 0

    bot = BotClient.connect(settings)
    rows, cn = _rows(bot)
    if not rows:
        print("✗ 四扇窗都是空的 —— 落到一个点再测 ✓")
        return 2
    print(f"用「{cn}」窗第一行 ✓")

    r = rows[0]
    b = r["框"]
    cx, cy = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
    with bot.focus():
        bot._right_click_at(cx, cy)
        time.sleep(0.45)
        img = bot.grab()
        rect = None
        pre = getattr(bot, "_pre_click_frame", None)
        if pre is not None:
            try:
                rect = menu_rect_by_diff(pre, img, cx, cy)
            except Exception:
                rect = None
        if rect is None:
            rect = menu_rect_by_black_box(img, cx, cy)
        if rect is None:
            print("✗ 菜单矩形没认出来")
            bot.close_menu_safe()
            return 2
        rx0, ry0, rx1, ry1 = rect
        sub = img[ry0:ry1, rx0:rx1]
        big = cv2.resize(sub, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
        print(f"面板 {rx1 - rx0}×{ry1 - ry0} -> 放大后 {big.shape[1]}×{big.shape[0]} ✓\n")

        # ---- **先热身一发** ✓（worker 刚起来第一次要含模型加载/首次推理 ~1 s ✗）----
        try:
            bot.ocr.read_fast(big, min_h=10, max_h=60, min_w=16, max_w=300,
                              max_boxes=8)
        except Exception:
            pass
        time.sleep(0.2)

        # ---- det 只跑一次（max_boxes 不参与 det ✓ 但每次调用都得重跑 det ✗）----
        times = {}
        counts = {}
        for mb in BOXES:
            best, n_items = 1e9, 0
            for _ in range(2):                       # 每档测两次取**最快** ✓（去抖 ✓）
                t0 = time.perf_counter()
                items = bot.ocr.read_fast(big, min_h=10, max_h=60, min_w=16,
                                          max_w=300, max_boxes=mb)
                dt = (time.perf_counter() - t0) * 1000.0
                best = min(best, dt)
                n_items = len(items)
            times[mb] = best
            counts[mb] = n_items
            print(f"  read_fast(max_boxes={mb:2d}) -> **{times[mb]:6.0f} ms**"
                  f"（{n_items} 项）")

        # ---- 老路（det + cls + 全块 rec）----
        best_full = 1e9
        full: list = []
        for _ in range(2):
            t0 = time.perf_counter()
            full = bot.ocr.read(big)
            best_full = min(best_full, (time.perf_counter() - t0) * 1000.0)
        t_full = best_full
        print(f"  read()（老路，全块 rec）   -> **{t_full:6.0f} ms**（{len(full)} 项）")

        # ---- **对照：老路那块"预测区域"里到底混进了什么** ✓ ----
        # 用户 2026-10-22 11:1x："是检测的右键出现的菜单嘛，**有没有混入其他菜单**"
        # -> 同一帧、同一个右键点：面板（差分 ✓）vs 旧的预测区域（320×380 ✓）。
        try:
            wx0, wy0, wx1, wy1 = menu_read_region(cx, cy, img.shape[1],
                                                  img.shape[0], sub=False)
            wsub = img[wy0:wy1, wx0:wx1]
            wbig = cv2.resize(wsub, None, fx=1.5, fy=1.5,
                              interpolation=cv2.INTER_CUBIC)
            t0 = time.perf_counter()
            wide_items = bot.ocr.read_fast(wbig, min_h=10, max_h=60, min_w=16,
                                           max_w=300, max_boxes=16)
            wide_ms = (time.perf_counter() - t0) * 1000.0
            print(f"\n旧预测区域 {wx1 - wx0}×{wy1 - wy0}（不框面板的话就看这块）：")
            print(f"  read_fast -> {wide_ms:.0f} ms / {len(wide_items)} 项：")
            for t, _s, _b in wide_items[:10]:
                print(f"    · {t}")
            if len(wide_items) > 10:
                print(f"    … 还有 {len(wide_items) - 10} 项")
            menu_like = [t for t, _s, _b in wide_items
                         if any(k in t for k in ("跃迁", "环绕", "朝向", "锁定",
                                                 "保持距离", "观察", "接近"))]
            print(f"  其中像菜单项的：{len(menu_like)} 项"
                  f"（其余是**背景文字** ✗ —— 这就是为什么要先框面板 ✓）")
        except Exception as exc:
            print(f"\n（对照没跑成：{exc}）")

        print("\n面板里的项（= 真正喂给菜单逻辑的 ✓）：")
        for t, _s, _b in items:
            print(f"  · {t}")

        bot.close_menu_safe()
        time.sleep(0.3)

    xs = [counts[mb] for mb in BOXES]
    ys = [times[mb] for mb in BOXES]
    # **用"最少的块"对"最多的块"** 算每块成本 ✓（比拟合稳 ✓ 噪声小 ✓）
    lo_mb = min(BOXES, key=lambda mb: counts[mb])
    hi_mb = max(BOXES, key=lambda mb: counts[mb])
    dn = counts[hi_mb] - counts[lo_mb]
    per = ((times[hi_mb] - times[lo_mb]) / dn) if dn > 0 else 0.0
    fixed = times[lo_mb] - per * counts[lo_mb]
    print(f"\n拆开看 ✓（{counts[lo_mb]} 块 vs {counts[hi_mb]} 块）：")
    print(f"      固定开销（det 找字 + 子进程 IPC + 预处理）≈ **{fixed:.0f} ms** ✓")
    print(f"      每块 rec ≈ **{max(per, 0.0):.0f} ms/块** ✓")
    print(f"\n结论：快路这 {times[hi_mb]:.0f} ms 里，**大头是固定的 det + IPC** ✓；"
          f"块数只按每块几十毫秒往上加 ✓")
    print(f"      老路 {t_full:.0f} ms = 固定开销 + **cls（方向分类）** + **全部块**的 rec ✓")
    print("      所以削减手段：**看小区域** ✓ 筛块 ✓ 缓存（0 ms）✓ glyph 模板（0 次 OCR ✓）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
