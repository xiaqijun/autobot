"""看一眼「总览」类的三扇窗到底有几行 ✓（只读，不点不按 ✓）

    uv run python scripts/peek_overview.py

2026-10-20 22:24 的坑：机器人判"刷完了"✗，用户说"还有怪"✓ ——
一读之下总览写着「没有发现任何东西」✗，**连读 1 分钟 0 行** ✓。
EVE 总览**只列过滤器内的对象** ✗（范围 / 状态 / 类型）——
远处的怪、或者不搭理你的怪会被过滤掉 ✓ -> 机器人和你看到的是两套东西 ✗。

所以「刷怪窗空」这句话要能区分两种情况 ✓：
    ① 真的写着「没有发现任何东西」= 总览里就是没有（**去放宽过滤** ✓）
    ② 一个字都没读到 = OCR / 窗口出问题了 ✗（另一码事 ✓）
这个脚本把两样都打出来 ✓，顺手给出当前的「锁定距离」判断 ✓。
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import settings  # noqa: E402

from autobot.client import BotClient  # noqa: E402

WIN = [("spawn", "刷怪"), ("friendly", "友军"), ("prod", "生产")]


def main() -> int:
    bot = BotClient.connect(settings)
    try:
        bot.windows()
        for cls, cn in WIN:
            try:
                box = bot._win_box(cls, cn)
            except Exception as exc:
                print(f"\n【{cn}】认不到 ✗（{exc}）")
                continue
            print(f"\n【{cn}】框 = {tuple(box)}")
            try:
                rows = bot._table_rows(box)
            except Exception as exc:
                print(f"   读失败 ✗（{exc}）")
                continue
            if rows:
                for r in rows:
                    print(f"   {r['距离']:>8}  {r['文本'][:40]}")
            else:
                # 0 行有两种：**真写着"没有发现任何东西"** ✓ / **一个字都没读到** ✗
                try:
                    items = bot.ocr.read(bot.grab(), region=tuple(box))
                    texts = " ".join(t for t, _s, _b in items)
                except Exception as exc:
                    texts = f"（读不出：{exc}）"
                if "没有发现任何东西" in texts.replace(" ", ""):
                    print("   「没有发现任何东西」✓ = 总览里**真的没有** "
                          "-> 放宽这一栏的过滤范围 ✓")
                else:
                    print(f"   0 行，且没读到空窗提示 ✗ —— OCR 可能出问题 ✓"
                          f"\n   读到：{texts[:120]!r}")
    finally:
        bot.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
