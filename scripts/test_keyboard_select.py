"""实测：能不能**全程用键盘**把要保留的行选出来。

为什么这是关键
--------------
刚测出来方向键可用（``Down`` 移动选区、``Shift+Down`` 扩选），于是整个流程可以
从**几何驱动**换成**键盘驱动**：

    现在：切行 → 算每行坐标 → 点它 → 翻页 → 滚回来再点一遍
    改成：点一次第 0 行 → Down × k 走到第 k 行 → Ctrl+Space 把它加进选区

只要 ``Ctrl+Space``（切换选中）能用，鼠标在整趟里就**只动一次**，于是：

* **"乱点"消失** —— 不再有逐页点三下、也不再滚回去重点
* **"认行"整个不需要了** —— 行切分从最脆弱的一环变成不存在的环节
  （实测它同一帧能切出 4 行也能切出 1 行，所有"乱"都从这儿来）
* **不用标定滚轮** —— 不翻页了
* **"不动"消失** —— 没有大量的短距离移动

本脚本要验证三件事
------------------
1. **``Down`` 能不能走到底**（35 条列表走 34 下）—— 必须能自动滚动，否则
   键盘方案覆盖不到屏幕外的行
2. **``Ctrl+Space`` 能不能切换选中** —— 能就不用 Shift 拼、也不用鼠标
3. **``Ctrl+Down`` 会不会保留已有选区**（有些列表里 Ctrl+方向 = 移动但不改选区）

只读不改，最后清空选区。

用法::

    uv run python scripts/test_keyboard_select.py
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
"""行高。实测 10 行占 180px，``(273-93)/9 = 20.0``。"""

ROW0_MID = 95
"""窗口内**第 0 行中心**的 y（相对窗口原点）。

.. important::
   这里是**中心**，不是顶边 —— 上一版把中心当顶边用，于是
   ``point_in_row`` 的随机落点有一半掉进了下一行，测出个假的
   "单击一行复制回 2 条"。行框只取中心上下各 6px，稳稳落在 20px 的行里。
"""

HALF = 6
NAME_X = 200


def row_at(win, index: int) -> ScanRow:
    """按窗口坐标造一个行对象（**不依赖认行**）。"""
    mid = win.y + ROW0_MID + index * ROW_H
    return ScanRow(index=index, top=mid - HALF, bottom=mid + HALF,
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

    def key(name: str, *mods: Modifier) -> None:
        human_key(km, name, *mods, rng=rng)
        time.sleep(rng.uniform(0.16, 0.30))

    with input_focus(client.hwnd):
        time.sleep(1.2)
        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("按锚点找不到扫描器窗口 —— 先确认它在屏幕上开着")
            return 1
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   锚点分 {win.score:.3f}")

        def ask(tag: str) -> list:
            got = copy_selection(km, attempts=2, rng=rng) or []
            print(f"  {tag:<32} {describe(got)}")
            return got

        def reset() -> None:
            """清空选区：单击第 0 行（替换）→ Ctrl+单击它（反选掉）。"""
            click_row(client, km, row_at(win, 0), rng=rng)
            human_pause(rng, (0.25, 0.5))
            ctrl_click_row(client, km, row_at(win, 0), rng=rng)
            human_pause(rng, (0.25, 0.5))

        # 第一次单击只是把焦点给列表 —— 前几次点常常"没反应"。
        # 用一个明确的锚点行开头，之后全靠键盘。
        reset()
        click_row(client, km, row_at(win, 0), rng=rng)
        human_pause(rng, (0.4, 0.7))
        first = ask("锚点：单击第 0 行")

        # ---------- 1. Down 能不能走到底 ----------
        print()
        print("=" * 76)
        print("问题 1：Down 能一路走到底吗（要跨过屏幕外的行）")
        print("=" * 76)
        n = 40
        print(f"  连按 {n} 下 Down（比列表长，看它停在哪）…")
        for i in range(n):
            human_key(km, "downarrow", rng=rng)
            time.sleep(rng.uniform(0.09, 0.16))
        bottom = ask(f"按 {n} 下 Down 后")

        # ---------- 2. Ctrl+Space 能不能切换 ----------
        print()
        print("=" * 76)
        print("问题 2：Ctrl+Space 能不能「把这一行加进选区」")
        print("=" * 76)
        reset()
        click_row(client, km, row_at(win, 0), rng=rng)
        human_pause(rng, (0.3, 0.6))
        for _ in range(3):
            key("downarrow")
        human_pause(rng, (0.2, 0.4))
        key("space", Modifier.LCTRL)
        human_pause(rng, (0.3, 0.5))
        toggled = ask("0行 + 3×Down + Ctrl+Space")

        # ---------- 3. Ctrl+Down 会不会保留选区 ----------
        print()
        print("=" * 76)
        print("问题 3：Ctrl+Down 移动时保留已有选区吗")
        print("=" * 76)
        reset()
        click_row(client, km, row_at(win, 0), rng=rng)
        human_pause(rng, (0.3, 0.6))
        key("downarrow", Modifier.LCTRL)
        human_pause(rng, (0.3, 0.5))
        ctrl_down = ask("0行 + Ctrl+Down")

        # ---------- 4. 全键盘选三行（模拟真实用法） ----------
        print()
        print("=" * 76)
        print("问题 4：全键盘选「第 0、3、6 行」——鼠标只动一次")
        print("=" * 76)
        reset()
        click_row(client, km, row_at(win, 0), rng=rng)
        human_pause(rng, (0.3, 0.6))
        # 第 0 行：锚点已经选中它 —— 不要用 Ctrl+Space 再切一次（会切掉）
        for target, prev in ((3, 0), (6, 3)):
            for _ in range(target - prev):
                key("downarrow")
            human_pause(rng, (0.2, 0.4))
            key("space", Modifier.LCTRL)
        human_pause(rng, (0.3, 0.5))
        picked = ask("键盘选 0/3/6 行")

        print()
        print("=" * 76)
        print("结论")
        print("=" * 76)
        print(f"  1. Down 能走到底        : "
              f"{'✅' if len(bottom) == 1 else f'⚠️ 复制回 {len(bottom)} 条'}"
              + (f"（到头 = {bottom[0].ident}）" if len(bottom) == 1 else ""))
        print(f"  2. Ctrl+Space 能切换    : "
              f"{'✅ 选区变成 2 条（0 行 + 3 行）' if len(toggled) == 2 else f'❌ 复制回 {len(toggled)} 条'}")
        if len(toggled) == 2:
            print(f"        {toggled[0].ident} + {toggled[1].ident}")
        print(f"  3. Ctrl+Down 保留选区   : "
              f"{'✅' if len(ctrl_down) == 2 else f'❌ {len(ctrl_down)} 条'}")
        print(f"  4. 全键盘选 0/3/6 行    : "
              f"{'✅ 正好 3 条' if len(picked) == 3 else f'❌ {len(picked)} 条'}")
        if picked:
            print(f"        {'、'.join(e.ident for e in picked)}")
        print()
        print(f"  锚点行 = {first[0].ident if len(first) == 1 else '?'}")

        print()
        print("清选区…")
        reset()
        print("完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
