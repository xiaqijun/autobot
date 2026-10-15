"""实测扫描器列表的**基础操作**，判断流程该按哪种方式重写。

要回答两个问题
--------------
1. **地基还牢吗**：``单击一行 + 复制`` 到底复制"这一条"还是"整个列表"？
   最近一次实测里，单击第 0 行复制回来的是 **35 条 = 整个列表**。
   如果这是真的，那么"逐页点三下读一屏"的整套逻辑（连同它的行号映射）
   **全都不成立** —— 之前那些"这一页 34 条 / 下一页 4 条"的乱象也就解释得通了。

2. **能不能改成键盘驱动**：列表认不认方向键。
   认的话，鼠标只需在开头点一下，剩下全靠 Down/Up/PageDown ——
   既不会有"乱点"，也不用切行、不用标定滚轮。

.. important::
   本脚本**刻意不依赖** ``find_scan_rows``。认行策略本身是要被检验的对象，
   拿它去验证别的东西会把两件事混在一起 —— 实测就撞上了：画面完全正常
   （锚点 1.000），却只切出 1 行，实验连门都进不去。

   所以这里按**窗口里的固定坐标**点行：第 0 行 = 窗口顶 + 93px，行高 20px
   （从 446x424 的扫描器窗口上量出来的）。

本脚本只**读**不改，最后清空选区。

用法::

    uv run python scripts/test_arrow_nav.py
"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from autobot.actions import grab_frame  # noqa: E402
from autobot.human import human_key, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.roster import click_row, copy_selection, ctrl_click_row  # noqa: E402
from autobot.scanner import ScanRow  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = Path(__file__).resolve().parent.parent / "ui_profiles"

ROW_H = 20
LIST_TOP = 93
NAME_X = 200


def row_at(win, index: int) -> ScanRow:
    """按窗口坐标造一个行对象（**不依赖认行**）。"""
    top = win.y + LIST_TOP + index * ROW_H
    return ScanRow(index=index, top=top, bottom=top + ROW_H,
                   x1=win.x + 60, x2=win.x + win.w - 60)


def describe(entries) -> str:
    if not entries:
        return "（空）"
    if len(entries) == 1:
        return f"1 条   {entries[0].ident:<10} {entries[0].name}"
    return f"{len(entries)} 条   {entries[0].ident} … {entries[-1].ident}"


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
        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("按锚点找不到扫描器窗口 —— 先确认它在屏幕上开着")
            return 1
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   锚点分 {win.score:.3f}")
        print(f"  第0行 y={win.y + LIST_TOP}   行高 {ROW_H}   名字列 x={win.x + NAME_X}")

        def click(index: int, *, ctrl: bool = False) -> None:
            """点第 index 行。时序铁律：**先移动 → 再按修饰键 → 最后点击**。"""
            row = row_at(win, index)
            if ctrl:
                ctrl_click_row(client, km, row, rng=rng)
            else:
                click_row(client, km, row, rng=rng)
            human_pause(rng, (0.25, 0.5))

        def ask(tag: str) -> list:
            got = copy_selection(km, attempts=2, rng=rng) or []
            print(f"  {tag:<30} {describe(got)}")
            return got

        # ---------- 0. 先把选区清空（已知状态才有意义） ----------
        print()
        print("先把选区清空：单击第 0 行（替换）→ Ctrl+单击它（反选掉）")
        click(0)
        click(0, ctrl=True)
        empty = ask("清空后复制看看")

        # ---------- 1. 地基：单击一行 = 只选这一条 ----------
        print()
        print("=" * 76)
        print("问题 1：单击一行 + 复制，复制的是「这一条」还是「整个列表」？")
        print("=" * 76)
        got0 = ask("单击第 0 行")
        click(3)
        got3 = ask("单击第 3 行")
        click(6)
        got6 = ask("单击第 6 行")

        single_ok = all(len(g) == 1 for g in (got0, got3, got6))
        distinct = len({g[0].ident for g in (got0, got3, got6) if g}) == 3
        print()
        if single_ok:
            print("  ✅ 每次都是 1 条 —— 地基是牢的（单击=替换语义正常）")
        else:
            print("  ❌ 单击一行复制回来的是多条 —— **地基不牢**")
            print("     → 「逐页点三下读一屏」和它的行号映射全都不成立")
        if single_ok:
            print(f"  {'✅' if distinct else '❌'} 三个位置读到 {'不同' if distinct else '相同'}的行")

        # ---------- 2. 方向键 ----------
        print()
        print("=" * 76)
        print("问题 2：列表认不认方向键？")
        print("=" * 76)
        human_pause(rng, (0.3, 0.6))
        click(0)
        base = ask("单击第 0 行（锚点）")

        human_pause(rng, (0.3, 0.6))
        human_key(km, "downarrow", rng=rng)
        time.sleep(rng.uniform(0.25, 0.45))
        d1 = ask("按 1 下 Down")

        human_pause(rng, (0.3, 0.6))
        for _ in range(3):
            human_key(km, "downarrow", rng=rng)
            time.sleep(rng.uniform(0.10, 0.18))
        d4 = ask("再按 3 下 Down")

        human_pause(rng, (0.3, 0.6))
        human_key(km, "uparrow", rng=rng)
        time.sleep(rng.uniform(0.25, 0.45))
        up1 = ask("按 1 下 Up")

        human_pause(rng, (0.3, 0.6))
        click(0)
        human_pause(rng, (0.2, 0.4))
        for _ in range(3):
            human_key(km, "downarrow", modifiers=Modifier.LSHIFT, rng=rng)
            time.sleep(rng.uniform(0.10, 0.18))
        shift3 = ask("单击0行 + 3×Shift+Down")

        human_pause(rng, (0.3, 0.6))
        human_key(km, "pagedown", rng=rng)
        time.sleep(rng.uniform(0.3, 0.5))
        pg = ask("按 1 下 PageDown")

        # ---------- 3. 全量名单 ----------
        print()
        print("=" * 76)
        print("顺带：Ctrl+A + 复制 = 整个列表（真·全量）")
        print("=" * 76)
        human_pause(rng, (0.2, 0.4))
        human_key(km, "a", Modifier.LCTRL, rng=rng)
        time.sleep(rng.uniform(0.25, 0.45))
        every = ask("Ctrl+A + 复制")
        names: dict[str, int] = {}
        for e in every:
            names[e.name] = names.get(e.name, 0) + 1
        for name, n in sorted(names.items(), key=lambda kv: -kv[1]):
            print(f"      {n:>2}×  {name}")

        # ---------- 结论 ----------
        idents = [g[0].ident for g in (base, d1, d4, up1) if g]
        moved = len(idents) >= 2 and d1 and base and d1[0].ident != base[0].ident
        print()
        print("=" * 76)
        print("结论")
        print("=" * 76)
        print(f"  单击一行 = 只选这一条 : {'✅' if single_ok else '❌ 复制回来的是多条'}")
        print(f"  Down 能移动选区      : {'✅' if moved else '❌ 不能'}")
        if moved:
            print(f"    Down ×1  -> {d1[0].ident}")
            print(f"    Down ×4  -> {d4[0].ident if d4 else '?'}")
            print(f"    Up   ×1  -> {up1[0].ident if up1 else '?'}  (= Down×1? "
                  f"{'✅' if up1 and d1 and up1[0].ident == d1[0].ident else '❌'})")
        print(f"  Shift+Down 能扩选    : "
              f"{'✅' if len(shift3) > 1 else '❌'}"
              + (f"（{len(shift3)} 条）" if len(shift3) > 1 else ""))
        print(f"  PageDown 能翻页      : {'✅' if pg and shift3 and pg[0].ident != shift3[0].ident else '❌'}")
        print(f"  列表总条数（Ctrl+A） : {len(every)}")

        print()
        print("清选区…")
        human_pause(rng, (0.3, 0.6))
        click(0)
        click(0, ctrl=True)
        print("完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
