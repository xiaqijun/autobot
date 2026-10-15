"""枚举所有 EVE (trinityWindow) 窗口的真实状态：可见/最小化/被遮挡。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.IsWindowEnabled.argtypes = [wintypes.HWND]
user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetAncestor.restype = wintypes.HWND

GW_OWNER = 4
GA_ROOT = 2

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def text(h: wintypes.HWND) -> str:
    n = user32.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(h, b, n + 1)
    return b.value


def cls(h: wintypes.HWND) -> str:
    b = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(h, b, 256)
    return b.value


def is_occluded(h: wintypes.HWND, rect: wintypes.RECT) -> str:
    """在窗口中心点做命中测试，看最上层是不是它自己。"""
    cx = (rect.left + rect.right) // 2
    cy = (rect.top + rect.bottom) // 2
    top = user32.WindowFromPoint(wintypes.POINT(cx, cy))
    if not top:
        return "未知"
    root = user32.GetAncestor(top, GA_ROOT)
    return "无遮挡" if root == h else f"被遮挡(顶层=0x{root:X} {cls(root)})"


def main() -> None:
    findings = []

    def cb(hwnd, _lp) -> bool:
        if cls(hwnd) != "trinityWindow":
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        findings.append(
            {
                "hwnd": hwnd,
                "title": text(hwnd),
                "pid": pid.value,
                "visible": bool(user32.IsWindowVisible(hwnd)),
                "minimized": bool(user32.IsIconic(hwnd)),
                "rect": (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top),
                "occlusion": is_occluded(hwnd, rect) if user32.IsWindowVisible(hwnd) else "-",
            }
        )
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)

    print(f"找到 {len(findings)} 个 trinityWindow（EVE 客户端）\n")
    print(f"{'句柄':>10} {'PID':>7} {'可见':<5} {'最小化':<7} {'位置尺寸':<22} {'遮挡':<34} 标题")
    print("-" * 140)
    for f in findings:
        x, y, w, h = f["rect"]
        print(
            f"0x{f['hwnd']:>8X} {f['pid']:>7} "
            f"{'是' if f['visible'] else '否':<5} {'是' if f['minimized'] else '否':<7} "
            f"{f'{w}x{h}@{x},{y}':<22} {f['occlusion']:<34} {f['title'][:40]}"
        )

    print()
    vis = [f for f in findings if f["visible"]]
    mini = [f for f in findings if f["minimized"]]
    inv = [f for f in findings if not f["visible"]]
    print(f"可见: {len(vis)}   最小化: {len(mini)}   不可见(未最小化): {len(inv)}")


if __name__ == "__main__":
    main()
