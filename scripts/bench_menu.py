"""**菜单速度实测** ✓ —— glyph 快路 vs 两段式 OCR（同一块菜单，同一帧 ✓）

回答用户 2026-10-22 10:4x："**测试一下速度**" ✓

    uv run python scripts/bench_menu.py              # 只看计划（不碰游戏）
    uv run python scripts/bench_menu.py --go --rounds 3

每一轮（**真右键 ✓ 但不点任何菜单项** ✗ 不会跃迁、不会环绕 ✓）：

    ① 读「刷怪」窗（没有就读「生产」窗 ✓）-> 挑第一行
    ② 右键那一行 -> 量**菜单矩形**检测（黑底+亮边 ✓）
    ③ 在**同一块面板**上分别计时：
         · glyph 快路（模板匹配 ✓ 就是 `_glyph_menu_click` 用的那套 ✓）
         · 两段式 OCR（`read_fast` ✓ 就是 `click_menu_text` 用的那套 ✓）
    ④ 点空白收掉菜单 ✓ 下一轮

**只读保证**：只右键 + 点空白 ✓；菜单项一个都不点 ✗（所以不会跃迁/环绕/锁定 ✓）。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import cv2  # noqa: E402

import settings  # noqa: E402

from autobot.client import (BotClient, menu_rect_by_black_box,  # noqa: E402
                            menu_rect_by_diff)

WORDS = ("环绕", "朝向", "跃迁至", "锁定")
"""菜单里会用到的那几类词 ✓（glyph 快路就找这些 ✓）"""


def _pick_rows(bot) -> tuple[list, str]:
    """挑一扇有行的窗 ✓ -> ``(rows, 窗名)``

    优先「刷怪」/「生产」（刷怪点的菜单 ✓）；没落地时退到**扫描器** ✓
    —— 右键扫描器那一行同样会开菜单 ✓ 量速度一样有效 ✓（只右键、不点菜单项 ✓）。
    """
    for cls, cn in (("spawn", "刷怪"), ("prod", "生产"),
                    ("scanner", "扫描器"), ("warpwin", "跃迁窗口")):
        try:
            rows = bot._table_rows(bot._win_box(cls, cn))
        except Exception:
            rows = []
        if rows:
            return rows, cn
    return [], ""


def _bench_one(bot, rows, cn: str) -> dict:
    """量一轮 ✓ -> 各阶段毫秒数"""
    r = rows[0]
    b = r["框"]
    cx = (b[0] + b[2]) // 2
    cy = (b[1] + b[3]) // 2
    out = {"窗": cn, "行": f"{r.get('距离', '?')} {str(r.get('文本', ''))[:16]}"}

    bot._right_click_at(cx, cy)
    time.sleep(0.45)
    img = bot.grab()

    # ---- 菜单矩形：**右键前后差分**（主用 ✓ 用户教的那条 ✓）----
    # `_right_click_at` 右键前已经拍了一张 ✓（`_pre_click_frame` ✓）——
    # 菜单是新画上去的 ✓ 前后一减就框出来 ✓ 实测 2~5 ms ✓
    pre = getattr(bot, "_pre_click_frame", None)
    rect = None
    t0 = time.perf_counter()
    if pre is not None:
        try:
            rect = menu_rect_by_diff(pre, img, cx, cy)
        except Exception:
            rect = None
    out["diff_ms"] = (time.perf_counter() - t0) * 1000.0
    out["diff"] = "有" if rect is not None else "无"

    # ---- 兜底：黑底 + 亮边（没有"右键前那一帧"时用 ✓）----
    t0 = time.perf_counter()
    rect_bb = menu_rect_by_black_box(img, cx, cy)
    out["黑框_ms"] = (time.perf_counter() - t0) * 1000.0
    out["黑框"] = "有" if rect_bb is not None else "无"
    if rect is None:
        rect = rect_bb
    if rect is None:
        out["错误"] = "菜单矩形没认出来（差分和黑框都没成）"
        bot.close_menu_safe()
        return out
    rx0, ry0, rx1, ry1 = rect
    out["面板"] = f"{rx1 - rx0}×{ry1 - ry0}"

    # ---- glyph 快路 ✓（和 _glyph_menu_click 一模一样：只找那几类词 ✓）----
    words = [k for k in bot.glyphs.tpl if re.search("|".join(WORDS), k)]
    out["模板数"] = len(words)
    t0 = time.perf_counter()
    try:
        hits = bot.glyphs.find(img, wanted=words, region=(rx0, ry0, rx1, ry1))
    except Exception as exc:
        hits = {}
        out["错误"] = f"glyph 失败：{exc}"
    out["glyph_ms"] = (time.perf_counter() - t0) * 1000.0
    out["glyph命中"] = sum(len(v) for v in hits.values())

    # ---- 两段式 OCR ✓（和 click_menu_text 一模一样：放大 1.5 再读 ✓）----
    zoom = 1.5
    sub = img[ry0:ry1, rx0:rx1]
    items: list = []
    if sub.size:
        big = cv2.resize(sub, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
        t0 = time.perf_counter()
        try:
            items = bot.ocr.read_fast(big, min_h=10, max_h=60, min_w=16, max_w=300,
                                      max_boxes=16)
        except Exception as exc:
            out["错误"] = f"OCR 失败：{exc}"
        out["ocr_ms"] = (time.perf_counter() - t0) * 1000.0
    out["ocr项数"] = len(items)
    out["ocr文本"] = " | ".join(str(t) for t, _s, _b in items[:4])

    bot.close_menu_safe()
    time.sleep(0.35)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="菜单速度实测：glyph 快路 vs 两段式 OCR")
    ap.add_argument("--go", action="store_true", help="真的右键（不点菜单项 ✓）")
    ap.add_argument("--rounds", type=int, default=3, help="量几轮（默认 3 ✓）")
    a = ap.parse_args(argv)

    print("== 菜单速度实测 ==")
    print("  真右键 ✓ / 菜单项一个都不点 ✗（不会跃迁、不会环绕 ✓）")
    if not a.go:
        print("\n只显示计划（**没碰游戏** ✗）：")
        print("  ① 读「刷怪」窗（没有就读「生产」✓）-> 挑第一行")
        print("  ② 右键 -> 量菜单矩形（黑底+亮边 ✓）")
        print("  ③ 同一块面板：glyph 模板匹配 vs 两段式 OCR（放大 1.5 ✓）")
        print("  ④ 点空白收菜单 ✓")
        print("\n真跑：uv run python scripts/bench_menu.py --go --rounds 3")
        return 0

    bot = BotClient.connect(settings)
    rows, cn = _pick_rows(bot)
    if not rows:
        print("✗ 「刷怪」和「生产」窗都是空的 —— 先在游戏里落到一个刷怪点再测 ✓")
        return 2
    print(f"用「{cn}」窗那一行（共 {len(rows)} 行）✓\n")

    results = []
    with bot.focus():
        for i in range(1, max(1, a.rounds) + 1):
            try:
                out = _bench_one(bot, rows, cn)
            except Exception as exc:
                print(f"轮 {i}：✗ {exc}")
                try:
                    bot.close_menu_safe()
                except Exception:
                    pass
                continue
            results.append(out)
            print(f"轮 {i}：{out.get('面板', '?')} 面板  行 = {out.get('行', '')}")
            print(f"   菜单矩形：差分（{out.get('diff')}）**{out.get('diff_ms', 0):.1f} ms**"
                  f" / 黑底亮边（{out.get('黑框')}）{out.get('黑框_ms', 0):.1f} ms")
            if "错误" in out:
                print(f"   ✗ {out['错误']}")
                continue
            print(f"   glyph 快路：{out.get('模板数')} 个模板 / 命中 {out.get('glyph命中')} 处"
                  f" -> **{out['glyph_ms']:.1f} ms**")
            print(f"   两段式 OCR：{out.get('ocr项数')} 项 -> **{out.get('ocr_ms', 0):.0f} ms**"
                  f"（{str(out.get('ocr文本', ''))[:60]}）")
            if out.get("ocr_ms") and out.get("glyph_ms"):
                k = out["ocr_ms"] / max(out["glyph_ms"], 1e-6)
                print(f"   ≈ 快 **{k:.0f} 倍**（省 {out['ocr_ms'] - out['glyph_ms']:.0f} ms）")

    ok = [r for r in results if "错误" not in r and r.get("ocr_ms")]
    if ok:
        g = sum(r["glyph_ms"] for r in ok) / len(ok)
        o = sum(r["ocr_ms"] for r in ok) / len(ok)
        print(f"\n平均：glyph **{g:.1f} ms** / OCR **{o:.0f} ms**"
              f" —— 差 **{o - g:.0f} ms**（{o / max(g, 1e-6):.0f} 倍）✓")
        print(f"菜单矩形平均：差分 **{sum(r['diff_ms'] for r in ok) / len(ok):.1f} ms**"
              f" / 黑底亮边 **{sum(r['黑框_ms'] for r in ok) / len(ok):.1f} ms** ✓")
        print("（glyph 是『学过这个词』之后的耗时 ✓；第一次还得靠 OCR + 顺手学 ✓）")
    else:
        print("\n没有拿到有效数据 ✗ —— 看一眼上面的错误 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
