"""逐行核对：切出来的每一行，单独点它选中了谁？

用途
----
换了"按绿色分隔线"切行之后，Shift 选段只选中 1 条（最后一行）。
两种移动方式（拟人和机械）结果一模一样 -> **问题不在移动，在行几何**。

所以逐行单击、逐个复制，看：
  · 每一行到底对不对得上
  · 有没有哪一行其实是表头/底栏（点了没反应）
"""

from __future__ import annotations

import random
import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import click_row, copy_selection  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"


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
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(grab_frame(client), win)
        print(f"窗口 ({win.x},{win.y}) {win.w}x{win.h}   切出 {len(rows)} 行")
        print()

        # 先读全量，作为对照
        from autobot.roster import read_all
        full = read_all(client, km, rows, rng=rng)
        print(f"完整名单 {len(full) if full else 0} 条:")
        for i, e in enumerate(full or []):
            print(f"  {i:>2}  {e.ident:<9} {e.name}")
        print()

        print("逐行单击 -> 看选中了谁")
        print("-" * 66)
        for row in rows:
            click_row(client, km, row, rng=rng)
            got = copy_selection(km, rng=rng)
            if not got:
                print(f"  第 {row.index:>2} 行 (y {row.top}~{row.bottom}) -> 没复制到/"
                      f"没选中任何东西")
                continue
            if len(got) == 1:
                print(f"  第 {row.index:>2} 行 (y {row.top}~{row.bottom}) -> "
                      f"{got[0].ident}  {got[0].name}")
            else:
                print(f"  第 {row.index:>2} 行 (y {row.top}~{row.bottom}) -> "
                      f"⚠️ 复制出 {len(got)} 条（应该 1 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
