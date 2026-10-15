"""Shift 选段：哪几对行号能用，哪几对不行？

线索
----
· ``单击第2行 + Shift+点第5行`` -> 4 条 ✅（3/3，很稳）
· ``单击第0行 + Shift+点第6行`` -> 1 条 ❌（而且两种移动方式都一样）

所以怀疑是**端点**的问题（首行 / 末行不能当锚点或落点）。
把各种组合都试一遍，找出规律。

（8 行可见时，名单里的"第 0 行"其实对应列表第 1 条 —— 说明列表是**滚动过**的，
上面还压着半行。这可能正是端点出问题的原因。）
"""

from __future__ import annotations

import random
import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import click_row, copy_selection, shift_click_row  # noqa: E402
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
        n = len(rows)
        print(f"可见 {n} 行")
        if n < 6:
            print("行太少，跑不了")
            return 1
        print()

        pairs = [(2, 5), (0, 3), (1, 4), (2, n - 1), (0, n - 1), (1, n - 1),
                 (3, n - 1), (2, n - 2), (0, n - 2)]
        print(f"  {'组合':<14} {'选中':>4}  期望  结果")
        print("  " + "-" * 52)
        for a, b in pairs:
            if a >= n or b >= n or a >= b:
                continue
            click_row(client, km, rows[a], rng=rng)
            shift_click_row(client, km, rows[b], rng=rng)
            got = copy_selection(km, rng=rng)
            count = len(got) if got else 0
            expect = b - a + 1
            mark = "✅" if count == expect else "❌"
            print(f"  第{a}行+Shift第{b}行   {count:>4}  {expect:>4}  {mark}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
