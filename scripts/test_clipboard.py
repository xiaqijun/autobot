"""验证：能不能从游戏里「复制」出扫描器列表？

游戏里能复制列表（用户确认）。如果这条路通，那整个图像识别都可以绕过去：

    选中列表 -> Ctrl+C -> 剪贴板里是完整文本 -> 按名字选

好处是**零误判、零模板库、零维护** —— 不用管有多少种异常类型，
也不用管 UI 缩放/换区域。

这个脚本只做一件事：把列表复制出来，看看剪贴板里到底有什么。
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.softinput import close_menu  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.CloseClipboard.restype = wintypes.BOOL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL

CF_UNICODETEXT = 13


def read_clipboard() -> str:
    """读剪贴板文本。读不到返回空串。"""
    if not _user32.OpenClipboard(None):
        return ""
    try:
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def set_clipboard(text: str) -> bool:
    """写剪贴板（用来先清空，便于判断是否真的复制到了新内容）。"""
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    data = text.encode("utf-16-le") + b"\x00\x00"
    h = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        return False
    p = _kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    _kernel32.GlobalUnlock(h)
    if not _user32.OpenClipboard(None):
        return False
    try:
        _user32.EmptyClipboard()
        return bool(_user32.SetClipboardData(CF_UNICODETEXT, h))
    finally:
        _user32.CloseClipboard()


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
        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(frame, win)
        if not rows:
            print("没切出任何行")
            return 1
        print(f"扫描器窗口 ({win.x},{win.y})   可见 {len(rows)} 行")

        # 先往剪贴板放个哨兵，才能确定后面读到的是不是游戏写进去的
        sentinel = "=== AUTOBOT-SENTINEL ==="
        set_clipboard(sentinel)
        print(f"已放哨兵到剪贴板")

        # ---- 点一行让列表拿到焦点 ----
        first = rows[1]
        km.move_to(*client.to_screen(*first.center))
        time.sleep(0.15)
        km.click()
        time.sleep(0.45)
        print(f"已点第 {first.index} 行（给列表焦点）")

        # ---- 几种可能的复制方式，逐个试 ----
        attempts = [
            ("Ctrl+A 全选 -> Ctrl+C", lambda: (km.hotkey("a", modifiers=Modifier.LCTRL),
                                               time.sleep(0.5),
                                               km.hotkey("c", modifiers=Modifier.LCTRL))),
            ("只 Ctrl+C（点一行后直接复制）", lambda: km.hotkey("c", modifiers=Modifier.LCTRL)),
            ("Ctrl+A -> 等一会 -> Ctrl+C", lambda: (km.hotkey("a", modifiers=Modifier.LCTRL),
                                                    time.sleep(1.0),
                                                    km.hotkey("c", modifiers=Modifier.LCTRL))),
        ]
        for label, action in attempts:
            set_clipboard(sentinel)
            action()
            time.sleep(1.0)
            got = read_clipboard()
            if got == sentinel:
                print(f"\n  {label:<34} ❌ 剪贴板没变（没复制到东西）")
                continue
            lines = [ln for ln in got.splitlines() if ln.strip()]
            print(f"\n  {label:<34} ✅ 剪贴板变了：{len(got)} 字符 / {len(lines)} 行")
            print("  " + "-" * 66)
            for ln in lines[:8]:
                print(f"    {ln[:96]}")
            if len(lines) > 8:
                print(f"    …还有 {len(lines) - 8} 行")

            # 存下来供分析
            import os
            from pathlib import Path
            p = Path(os.path.expandvars(
                r"%LOCALAPPDATA%\Temp\opencode\autobot_shots\clipboard.txt"))
            p.write_text(got, encoding="utf-8")
            print(f"\n  已存 {p}")
            return 0

        print()
        print("=" * 70)
        print("三种方式都没复制到东西")
        print("=" * 70)
        print("  可能原因：")
        print("   · 游戏里复制靠的不是 Ctrl+C（可能是别的快捷键）")
        print("   · 或者需要先在列表里 Ctrl+单击选中若干行")
        print("   · 或者需要右键菜单里的「复制」项")
        print("  -> 你那边试一下手动复制，告诉我按的是什么键 / 点的什么菜单项")
        return 1


if __name__ == "__main__":
    sys.exit(main())
