"""实弹校验「跃迁菜单」这条路 ✓ —— **只开菜单，不跃迁** ✗

    uv run python scripts/check_warp_menu.py            # 只看计划（不动鼠标 ✓）
    uv run python scripts/check_warp_menu.py --go       # 真做（鼠标会自己动 ✓）

用户 2026-10-20："修好了嘛" —— 离线只能证明"悬停点算对了"✓，
真正没验的是**子菜单到底开不开** ✗（那要游戏在场 ✓）。这个脚本就干这一件事：

    切游戏到前台 -> 读异常点 -> 单击一行（只是选中 ✓）-> 右键
    -> :meth:`~autobot.client.BotClient.click_menu_text` **dry_run** ✓
       （会照常悬停「跃迁至 ▶」✓ 子菜单开了就会被读到 ✓，但**最后不点** ✗）
    -> 点空白收掉菜单 ✓

**为什么不干脆真跃迁**：验的是"菜单这条路通不通"✓，
真跃迁会把船拉走 ✗、还得等落地 ✗、而且落地后要放无人机/锁定 ✗ ——
那是 `rat` flow 的事 ✓。这条校验 10 秒内结束 ✓，船一动不动 ✓。

判据（日志里三行连起来就是好的 ✓）::

    直项里没有 —— **悬停**带 ▶ 的那一项，等子菜单 ✓
    【演练】（530, 246）会点：'50km内' ✓ —— 没真点 ✗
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
from autobot.human import human_pause  # noqa: E402
from autobot.scanner import ScanRow  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="跃迁菜单实弹校验（不跃迁 ✓）")
    ap.add_argument("--go", action="store_true",
                    help="真做：切前台 + 点行 + 右键 + 悬停（**最后那一下不点** ✗）")
    ap.add_argument("--from", dest="src", default="scanner",
                    choices=["scanner", "warpwin"],
                    help="从哪扇窗拿一行：scanner=扫描器里的异常点 ✓（默认 ✓）；"
                         "warpwin=跃迁窗里的建筑 ✓（跑路那条 ✓）")
    ap.add_argument("--pick", default=None,
                    choices=["warp_default", "warp_0m", "align", "orbit"],
                    help="要点哪一项（默认跟 --from 走：scanner -> 50km ✓ / warpwin -> 0m ✓；"
                         "align=「朝向该处」✓ 跑路的第一步 ✓）")
    ap.add_argument("--repeat", type=int, default=1,
                    help="同一行重复开几次菜单 ✓（>=2 就能看出「记住位置」省了多少 ✓）")
    args = ap.parse_args()

    want = float(getattr(settings, "默认跃迁距离_km", 50.0))
    pick = args.pick or ("warp_0m" if args.src == "warpwin" else "warp_default")
    print(f"pick = {pick}   默认跃迁距离 = {want} km")
    bot = BotClient.connect(settings)
    try:
        if args.src == "warpwin":
            box = bot._win_box("warpwin", "跃迁窗口")
            trows = bot._table_rows(box)
            print(f"跃迁窗读到 {len(trows)} 行")
            if not trows:
                print("跃迁窗是空的 ✗")
                return 2
            b0 = trows[0]["框"]
            row = ScanRow(index=0, top=(b0[1] + b0[3]) // 2 - 6,
                          bottom=(b0[1] + b0[3]) // 2 + 6, x1=b0[0], x2=b0[2])
            print(f"拿第一条：{trows[0]['距离']} {trows[0]['文本'][:24]}")
        else:
            rows = bot.read_anomalies()
            print(f"读到 {len(rows)} 条异常点")
            if not rows:
                print("没有异常点 ✗ —— 先在扫描器里刷出点来 ✓")
                return 2
            row = bot.row_box(rows[0])          # OCR 条目 -> **可点的行框** ✓
            print(f"拿第一条：{rows[0].get('名字', '?')} {rows[0].get('ID', '')} "
                  f"{rows[0].get('距离', '')}")
        print(f"    框 = ({row.x1}, {row.top}, {row.x2}, {row.bottom})  "
              f"中心 {(row.x1 + row.x2) // 2}, {(row.top + row.bottom) // 2}")

        if not args.go:
            print("\n（只看计划 ✓ 没动鼠标 ✗）加 --go 才真做 ✓")
            return 0

        print("\n3 秒后切到游戏（别动鼠标键盘 ✓）…")
        time.sleep(3)
        bot.release_all()
        bot.close_menu_safe()
        human_pause(bot.rng, (0.2, 0.4))

        with bot.focus():
            time.sleep(0.35)
            cx = (row.x1 + row.x2) // 2
            cy = (row.top + row.bottom) // 2
            from autobot.roster import click_row  # noqa: E402  局部导入 ✓
            from autobot.window import is_clickable  # noqa: E402

            if not is_clickable(bot.client, cx, cy):
                print("那一行点不到（被别的窗口挡了？）✗ —— 不点 ✗")
                return 3
            print(f"单击那一行（{cx}, {cy}）—— 只是选中 ✓")
            click_row(bot.client, bot.km(), row, rng=bot.rng)
            human_pause(bot.rng, (0.25, 0.5))
            ok = False
            times: list[float] = []
            for i in range(max(1, args.repeat)):
                print(f"\n—— 第 {i + 1}/{args.repeat} 次 ——")
                print("右键 -> 开菜单 ✓")
                bot._right_click_at(cx, cy)
                t0 = time.monotonic()
                ok = bot.click_menu_text(x=cx, y=cy, pick=pick, dry_run=True,
                                         timeout=22.0)
                times.append(time.monotonic() - t0)
                print(f"（这一次花了 {times[-1]:.1f} 秒）")
                bot.close_menu_safe()
                time.sleep(0.4)
        print("\n" + "=" * 60)
        print(f"结果：{'✓ 菜单这条路通了（认到距离项 ✓，没真点 ✗）' if ok else '✗ 还是没认到 —— 看上面的诊断存图 ✓'}")
        if times:
            if len(times) > 1:
                print("耗时：" + " / ".join(f"{t:.1f}s" for t in times)
                      + "   （第一次要认菜单 ✓；之后按记住的位置直接悬停 ✓ 只读子菜单 ✓）")
            else:
                print(f"耗时：{times[0]:.1f}s")
        print("=" * 60)
        bot.close_menu_safe()
        print("菜单已收掉 ✓（_menu_shot_* 诊断图在 ui_profiles/yolo/ 里 ✓）")
        return 0 if ok else 1
    finally:
        bot.close()


if __name__ == "__main__":
    raise SystemExit(main())
