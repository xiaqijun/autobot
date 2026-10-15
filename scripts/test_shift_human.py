"""Shift 选段还稳不稳？（换成拟人移动之后）

背景
----
拟人化之后 ``page_entries``（单击第 0 行 + Shift+单击最后一行）只读到 **1 条**
（应该 7 条）。所以对比两套移动方式：

  · **拟人**：``human_move_to`` + 落点抖动 + 随机停顿
  · **机械**：``km.move_to`` 闭环直线 + 固定 sleep（改拟人之前用的那套）

每组连测 3 次，看选中几条。
"""

from __future__ import annotations

import random
import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.roster import click_row, copy_selection, shift_click_row  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"


def ids_of(got) -> str:
    return " ".join(e.ident for e in (got or []))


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
        print(f"可见 {len(rows)} 行   期望每轮选中 {len(rows)} 条")

        print()
        print("=" * 70)
        print("拟人移动（human_move_to + 落点抖动 + 随机停顿）")
        print("=" * 70)
        for trial in range(3):
            click_row(client, km, rows[0], rng=rng)
            shift_click_row(client, km, rows[-1], rng=rng)
            got = copy_selection(km, rng=rng)
            print(f"  第{trial + 1}次 -> {len(got) if got else 0:>2} 条   {ids_of(got)}")

        print()
        print("=" * 70)
        print("机械移动（km.move_to 闭环直线 + 固定 sleep）—— 改拟人之前那套")
        print("=" * 70)
        for trial in range(3):
            km.move_to(*client.to_screen(*rows[0].center))
            time.sleep(0.15)
            km.click()
            time.sleep(0.4)
            km.move_to(*client.to_screen(*rows[-1].center))
            time.sleep(0.2)
            km.modifier_down(Modifier.LSHIFT)
            time.sleep(0.25)
            km.click()
            time.sleep(0.25)
            km.modifier_up()
            time.sleep(0.45)
            got = copy_selection(km, rng=rng)
            print(f"  第{trial + 1}次 -> {len(got) if got else 0:>2} 条   {ids_of(got)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
