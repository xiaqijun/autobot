"""对最小化的 EVE 窗口尝试各种抓取方式，看哪个能拿到画面。

会临时把窗口"还原"（不激活、不抢焦点）来对比，测完恢复最小化。
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# 64 位下 HDC/HBITMAP 都是指针大小，必须声明，否则 ctypes 会按 c_int 截断
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, ctypes.c_uint, ctypes.c_uint,
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
]
gdi32.GetDIBits.restype = ctypes.c_int

user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowDC.argtypes = [wintypes.HWND]
user32.GetWindowDC.restype = wintypes.HDC
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_uint]
user32.PrintWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint
]

SW_SHOWNOACTIVATE = 4
SW_MINIMIZE = 6
PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2
SRCCOPY = 0x00CC0020


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def grab(hwnd: wintypes.HWND, w: int, h: int, flags: int) -> np.ndarray | None:
    hdc_win = user32.GetWindowDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old = gdi32.SelectObject(hdc_mem, hbmp)
    try:
        if flags & 0x1000:  # 用 BitBlt 而不是 PrintWindow
            ok = gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_win, 0, 0, SRCCOPY)
        else:
            ok = user32.PrintWindow(hwnd, hdc_mem, flags)
        if not ok:
            return None
        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.biWidth, bi.biHeight = w, -h
        bi.biPlanes, bi.biBitCount = 1, 32
        buf = (ctypes.c_char * (w * h * 4))()
        gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bi), 0)
        return np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)[:, :, :3]
    finally:
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)


def describe(img: np.ndarray | None) -> str:
    if img is None:
        return "返回失败"
    m = img.mean()
    mx = img.max()
    if mx == 0:
        return f"全黑（均值 {m:.1f}）"
    nonblack = (img.max(axis=2) > 8).mean() * 100
    return f"有内容  均值 {m:.1f}  最大 {mx}  非黑像素 {nonblack:.1f}%"


def test_window(hwnd: wintypes.HWND, label: str, buf_w: int = 1920, buf_h: int = 1080) -> None:
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    minimized = bool(user32.IsIconic(hwnd))
    print(f"--- {label} ---")
    print(f"    GetWindowRect = {w}x{h}@{rect.left},{rect.top}   最小化={minimized}")
    print(f"    抓取缓冲用 {buf_w}x{buf_h}")

    for name, flags in (
        ("PrintWindow(0)                 ", 0),
        ("PrintWindow(CLIENTONLY)        ", PW_CLIENTONLY),
        ("PrintWindow(RENDERFULLCONTENT) ", PW_RENDERFULLCONTENT),
        ("PrintWindow(CLIENT|FULLCONTENT)", PW_CLIENTONLY | PW_RENDERFULLCONTENT),
        ("BitBlt(窗口DC)                 ", 0x1000),
    ):
        t0 = time.perf_counter()
        img = grab(hwnd, buf_w, buf_h, flags)
        dt = (time.perf_counter() - t0) * 1000
        print(f"    {name} {dt:>7.1f}ms  {describe(img)}")


def main() -> None:
    hwnd = wintypes.HWND(0x3C0882)
    if not user32.IsWindow(hwnd):
        print("窗口句柄无效，请先运行 enum_eve_windows.py 获取当前句柄")
        return

    original_min = bool(user32.IsIconic(hwnd))
    print(f"原始状态: 最小化={original_min}")
    print()
    try:
        print("=" * 78)
        print("① 显式最小化后")
        print("=" * 78)
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        time.sleep(1.2)
        test_window(hwnd, "最小化状态下")

        print()
        print("=" * 78)
        print("② 还原（不激活、不置前）后")
        print("=" * 78)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        # SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOMOVE | SWP_NOSIZE
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.2)
        test_window(hwnd, "还原后")
    finally:
        if original_min:
            user32.ShowWindow(hwnd, SW_MINIMIZE)
        print()
        print(f"已恢复原始状态（最小化={original_min}）")


if __name__ == "__main__":
    main()
