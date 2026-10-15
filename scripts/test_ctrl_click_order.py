"""按**正确时序**重测 Ctrl+单击 —— 之前判它"替换"可能是测错了。

之前的坑
--------
早先测 Ctrl+单击时用的时序是::

    modifier_down(Ctrl)  ->  移动鼠标  ->  单击        ❌

而后来才量出**时序铁律**：**先移动 -> 再按修饰键 -> 最后点击**。
按住修饰键之后再移动鼠标，这次点击就不再算"修饰键+单击"了::

    移动 -> Shift -> 单击     4 条 ✅
    Shift -> 移动 -> 单击     1 条 ❌

**所有判定 Ctrl 失败的实验都踩了这个坑。** 所以"Ctrl+单击 = 替换"这个结论
很可能是错的 —— 而那正是"选区永远只有一段"的依据。

如果 Ctrl+单击其实是**切换**（加/减），那"一次保留好几种"根本不需要
「清除结果」分趟清，直接一个个 Ctrl+点出来就行。

测四件事
--------
A  单击第2行 -> Ctrl+点第5行（正确时序）     期望 2 条
B  再 Ctrl+点第8行                          期望 3 条
C  再 Ctrl+点第8行（同一个）                期望 2 条（说明能取消）
D  单击第2行 -> Shift+点第5行 -> Ctrl+点第9行  期望 4 条（2~5 加 9）
"""

from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.roster import click_row, copy_selection  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"
LCTRL = Modifier.LCTRL
LSHIFT = Modifier.LSHIFT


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
        if len(rows) < 4:
            print("可见行太少（窗口太小了）")
            return 1
        # 窗口大小会变，行号自适应：拿"第一个、第二个、第三个、第四个"来测
        n = len(rows)
        I0, I1, I2, I3 = 0, 1, min(2, n - 1), min(3, n - 1)

        def mod_click(index: int, mod: int) -> None:
            """**先移动 -> 再按修饰键 -> 最后点击**（时序铁律）。"""
            km.move_to(*client.to_screen(*rows[index].center))
            time.sleep(0.2)
            km.modifier_down(mod)
            try:
                time.sleep(0.25)
                km.click()
                time.sleep(0.25)
            finally:
                km.modifier_up()
            time.sleep(0.45)

        def ctrl_click(index: int) -> None:
            mod_click(index, LCTRL)

        def shift_click(index: int) -> None:
            mod_click(index, LSHIFT)

        def plain(index: int) -> None:
            click_row(client, km, rows[index])

        def show(label: str, expect: int) -> int | None:
            got = copy_selection(km)
            if got is None:
                print(f"  {label:<44} 复制没生效（试了 4 次）")
                return None
            ids = [e.ident for e in got]
            mark = "✅" if len(got) == expect else "❌"
            print(f"  {label:<44} {len(got)} 条 {mark} 期望 {expect}   {' '.join(ids[:8])}")
            return len(got)

        print()
        print("=" * 78)
        print("A  单击第2行 -> Ctrl+点第5行（**正确时序**）")
        print("=" * 78)
        plain(I0)
        ctrl_click(I1)
        a = show("单击第0行 + Ctrl+点第1行", 2)

        print()
        print("=" * 78)
        print("B  再 Ctrl+点第8行 —— 能不能继续加？")
        print("=" * 78)
        ctrl_click(I2)
        b = show("再 Ctrl+点第2行", 3)

        print()
        print("=" * 78)
        print("C  再 Ctrl+点第8行（同一个）—— 能不能取消？")
        print("=" * 78)
        ctrl_click(I2)
        c = show("再 Ctrl+点第2行（同一个）", 2)

        print()
        print("=" * 78)
        print("D  单击第2行 -> Shift+点第5行 -> Ctrl+点第9行")
        print("=" * 78)
        plain(I0)
        shift_click(I1)
        ctrl_click(I3)
        d = show("单击0 + Shift+点1 + Ctrl+点3", n if n < 4 else 3)

        print()
        print("=" * 78)
        print("结论")
        print("=" * 78)
        print(f"  A 加一个:      {a} 条（期望 2）")
        print(f"  B 再加一个:    {b} 条（期望 3）")
        print(f"  C 取消同一个:  {c} 条（期望 2）")
        print(f"  D 一段+一个点: {d} 条（期望 4 = 第2~5行 + 第9行）")
        print()
        if a == 2 and b == 3:
            print("  ✅ **Ctrl+单击是「加进去」的！** 之前判它「替换」是测试方法错了 ——")
            print("     那几次全都违反了时序铁律（先按 Ctrl 再移动）。")
            print("     -> 多选不只有一段：可以任意 Ctrl+点出来，")
            print("        不需要「清除结果」分趟清。")
            if c == 2:
                print("     -> 而且能取消（再点一次就减掉）")
        elif a == 2:
            print("  ⚠️ Ctrl+单击能加，但再加不稳定")
        else:
            print("  ❌ 按正确时序测，Ctrl+单击**仍然是替换** —— 那就是游戏的行为，")
            print("     多选确实只有一段。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
