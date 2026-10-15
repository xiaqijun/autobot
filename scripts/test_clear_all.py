"""实测：``Ctrl+A`` 全选之后，怎么把选区**打散**。

为什么必须搞清楚
----------------
v3 流程靠 ``Ctrl+A`` + 复制一次拿到全量名单 —— 这步是基石。但实测发现：
**全选之后"单击第 0 行"不会把选区替换成一条**，选区一直是 35 条，
``reset_selection``（单击 + Ctrl+单击）连试 3 次都清不掉，整个流程当场卡死。

最可能的原因是**拖拽语义**：在多数列表控件里，单击一条**已经选中**的行会
*保留*整个多选（不然没法拖着一堆东西走）。而全选状态下**每一行都是选中的** ——
于是"单击替换"永远不生效。

候选办法（本脚本逐个测）
------------------------
1. 按一下 ``Down``/``Up`` —— 键盘走位是**替换**语义，应该能把选区收成一条
2. 再按一次 ``Ctrl+A`` —— 有些控件里它是"全选/取消全选"开关
3. 点列表底部的空白处 / 点列头

只读不改，最后会尽量清干净。

用法::

    uv run python scripts/test_clear_all.py
"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from autobot.actions import grab_frame, scroll_list  # noqa: E402
from autobot.human import human_key, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.roster import click_row, copy_selection, ctrl_click_row  # noqa: E402
from autobot.scanner import ScanRow  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = Path(__file__).resolve().parent.parent / "ui_profiles"

ROW_H = 20
ROW0_MID = 95
COL_X1, COL_X2 = 100, 380


def row_at(win, i: int) -> ScanRow:
    mid = win.y + ROW0_MID + i * ROW_H
    return ScanRow(index=i, top=mid - 6, bottom=mid + 6,
                   x1=win.x + COL_X1, x2=win.x + COL_X2)


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    km = JDKeyDevice()
    rng = random.Random()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        win = finder.find_best(grab_frame(client), "scanner")
        if win is None:
            print("找不到扫描器窗口")
            return 1
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   锚点分 {win.score:.3f}")
        print(f"  第 0 行 y={win.y + ROW0_MID}  点空白的候选 y="
              f"{win.y + ROW0_MID + 9 * ROW_H + 20} 和 {win.y + ROW0_MID - 30}")

        def ask(tag: str) -> list:
            got = copy_selection(km, attempts=2, rng=rng) or []
            n = len(got)
            head = f"{n} 条"
            if n:
                head += f"  {got[0].ident} … {got[-1].ident}"
            print(f"  {tag:<34} {head}")
            return got

        # 先滚到顶，把状态弄成一个已知的样子
        scroll_list(client, km, win, 200, rng=rng)
        scroll_list(client, km, win, 200, rng=rng)
        human_pause(rng, (0.4, 0.8))

        print()
        print("=" * 78)
        print("准备：让列表处于「全选」状态")
        print("=" * 78)
        human_key(km, "a", Modifier.LCTRL, rng=rng)
        human_pause(rng, (0.3, 0.6))
        all_sel = ask("Ctrl+A 之后")

        print()
        print("=" * 78)
        print("办法 1：按一下 Down（键盘走位 = 替换语义？）")
        print("=" * 78)
        human_key(km, "downarrow", rng=rng)
        human_pause(rng, (0.35, 0.6))
        after_down = ask("按 1 下 Down")

        print()
        print("=" * 78)
        print("办法 2：再按一次 Ctrl+A（全选/取消 开关？）")
        print("=" * 78)
        human_key(km, "a", Modifier.LCTRL, rng=rng)
        human_pause(rng, (0.35, 0.6))
        after_twice = ask("再按 1 下 Ctrl+A")

        print()
        print("=" * 78)
        print("办法 3：点列表底部空白 / 列头那一带")
        print("=" * 78)
        below = ScanRow(index=99, top=win.y + ROW0_MID + 10 * ROW_H,
                        bottom=win.y + ROW0_MID + 12 * ROW_H,
                        x1=win.x + COL_X1, x2=win.x + COL_X2)
        click_row(client, km, below, rng=rng)
        human_pause(rng, (0.35, 0.6))
        after_below = ask("点列表底部空白处")

        header = ScanRow(index=-1, top=win.y + ROW0_MID - 24,
                         bottom=win.y + ROW0_MID - 12,
                         x1=win.x + COL_X1, x2=win.x + COL_X2)
        click_row(client, km, header, rng=rng)
        human_pause(rng, (0.35, 0.6))
        after_header = ask("点列头那一带")

        print()
        print("=" * 78)
        print("结论")
        print("=" * 78)
        print(f"  Ctrl+A 全选            : {len(all_sel)} 条")
        print(f"  1. Down 打散           : {'✅ 变成 ' + str(len(after_down)) + ' 条' if len(after_down) == 1 else '❌ 还是 ' + str(len(after_down)) + ' 条'}")
        print(f"  2. Ctrl+A 再按一次     : {'✅ 变成 ' + str(len(after_twice)) + ' 条' if len(after_twice) != len(all_sel) else '❌ 没变'}")
        print(f"  3. 点底部空白          : {'✅ ' + str(len(after_below)) + ' 条' if len(after_below) != len(all_sel) else '❌ 没变'}")
        print(f"     点列头              : {'✅ ' + str(len(after_header)) + ' 条' if len(after_header) != len(all_sel) else '❌ 没变'}")

        print()
        print("收尾：把选区清掉")
        if after_down and len(after_down) == 1:
            print("  （按 Down 那步已经收敛成一条，单击 + Ctrl+单击 应该能清掉）")
        human_key(km, "downarrow", rng=rng)
        human_pause(rng, (0.2, 0.4))
        click_row(client, km, row_at(win, 0), rng=rng)
        human_pause(rng, (0.25, 0.5))
        ctrl_click_row(client, km, row_at(win, 0), rng=rng)
        human_pause(rng, (0.3, 0.5))
        left = copy_selection(km, attempts=2, rng=rng) or []
        print(f"  收尾后还剩 {len(left)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
