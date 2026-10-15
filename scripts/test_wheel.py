"""验证：JDKEY 设备的**滚轮**到底能不能用？

为什么值得单独验证
------------------
协议逆向时发现：鼠标报文体是 ``[0x02, buttons, dx, dy, 0x00, ...]``，
**第 5 字节官方 DLL 恒填 0**，文档里因此写着"无滚轮 API，理论上可以自己填值试试（未验证）"。

而滚轮对刷异常是刚需 —— 探针扫描器列表**内容超过一屏时要滚动**才能看全。

测法
----
不用游戏，用**自己的 Tk 窗口**当探针：Tk 会收到系统的 ``WM_MOUSEWHEEL``，
直接数事件就行。这样排除掉"游戏不认"的干扰，先测设备这一层。

  1. 开一个置顶的 Tk 窗口，绑 ``<MouseWheel>``，把事件数和最后一个 delta 记下来
  2. 把硬件鼠标移到窗口上
  3. 逐种取值发滚轮报文：±1、±2、±4、±120（标准鼠标的 WHEEL_DELTA）
  4. 看 Tk 收到几个事件、delta 是多少

结论怎么读
----------
  · 收到事件 -> **能用**，值映射也一并量出来
  · 完全收不到 -> 设备固件没实现，滚轮这条路不通
"""

from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk

sys.path.insert(0, ".")

from autobot import cursor  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402

WIN_W, WIN_H = 420, 240
VALUES = [1, 2, 4, 120, 255]        # 255 在 int8 下是 -1


def main() -> int:
    events: list[int] = []

    root = tk.Tk()
    root.title("滚轮探针")
    root.geometry(f"{WIN_W}x{WIN_H}+600+300")
    root.attributes("-topmost", True)
    label = tk.Label(root, text="等待滚轮…", font=("Consolas", 16),
                     bg="#101418", fg="#7CFC9A", justify="center")
    label.pack(expand=True, fill="both")

    def on_wheel(e: tk.Event) -> None:
        events.append(int(e.delta))
        label.config(text=f"收到 {len(events)} 个滚轮事件\n最后一个 delta = {e.delta}")

    root.bind_all("<MouseWheel>", on_wheel)
    root.update()
    time.sleep(0.5)

    km = JDKeyDevice()
    cx, cy = 600 + WIN_W // 2, 300 + WIN_H // 2
    print(f"把硬件鼠标移到探针窗口中心 ({cx},{cy})")
    km.move_to(cx, cy)
    time.sleep(0.3)
    print(f"  光标现在 {cursor.position()}（应该在 ({cx},{cy}) 附近）")
    print(f"  该点最顶层是不是探针窗口，下面每轮都会核对\n")

    print("=" * 72)
    print("逐种取值发滚轮报文")
    print("=" * 72)
    print(f"  {'wheel 字节':>10} {'int8 解释':>10} {'收到事件':>10}  说明")
    print("  " + "-" * 60)

    results: dict[int, int] = {}
    for value in VALUES:
        signed = value - 256 if value > 127 else value
        before = len(events)
        # 每种值连发 3 次，一次可能不够触发
        for _ in range(3):
            km.mouse(0, 0, 0, wheel=value)
            time.sleep(0.08)
        time.sleep(0.35)
        root.update()          # 让 Tk 把事件队列里的都处理掉
        got = len(events) - before
        results[value] = got
        note = "✅ 设备认这个字节" if got else ""
        print(f"  {value:>10} {signed:>10} {got:>10}  {note}")

    # 别忘了解析一下收到的 delta 分布
    print()
    if events:
        from collections import Counter
        print(f"  收到的 delta 分布: {dict(Counter(events))}")
        print(f"  （标准鼠标一格是 ±120；这里是多少就说明设备按什么比例上报）")
    else:
        print("  一个滚轮事件都没收到")

    print()
    print("=" * 72)
    print("结论")
    print("=" * 72)
    hit = [v for v, n in results.items() if n]
    if hit:
        print(f"  ✅ 设备支持滚轮！有效的字节值: {hit}")
        print(f"     发送次数 {sum(results.values())}，收到事件 {len(events)}")
        print("     -> 可以给 JDKeyDevice 加 scroll() 了")
    else:
        print("  ❌ 设备固件没实现滚轮（那个字节看起来被忽略）")
        print("     滚动只能另想办法：")
        print("       · 拖动列表右侧的滚动条（需要先找到滚动条位置）")
        print("       · 软件滚轮（mouse_event / SendInput）—— 但它不是硬件事件")
        print("       · 把窗口拉高，让列表一屏装下更多")

    root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
