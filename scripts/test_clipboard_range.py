"""验证：能不能只复制**当前可见的那几行**？

为什么关键
----------
``Ctrl+A`` + ``Ctrl+C`` 能拿到**完整列表**（35 行），但屏幕只显示 14 行。
要按名字去点，就必须知道"文本第 i 条 ↔ 屏幕第几行"。

如果"点第 0 行 -> Shift+点最后一行 -> Ctrl+C"能只复制**可见的那一屏**，
那映射就精确了：

    剪贴板第 i 行  ==  屏幕第 i 行（当前这一屏）

不用猜滚动位置，也不用管滚动条。

顺便测两件事：
  · 普通 ``Ctrl+C``（不选范围）到底复制一行还是全部？
  · ``Ctrl+单击`` 是**切换**（toggle）还是只加不减？—— 关系到能不能反选
"""

from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier, MouseButton  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"
LCTRL, LSHIFT = Modifier.LCTRL, Modifier.LSHIFT


def read_clipboard() -> str:
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u.OpenClipboard.argtypes = [wintypes.HWND]
    u.GetClipboardData.argtypes = [wintypes.UINT]
    u.GetClipboardData.restype = wintypes.HANDLE
    k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    if not u.OpenClipboard(None):
        return ""
    try:
        h = u.GetClipboardData(13)
        if not h:
            return ""
        p = k.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def set_clipboard(text: str) -> None:
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k.GlobalAlloc.restype = wintypes.HGLOBAL
    # 必须声明 argtypes —— 否则 64 位句柄会被截断成 32 位整数
    k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u.SetClipboardData.restype = wintypes.HANDLE
    data = text.encode("utf-16-le") + b"\x00\x00"
    h = k.GlobalAlloc(0x0002, len(data))
    p = k.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    k.GlobalUnlock(h)
    u.OpenClipboard(None)
    try:
        u.EmptyClipboard()
        u.SetClipboardData(13, h)
    finally:
        u.CloseClipboard()


SENTINEL = "=== SENTINEL ==="


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    finder = WindowFinder.load(PROFILE_DIR)
    km = JDKeyDevice()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        win = finder.find_best(grab_frame(client), "scanner")
        rows = find_scan_rows(grab_frame(client), win)
        print(f"可见 {len(rows)} 行")

        def click_row(idx: int, mods=0) -> None:
            mod = 0
            for m in ([mods] if mods else []):
                mod |= int(m)
            if mod:
                km.modifier_down(mods)
            try:
                km.move_to(*client.to_screen(*rows[idx].center))
                time.sleep(0.12)
                km.click()
            finally:
                if mod:
                    km.modifier_up()
            time.sleep(0.4)

        def copy_and_read(label: str) -> list[str]:
            set_clipboard(SENTINEL)
            km.hotkey("c", modifiers=LCTRL)
            time.sleep(0.9)
            got = read_clipboard()
            if got == SENTINEL:
                print(f"  {label:<40} 剪贴板没变")
                return []
            lines = [x for x in got.splitlines() if x.strip()]
            print(f"  {label:<40} {len(lines)} 行")
            return lines

        print()
        print("=" * 78)
        print("① 普通 Ctrl+C（不选范围）复制多少？")
        print("=" * 78)
        set_clipboard(SENTINEL)
        km.hotkey("c", modifiers=LCTRL)
        time.sleep(0.9)
        got = read_clipboard()
        n_all = len([x for x in got.splitlines() if x.strip()]) if got != SENTINEL else 0
        print(f"  不点任何行直接 Ctrl+C -> {n_all} 行")

        print()
        print("=" * 78)
        print("② 点一行 -> Shift+点另一行 -> Ctrl+C（只复制这一段？）")
        print("=" * 78)
        click_row(1)
        print("  已点第 1 行")
        if len(rows) > 5:
            km.modifier_down(LSHIFT)
            try:
                km.move_to(*client.to_screen(*rows[5].center))
                time.sleep(0.12)
                km.click()
            finally:
                km.modifier_up()
            time.sleep(0.5)
            print("  已 Shift+点第 5 行")
        lines = copy_and_read("Shift 选段后 Ctrl+C")
        for ln in lines[:8]:
            print(f"    {ln[:90]}")
        span_ok = 0 < len(lines) < 14
        print(f"\n  -> {'✅ 只复制了这一段，可以拿它当映射' if span_ok else '❌ 不是只复制一段'}")

        print()
        print("=" * 78)
        print("③ Ctrl+单击 是切换还是只加不减？（关系到能不能反选）")
        print("=" * 78)
        set_clipboard(SENTINEL)
        km.hotkey("a", modifiers=LCTRL)      # 全选
        time.sleep(0.6)
        full = len([x for x in read_clipboard().splitlines() if x.strip()])
        print(f"  Ctrl+A 后剪贴板 {full} 行（应为全部）")
        click_row(2, mods=LCTRL)             # Ctrl+点第 2 行
        after = copy_and_read("Ctrl+点第 2 行后再 Ctrl+C")
        print(f"  从 {full} 变成 {len(after)} 行 -> "
              f"{'✅ Ctrl+单击是**切换**（能反选）' if len(after) < full else '❌ 只加不减'}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
