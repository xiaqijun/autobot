"""多选到底按什么键？逐个试。

已知
----
· 设备正常 —— Ctrl 确实按住了（``test_modifier_held.py`` 用 GetAsyncKeyState 验过）
· **Ctrl+单击 = 替换**（会清掉之前的选择），不是加进去
· 复制偶尔不生效（剪贴板不变）—— 所以每次判读都要留重试余地

试这些
------
A  Ctrl+单击，但**先移到位置再按 Ctrl**（Ctrl 按住期间不发鼠标移动报文）
B  Shift+单击（很多列表里 Shift 是"选一段"）
C  Shift+单击，整段只发**一条**组合报文（modifiers + 点击连着来）
D  从第 2 行**拖**到第 5 行（拖动框选）
E  Ctrl+单击，但 Ctrl 用 ``hotkey`` 那种"一个报文里同时带修饰位和键"

每组都是：先"单击第 2 行"重置选区 -> 做动作 -> 复制看几条。
**只要有一组给出 > 1 条，就说明多选走得通。**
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
        if len(rows) < 12:
            print("可见行太少")
            return 1

        def spot(i: int) -> tuple[int, int]:
            return client.to_screen(*rows[i].center)

        def plain(i: int) -> None:
            km.move_to(*spot(i))
            time.sleep(0.13)
            km.click()
            time.sleep(0.4)

        def copied() -> list[str] | None:
            for attempt in range(3):
                write_text(SENTINEL)
                km.hotkey("c", modifiers=LCTRL)
                time.sleep(0.85)
                got = read_text()
                if got != SENTINEL:
                    return [ln for ln in got.splitlines() if ln.strip()]
                time.sleep(0.4)
            return None

        def try_variant(name: str, action) -> int | None:
            plain(2)                      # 先只选中第 2 行
            action()
            got = copied()
            if got is None:
                print(f"  {name:<52} 复制没生效（试了 3 次）")
                return None
            ids = [ln.split("\t")[0].strip() for ln in got]
            flag = "✅" if len(got) > 1 else "  "
            print(f"  {name:<52} {len(got)} 条 {flag} {' '.join(ids[:6])}")
            return len(got)

        print()
        print("=" * 78)
        print("先验一下基准：只单击第 2 行应该 1 条")
        print("=" * 78)
        base = try_variant("单击第 2 行后直接复制", lambda: None)
        print(f"  基准 = {base} 条（期望 1）")

        print()
        print("=" * 78)
        print("A  Ctrl+单击（**先到位再按 Ctrl**，Ctrl 按住期间不动鼠标）")
        print("=" * 78)
        def variant_a() -> None:
            km.move_to(*spot(5))          # 先到位
            time.sleep(0.2)
            km.modifier_down(LCTRL)       # 再按 Ctrl
            time.sleep(0.3)               # 等一等，别和移动报文挤在一起
            km.click()
            time.sleep(0.3)
            km.modifier_up()
            time.sleep(0.4)
        a = try_variant("A 先到位 -> Ctrl -> 等0.3s -> 单击", variant_a)

        print()
        print("=" * 78)
        print("B  Shift+单击")
        print("=" * 78)
        def variant_b() -> None:
            km.move_to(*spot(5))
            time.sleep(0.2)
            km.modifier_down(LSHIFT)
            time.sleep(0.3)
            km.click()
            time.sleep(0.3)
            km.modifier_up()
            time.sleep(0.4)
        b = try_variant("B Shift+单击", variant_b)

        print()
        print("=" * 78)
        print("D  从第 2 行拖到第 5 行（拖动框选）")
        print("=" * 78)
        def variant_d() -> None:
            km.move_to(*spot(2))
            time.sleep(0.2)
            km.button_down()
            time.sleep(0.25)
            km.move_to(*spot(5))          # 拖
            time.sleep(0.25)
            km.button_up()
            time.sleep(0.5)
        d = try_variant("D 第2行按下 -> 拖到第5行 -> 松开", variant_d)

        print()
        print("=" * 78)
        print("E  Ctrl+单击，但把位置移动放在 Ctrl 之后（原来的做法，做对照）")
        print("=" * 78)
        def variant_e() -> None:
            km.modifier_down(LCTRL)
            try:
                km.move_to(*spot(5))
                time.sleep(0.13)
                km.click()
            finally:
                km.modifier_up()
            time.sleep(0.45)
        e = try_variant("E Ctrl -> 移动 -> 单击（原做法）", variant_e)

        print()
        print("=" * 78)
        print("结果")
        print("=" * 78)
        for name, value in (("基准（单击1行）", base), ("A 先到位再按Ctrl", a),
                            ("B Shift+单击", b), ("D 拖动", d), ("E 原做法", e)):
            verdict = "—" if value is None else ("✅ 多选成立" if value > 1 else "只选中 1 行")
            print(f"  {name:<22} {str(value):<6} {verdict}")
        print()
        winners = [n for n, v in (("A", a), ("B", b), ("D", d), ("E", e))
                   if v is not None and v > 1]
        if winners:
            print(f"  -> 用 {', '.join(winners)} 就能多选")
        else:
            print("  -> 四种都不行。Ctrl/Shift+单击在这个列表上都没用，")
            print("     得回到\"一次只选一行\"的路子（那样清除其他结果只会留 1 行）。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
