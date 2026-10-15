"""验证：怎么让设备**按住 Ctrl** 再点鼠标（Ctrl+单击多选要用）。

背景
----
``KEYS`` 里没有 Ctrl —— 它是**修饰位**（``Modifier.LCTRL = 1``），
和按键不是一回事。键盘报文的格式是 ``[mode, modifiers, 0, k1..k6]``，
所以"按住 Ctrl"应该是发一条**只带修饰位、不带任何按键**的报文并保持住。

但设备到底是"每条报文独立"还是"状态保持"，得实测。

测法
----
Tk 探针窗口同时绑三个事件：

  ``<Button-1>``            普通左键
  ``<Control-Button-1>``    **Ctrl + 左键**
  ``<Button-3>``            右键

把硬件鼠标移上去，按几种顺序发报文，看哪个绑定被触发 ——
就能确定"按住 Ctrl"该怎么写。

顺带验证 Ctrl 是**保持**还是**只在那一瞬**。
"""

from __future__ import annotations

import sys
import time
import tkinter as tk

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice, Mode, Modifier  # noqa: E402

WIN_W, WIN_H = 460, 260


def main() -> int:
    events: list[str] = []

    root = tk.Tk()
    root.title("Ctrl+点击 探针")
    root.geometry(f"{WIN_W}x{WIN_H}+600+300")
    root.attributes("-topmost", True)
    canvas = tk.Canvas(root, bg="#101418", highlightthickness=0)
    canvas.pack(expand=True, fill="both")
    label = tk.Label(root, text="等待事件…", font=("Consolas", 13),
                     bg="#101418", fg="#7CFC9A", justify="left", anchor="w")
    label.place(x=8, y=8)

    def on_plain(e: tk.Event) -> None:
        events.append("plain")
        refresh()

    def on_ctrl(e: tk.Event) -> None:
        events.append("CTRL+左键")
        refresh()

    def on_right(e: tk.Event) -> None:
        events.append("右键")
        refresh()

    def refresh() -> None:
        tail = events[-6:]
        label.config(text="最近事件:\n  " + "\n  ".join(tail) +
                          f"\n\n共 {len(events)} 个\nCTRL 次数 {events.count('CTRL+左键')}")

    canvas.bind("<Button-1>", on_plain)
    canvas.bind("<Control-Button-1>", on_ctrl)
    canvas.bind("<Button-3>", on_right)
    root.update()
    time.sleep(0.5)

    km = JDKeyDevice()
    cx, cy = 600 + WIN_W // 2, 300 + WIN_H // 2
    km.move_to(cx, cy)
    time.sleep(0.3)

    def pump(sec: float = 0.35) -> None:
        end = time.monotonic() + sec
        while time.monotonic() < end:
            root.update()
            time.sleep(0.02)

    def trial(name: str, action) -> int:
        before = events.count("CTRL+左键")
        action()
        pump(0.5)
        got = events.count("CTRL+左键") - before
        mark = "✅ 认成 Ctrl+左键" if got else "❌ 只算普通左键"
        print(f"  {name:<38} {mark}")
        return got

    print("=" * 78)
    print("几种送法对比")
    print("=" * 78)

    # ① 只发一条带 LCTRL 的 MANUAL 报文，然后点
    def a() -> None:
        km.keyboard(Mode.MANUAL, Modifier.LCTRL, [])
        time.sleep(0.12)
        km.click()
        time.sleep(0.15)
        km.keyboard(Mode.MANUAL, 0, [])      # 松开
        time.sleep(0.1)

    # ② 用 Modifier 参数直接传给 click 之前的那次报文（再确认一次）
    def b() -> None:
        km.keyboard(Mode.MANUAL, Modifier.LCTRL, [])
        time.sleep(0.25)                      # 按久一点
        km.click()
        time.sleep(0.25)
        km.keyboard(Mode.MANUAL, 0, [])
        time.sleep(0.1)

    # ③ 不用 MANUAL，用 AUTO_10MS（看模式有没有影响）
    def c() -> None:
        km.keyboard(Mode.AUTO_10MS, Modifier.LCTRL, [])
        time.sleep(0.15)
        km.click()
        time.sleep(0.15)
        km.keyboard(Mode.AUTO_10MS, 0, [])
        time.sleep(0.1)

    # ④ 对照：完全不按 Ctrl
    def d() -> None:
        km.click()
        time.sleep(0.2)

    r_a = trial("① MANUAL 带 LCTRL -> 点 -> 松开", a)
    r_b = trial("② MANUAL 按久一点", b)
    r_c = trial("③ AUTO_10MS 带 LCTRL", c)
    r_d = trial("④ 对照：不按 Ctrl", d)

    print()
    print("=" * 78)
    print("结论")
    print("=" * 78)
    print(f"  最近事件序列: {events[-8:]}")
    if r_a or r_b or r_c:
        good = "MANUAL" if (r_a or r_b) else "AUTO_10MS"
        print(f"  ✅ 可行 —— 发一条只带 LCTRL 修饰位的 {good} 报文即可「按住 Ctrl」")
        print("     之后正常点鼠标，它就是 Ctrl+单击；")
        print("     再发一条 modifiers=0 的报文松开。")
    else:
        print("  ❌ 都不行 —— 修饰位没有保持住，得另想办法")
        print("     （备选：机械上没法组合的话，改用游戏里的多选快捷键）")
    root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
