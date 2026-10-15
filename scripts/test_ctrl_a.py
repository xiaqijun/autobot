"""``Ctrl+A`` 到底该怎么发才稳？

现象
----
``keep_and_clear.py`` 里读到的是 **1 条**（而不是 35 条）——
说明 ``Ctrl+A`` 没生效，``Ctrl+C`` 只复制了刚点的那一行。

而早先 ``test_clipboard.py`` 用同样的写法成功读到 35 条。所以它是**不稳定**的。

猜想
----
和刚发现的鼠标时序铁律是同一类问题：``AUTO_10MS`` 模式下修饰键会
**自动弹起**，游戏可能在 "a" 的按下/抬起之间没看到 Ctrl 一直按着。

所以试四种发法，每种连测 3 次，数复制出几条：

V1  ``hotkey('a', modifiers=LCTRL)``               —— 现在用的
V2  ``keyboard(MANUAL, LCTRL, ['a'])`` 然后分步松开 —— 修饰键**全程按住**
V3  ``modifier_down`` + ``keyboard(MANUAL, LCTRL, ['a'])`` + ``modifier_up``
V4  ``press('a', modifiers=LCTRL, mode=MANUAL, hold=...)`` —— 按住一小会儿
"""

from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.clipboard import read_text, write_text  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier, Mode  # noqa: E402
from autobot.roster import click_row, copy_selection  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"
LCTRL = Modifier.LCTRL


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

    with input_focus(client.hwnd):
        time.sleep(0.9)
        win = finder.find_best(grab_frame(client), "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(grab_frame(client), win)
        print(f"可见 {len(rows)} 行")

        def v1() -> None:
            km.hotkey("a", modifiers=LCTRL)
            time.sleep(0.4)
            km.hotkey("c", modifiers=LCTRL)
            time.sleep(0.9)

        def v2() -> None:
            # 修饰键和 'a' 同一条报文下发，然后**分步**松开：
            # 先抬 'a'（Ctrl 还按着），再抬 Ctrl
            km.keyboard(Mode.MANUAL, LCTRL, ["a"])
            time.sleep(0.18)
            km.keyboard(Mode.MANUAL, LCTRL, [])       # 抬 'a'，Ctrl 仍按住
            time.sleep(0.18)
            km.keyboard(Mode.MANUAL, 0, [])           # 抬 Ctrl
            time.sleep(0.35)
            km.hotkey("c", modifiers=LCTRL)
            time.sleep(0.9)

        def v3() -> None:
            km.modifier_down(LCTRL)
            time.sleep(0.12)
            km.keyboard(Mode.MANUAL, LCTRL, ["a"])
            time.sleep(0.18)
            km.keyboard(Mode.MANUAL, LCTRL, [])
            time.sleep(0.12)
            km.modifier_up()
            time.sleep(0.35)
            km.hotkey("c", modifiers=LCTRL)
            time.sleep(0.9)

        def v4() -> None:
            km.press("a", modifiers=LCTRL, mode=Mode.MANUAL, hold=0.15)
            time.sleep(0.35)
            km.hotkey("c", modifiers=LCTRL)
            time.sleep(0.9)

        variants = [("V1 hotkey(AUTO)", v1), ("V2 MANUAL 分步松开", v2),
                    ("V3 modifier_down + 分步", v3), ("V4 press(hold=0.15)", v4)]

        print()
        print("=" * 78)
        print("每种发法连测 3 次 —— 看复制出几条")
        print("=" * 78)
        results: dict[str, list[int]] = {}
        for name, action in variants:
            counts: list[int] = []
            for trial in range(3):
                click_row(client, km, rows[1])      # 每次先给列表焦点
                write_text("=== x ===")
                action()
                got = read_text()
                if got == "=== x ===":
                    counts.append(0)                # 没复制到
                else:
                    counts.append(len([ln for ln in got.splitlines() if ln.strip()]))
                time.sleep(0.4)
            results[name] = counts
            best = max(counts)
            mark = "✅" if best > 5 else ("⚠️" if best > 1 else "❌")
            print(f"  {name:<28} {counts}  {mark} 最多 {best} 条")

        print()
        print("=" * 78)
        print("结论")
        print("=" * 78)
        winners = [n for n, c in results.items() if max(c) > 5]
        if winners:
            print(f"  ✅ 能用：{'、'.join(winners)}")
            print("     实际列表行数约 35，>5 就说明「全选」真的发生了")
        else:
            print("  ❌ 四种都不行 —— Ctrl+A 这条路有问题，得换思路")
            print("     （比如改用 Shift 选整页再复制，一样能拿到全量内容）")

        print()
        print("  各次明细：")
        for name, counts in results.items():
            print(f"    {name:<28} {counts}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
