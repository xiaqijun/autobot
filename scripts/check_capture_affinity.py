"""检查窗口的"防截屏"保护状态 + 枚举 EVE 窗口。

GetWindowDisplayAffinity 决定一个窗口能否被截屏：
  WDA_NONE              = 0  可以被截屏（正常）
  WDA_MONITOR           = 1  截屏结果为黑（防录屏）
  WDA_EXCLUDEFROMCAPTURE= 17 截屏里完全不可见（Win10 2004+）
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_NOREDIRECTIONBITMAP = 0x00200000

AFFINITY = {0: "WDA_NONE（可截屏）", 1: "WDA_MONITOR（截屏变黑）", 17: "WDA_EXCLUDEFROMCAPTURE（截屏不可见）"}

EnumWindowsProc = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
)


def window_text(hwnd: wintypes.HWND) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def class_name(hwnd: wintypes.HWND) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def main() -> None:
    rows: list[tuple] = []

    def cb(hwnd: wintypes.HWND, _lparam: wintypes.LPARAM) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        title = window_text(hwnd)
        cls = class_name(hwnd)
        if not title and not cls:
            return True
        # 只保留有标题的可见窗口，减少噪音
        if not title:
            return True
        affinity = wintypes.DWORD(0)
        ok = user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity))
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        rows.append(
            (
                hwnd,
                cls,
                title,
                affinity.value if ok else None,
                bool(ex & WS_EX_LAYERED),
                bool(ex & WS_EX_NOREDIRECTIONBITMAP),
                (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top),
            )
        )
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)

    print(f"{'句柄':>10} {'类名':<24} {'尺寸':<16} {'防截屏':<28} {'分层':<5} {'无重定向位图'}  标题")
    print("-" * 130)
    for hwnd, cls, title, aff, layered, noredirect, (x, y, w, h) in rows:
        aff_s = AFFINITY.get(aff, f"未知({aff})") if aff is not None else "查询失败"
        t = title if len(title) <= 34 else title[:31] + "..."
        print(
            f"0x{hwnd:>8X} {cls[:23]:<24} {f'{w}x{h}@{x},{y}':<16} {aff_s:<28} "
            f"{'是' if layered else '否':<5} {'是' if noredirect else '否':<6}  {t}"
        )

    print()
    eve = [r for r in rows if "eve" in r[1].lower() or "eve" in r[2].lower()]
    print(f"其中 EVE 相关窗口: {len(eve)} 个")
    for r in eve:
        print(f"  {r[1]}  → {AFFINITY.get(r[3], r[3])}")


if __name__ == "__main__":
    main()
