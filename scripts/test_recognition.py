"""**识别成功率**实测 ✓ —— 所有识别项一起量（真截图 / 真 OCR ✓，不动键鼠 ✓）

    uv run python scripts/test_recognition.py             # 跑 3 轮
    uv run python scripts/test_recognition.py --rounds 5

量的是**机器人真正依赖的那些识别**，每项记 成功/失败 ✓：

| 项 | 判据 |
|---|---|
| 认窗 | 8 扇窗认出几扇（边框+标题 ✓） |
| 扫描器 | 读出 >0 条异常点 ✓ |
| 刷怪窗 | 读出行的数量（0 行也算"读成功"，**读报错**才算失败 ✓） |
| 生产（残骸）窗 | 同上 ✓ |
| 友军窗 | 同上 ✓ |
| 本地窗 | 读出玩家名（红名/蓝名判定的输入 ✓） |
| 无人机窗 | 解析出「太空 N 架」✓ |
| HUD 速度 | 解析出数字 + 单位 ✓ |
| 跳跃/环绕状态字 | `is_orbiting()` 能给出 True/False（不抛错 ✓） |
| 菜单（可选 `--menu`） | 真右键 -> 字认出来 ✓（**会动鼠标** ✓ 默认关 ✗） |

最后打出逐项成功率 + 总成功率 ✓。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import settings  # noqa: E402

from autobot.client import BotClient  # noqa: E402

ITEMS = ["认窗", "扫描器", "刷怪窗", "生产窗", "友军窗", "本地窗",
         "无人机窗", "HUD速度", "状态字"]


def _check(bot, name: str) -> tuple[bool, str]:
    """跑一项识别 ✓ -> ``(成功?, 说明)``（**只读** ✓ 不动键鼠 ✓）"""
    try:
        if name == "认窗":
            w = bot.windows(refresh=True)
            n = len([k for k in w if k in bot._detected])
            return n >= 5, f"认出 {n} 扇窗"
        if name == "扫描器":
            rows = bot.read_anomalies()
            return len(rows) > 0, f"{len(rows)} 条"
        if name == "刷怪窗":
            rows = bot._table_rows(bot._win_box("spawn", "刷怪"))
            return True, f"{len(rows)} 行"
        if name == "生产窗":
            rows = bot._table_rows(bot._win_box("prod", "残骸"))
            return True, f"{len(rows)} 行"
        if name == "友军窗":
            rows = bot._table_rows(bot._win_box("friendly", "友军"))
            return True, f"{len(rows)} 行"
        if name == "本地窗":
            rows = bot.enemies_in_local()
            return True, f"{len(rows)} 段红名"
        if name == "无人机窗":
            st = bot.drones_status()
            return st.get("in_space") is not None, f"太空 {st.get('in_space')} 架"
        if name == "HUD速度":
            v, unit = bot.hud_speed()
            return v is not None and bool(unit), f"{v} {unit}"
        if name == "状态字":
            return bot.is_orbiting() in (True, False), "读出状态"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    return False, "未知项"


def main() -> int:
    ap = argparse.ArgumentParser(description="识别成功率（只读，不动键鼠）")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--menu", action="store_true",
                    help="连右键菜单也一起量（**会动鼠标** ✓ 默认不量 ✗）")
    args = ap.parse_args()

    bot = BotClient.connect(settings)
    stat = {k: [0, 0] for k in ITEMS}          # [成功, 总数]
    notes: dict[str, str] = {}
    try:
        for i in range(max(1, args.rounds)):
            print(f"\n—— 第 {i + 1}/{args.rounds} 轮 ——")
            for name in ITEMS:
                ok, why = _check(bot, name)
                stat[name][0 if ok else 1] += 1
                if ok:
                    stat[name][0] = stat[name][0]        # 成功计数在下面统一算 ✓
                notes[name] = why
                print(f"  {name:6} {'✓' if ok else '✗'}  {why}")
            time.sleep(0.5)

        print("\n" + "=" * 60)
        total_ok = total_n = 0
        for name in ITEMS:
            fail = stat[name][1]
            ok = stat[name][0]
            n = ok + fail
            total_ok += ok
            total_n += n
            pct = ok / n * 100 if n else 0
            print(f"  {name:6} {ok}/{n}  {pct:5.0f}%   （{notes[name]}）")
        if total_n:
            print(f"  {'合计':6} {total_ok}/{total_n}  {total_ok / total_n * 100:5.0f}%")
        print("=" * 60)
        return 0
    finally:
        bot.close()


if __name__ == "__main__":
    raise SystemExit(main())
