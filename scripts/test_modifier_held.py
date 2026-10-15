"""``modifier_down`` 到底有没有真的把 Ctrl 按下去？

为什么要单独测
--------------
实测发现：单击第 2 行选中了它，再 **Ctrl+单击第 5 行，选区只剩第 5 行**
（剪贴板里 1 条，不是 2 条）—— 看起来 Ctrl 没生效。

可是 Ctrl 是**键盘**修饰位，而点击是**鼠标**报文，两者在协议里是分开的
（``body[0]`` 分别是 ``mode`` / ``TYPE_MOUSE``），理论上不会互相冲掉。
所以先别改代码，直接问 Windows：**现在系统认为 Ctrl 是按下的吗？**

办法是 ``GetAsyncKeyState(VK_CONTROL)`` —— 纯读取，不产生任何输入。
高位（0x8000）为 1 就是"当前按下"。

顺便把 Shift / Alt 也读一遍，确认整条修饰键通路是通的。
"""

from __future__ import annotations

import ctypes
import sys
import time

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = ctypes.c_short

VK = {"Ctrl": 0x11, "Shift": 0x10, "Alt": 0x12}


def down(name: str) -> bool:
    """系统现在认为这个键是按下的吗。"""
    return bool(_user32.GetAsyncKeyState(VK[name]) & 0x8000)


def report(label: str) -> None:
    state = "  ".join(f"{n}={'按下' if down(n) else '弹起'}" for n in VK)
    print(f"  {label:<34} {state}")


def main() -> int:
    km = JDKeyDevice()
    with km:
        print("=" * 78)
        print("起点（应该全是弹起）")
        print("=" * 78)
        report("刚打开设备")

        print()
        print("=" * 78)
        print("modifier_down(Modifier.LCTRL)")
        print("=" * 78)
        km.modifier_down(Modifier.LCTRL)
        time.sleep(0.30)
        report("Ctrl 下发 0.3 秒后")

        print()
        print("  再等 1 秒 —— 看它会不会**自动弹起**")
        time.sleep(1.0)
        report("等 1 秒后")
        auto_released = not down("Ctrl")

        print()
        print("=" * 78)
        print("按住 Ctrl 期间发一次鼠标移动（move_to 会发多条鼠标报文）")
        print("=" * 78)
        km.move_to(600, 400)
        time.sleep(0.15)
        report("move_to 之后")

        print()
        print("=" * 78)
        print("按住 Ctrl 期间按下鼠标左键")
        print("=" * 78)
        km.button_down()
        time.sleep(0.15)
        report("button_down 之后")

        km.button_up()
        time.sleep(0.15)
        report("button_up 之后")

        print()
        print("=" * 78)
        print("modifier_up()")
        print("=" * 78)
        km.modifier_up()
        time.sleep(0.30)
        report("松开后")

        print()
        print("=" * 78)
        print("顺带试试 Shift 和 Alt")
        print("=" * 78)
        for name, mod in (("Shift", Modifier.LSHIFT), ("Alt", Modifier.LALT)):
            km.modifier_down(mod)
            time.sleep(0.30)
            report(f"modifier_down({name})")
            km.modifier_up()
            time.sleep(0.30)
            report(f"modifier_up()")

        print()
        print("=" * 78)
        print("结论")
        print("=" * 78)
        if auto_released:
            print("  ❌ Ctrl **会自己弹起** —— MANUAL 模式没保持住，")
            print("     所以点击时游戏看到的确实不是 Ctrl+单击。")
            print("     要改成\"把 Ctrl 和鼠标点击合并成同一条时序\"或者别的办法。")
        else:
            print("  ✅ Ctrl 在 Windows 层面**确实是按住的**（over move_to / button_down 都还在）")
            print("     -> 设备没问题。那\"Ctrl+单击变成替换\"就是**游戏那边**的行为，")
            print("        得换一种多选方式（比如 Shift+单击选范围、或者别的键）。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
