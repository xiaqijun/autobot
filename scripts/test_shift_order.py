"""确定 Shift 选段的正确时序，并用它一次问出整页内容。

从两次对比得出的猜想
--------------------
====  ================================  ======
序    动作                              结果
====  ================================  ======
好    **先移到位置** -> Shift -> 单击     4 条 ✅
坏    Shift -> **移动** -> 单击           1 条 ❌
====  ================================  ======

也就是：**"移动"必须在"按住修饰键"之前**。
（大概是游戏把"按住 Shift 时的鼠标移动"当成另一种手势了。）

这个脚本把正确时序固定下来，并测三件事：

1. 按正确时序，Shift+单击是不是**稳定**选出一段（多试几次，看会不会飘）
2. 在已有段的基础上，再来一段是**加**还是**替换**
3. "定位到第 0 行单击 + 移到末行 Shift+单击 + 复制" 能不能**一次问出整页**
"""

from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.clipboard import read_text, write_text  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"
SENTINEL = "=== SENTINEL ==="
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
        if len(rows) < 8:
            print("可见行太少")
            return 1

        def spot(i: int) -> tuple[int, int]:
            return client.to_screen(*rows[i].center)

        def plain(i: int) -> None:
            """单击。**先移动，不带任何修饰键。**"""
            km.move_to(*spot(i))
            time.sleep(0.15)
            km.click()
            time.sleep(0.4)

        def shift_click(i: int) -> None:
            """Shift+单击。**先移到位置，再按 Shift，最后点。**"""
            km.move_to(*spot(i))        # ① 先到位
            time.sleep(0.2)
            km.modifier_down(LSHIFT)    # ② 再按 Shift（此后不再移动）
            time.sleep(0.25)
            km.click()                  # ③ 点
            time.sleep(0.25)
            km.modifier_up()
            time.sleep(0.4)

        def copied(attempts: int = 4) -> list[str] | None:
            for _ in range(attempts):
                write_text(SENTINEL)
                km.hotkey("c", modifiers=LCTRL)
                time.sleep(0.85)
                got = read_text()
                if got != SENTINEL:
                    return [ln for ln in got.splitlines() if ln.strip()]
                time.sleep(0.45)
            return None

        def ids(got: list[str] | None) -> list[str]:
            return [] if got is None else [ln.split("\t")[0].strip() for ln in got]

        R = len(rows) - 1

        print()
        print("=" * 78)
        print("① 正确时序下，Shift+单击稳定吗？（连测 3 次）")
        print("=" * 78)
        for trial in range(3):
            plain(2)
            shift_click(5)
            got = copied()
            n = len(got) if got else 0
            mark = "✅" if n == 4 else "❌"
            print(f"  第 {trial + 1} 次：单击第2行 + Shift+单击第5行 -> {n} 条 {mark}  {ids(got)}"
                  f"   （期望 4 = 第2~5行）")

        print()
        print("=" * 78)
        print("② 已有段的基础上再来一段：加还是替换？")
        print("=" * 78)
        plain(2)
        shift_click(5)
        got_a = copied()
        na = len(got_a) if got_a else 0
        print(f"  第一段 第2~5行                          {na} 条  {ids(got_a)}")
        shift_click(11)
        got_b = copied()
        nb = len(got_b) if got_b else 0
        print(f"  再来 第5~11行（Shift+单击第11行）        {nb} 条  {ids(got_b)}")
        if nb > na:
            print(f"  -> ✅ **能加**（{na} -> {nb}），几段可以分别选、一次清掉其他的")
        elif nb:
            print(f"  -> ❌ 替换了（{na} -> {nb}），一次只能有一段")

        print()
        print("=" * 78)
        print("③ 一次问出整页：单击第0行 + 移到末行 Shift+单击 + 复制")
        print("=" * 78)
        plain(0)
        shift_click(R)
        got_page = copied()
        page_ids = ids(got_page)
        print(f"  第0行 + Shift+第{R}行 -> {len(page_ids)} 条（可见 {len(rows)} 行）")
        for i, pid in enumerate(page_ids[:16]):
            print(f"      {i:>2}  {pid}")
        page_ok = len(page_ids) == len(rows)
        print(f"  -> {'✅ 正好等于可见行数，整页一次问出来' if page_ok else f'⚠️ {len(page_ids)} 条 ≠ {len(rows)} 行'}")
        if page_ids and len(page_ids) < len(rows):
            print(f"     差的 {len(rows) - len(page_ids)} 行可能是第0行被标题裁掉了/最后一行没算进去")

        print()
        print("=" * 78)
        print("④ 页偏移（相对完整名单）")
        print("=" * 78)
        write_text(SENTINEL)
        km.hotkey("a", modifiers=LCTRL)
        time.sleep(0.45)
        km.hotkey("c", modifiers=LCTRL)
        time.sleep(1.0)
        raw = read_text()
        full = [ln for ln in raw.splitlines() if ln.strip()] if raw != SENTINEL else []
        print(f"  完整名单 {len(full)} 条")
        full_ids = ids(full)
        if full and page_ids:
            if page_ids[0] in full_ids:
                where = full_ids.index(page_ids[0])
                ok = all(
                    i + where < len(full_ids) and full_ids[i + where] == pid
                    for i, pid in enumerate(page_ids)
                )
                print(f"  当前页第一条 = 完整名单第 {where} 条")
                print(f"  整页逐个核对: {'✅ 完全对上' if ok else '❌ 有错位'}")
                print(f"  -> 「屏幕第 i 行 == 完整名单第 {where}+i 条」")
            else:
                print("  ⚠️ 页面第一条不在完整名单里")

        print()
        print("=" * 78)
        print("最终流程（时序已经定下来了）")
        print("=" * 78)
        print("  1 读全量   Ctrl+A -> Ctrl+C                          （读会改选区，所以放最前）")
        print("  2 定位页   移到第0行单击 -> 移到末行 -> Shift -> 单击 -> Ctrl+C")
        print("  3 选目标   移到段首单击 -> 移到段末 -> Shift -> 单击")
        print("  4 收尾     右键 -> 清除其他结果")
        print()
        print("  修饰键铁律：**先移动，再按修饰键，最后点击**")
        return 0


if __name__ == "__main__":
    sys.exit(main())
