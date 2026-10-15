"""验证 ``JDKeyDevice.scroll()``：方向、倍数、拆分都对不对。

用 Tk 探针窗口收 ``WM_MOUSEWHEEL``，量到 delta（标准鼠标一格 = 120）。

要验四件事：
  1. **正数向上、负数向下** —— 搞反了刷怪会滚错方向
  2. **1 格 = 120 delta** —— 倍数错了滚动距离就失控
  3. 大数值能**自动拆成多次**（单次报文最多 ±127）
  4. **不会多滚** —— 报文发完就停，不能自己持续滚
"""

from __future__ import annotations

import sys
import time
import tkinter as tk

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice  # noqa: E402

WIN_W, WIN_H = 420, 240


def main() -> int:
    events: list[int] = []
    root = tk.Tk()
    root.title("滚轮验证")
    root.geometry(f"{WIN_W}x{WIN_H}+600+300")
    root.attributes("-topmost", True)
    label = tk.Label(root, text="", font=("Consolas", 14),
                     bg="#101418", fg="#7CFC9A", justify="center")
    label.pack(expand=True, fill="both")

    def on_wheel(e: tk.Event) -> None:
        events.append(int(e.delta))

    root.bind_all("<MouseWheel>", on_wheel)
    root.update()
    time.sleep(0.5)

    km = JDKeyDevice()
    km.move_to(600 + WIN_W // 2, 300 + WIN_H // 2)
    time.sleep(0.3)

    def measure(notches: int, *, rounds: int = 1) -> int:
        """滚一次（或多次），返回这段时间收到的 delta 合计。"""
        root.update()
        before = len(events)
        start_delta = sum(events)
        for _ in range(rounds):
            km.scroll(notches)
            time.sleep(0.05)
        time.sleep(0.4)
        root.update()
        new = events[before:]
        label.config(text=f"scrolling {notches} -> {sum(new)}")
        root.update()
        return sum(new)

    print("=" * 74)
    print("① 方向：正数应当向上（+120 的倍数），负数向下")
    print("=" * 74)
    up = measure(1)
    down = measure(-1)
    print(f"  scroll(+1) 合计 delta = {up:>6}   {'✅ 向上' if up > 0 else '❌ 方向反了'}")
    print(f"  scroll(-1) 合计 delta = {down:>6}   {'✅ 向下' if down < 0 else '❌ 方向反了'}")

    print()
    print("=" * 74)
    print("② 倍数：1 格应当 = 120 delta")
    print("=" * 74)
    for n in (1, 2, 5, 10):
        got = measure(n)
        expect = n * 120
        ok = got == expect
        print(f"  scroll({n:>3}) -> delta {got:>7}   期望 {expect:>7}  "
              f"{'✅' if ok else '⚠️ 偏差 ' + str(got - expect)}")

    print()
    print("=" * 74)
    print("③ 拆分：单次报文最多 ±127，超过要自动分多次")
    print("=" * 74)
    for n in (128, 200, -150):
        got = measure(n)
        expect = n * 120
        ok = got == expect
        print(f"  scroll({n:>4}) -> delta {got:>8}   期望 {expect:>8}  "
              f"{'✅' if ok else '⚠️ 偏差 ' + str(got - expect)}")

    print()
    print("=" * 74)
    print("④ 不多滚：发完之后应当安静下来")
    print("=" * 74)
    root.update()
    n_before = len(events)
    time.sleep(1.2)
    root.update()
    extra = len(events) - n_before
    print(f"  静置 1.2 秒后又收到 {extra} 个事件   "
          f"{'✅ 不会自己滚' if extra == 0 else '❌ 在持续滚动'}")
    print(f"  scroll(0) 应当是空操作：", end="")
    n2 = len(events)
    km.scroll(0)
    time.sleep(0.3)
    root.update()
    print("✅" if len(events) == n2 else "❌ 有副作用")

    print()
    print("=" * 74)
    print("汇总")
    print("=" * 74)
    checks = [
        ("方向正负正确", up > 0 and down < 0),
        ("1 格 = 120 delta", measure(1) == 120),
        ("大数值自动拆分", measure(200) == 200 * 120),
        ("不会持续滚动", extra == 0),
    ]
    for name, ok in checks:
        print(f"  {'✅' if ok else '❌'} {name}")
    root.destroy()
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
