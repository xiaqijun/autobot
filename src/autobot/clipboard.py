"""剪贴板读写（Windows，纯 ctypes）。

为什么需要它
============
**EVE 的扫描器列表可以直接复制出来。** 实测：

    点一行 -> Ctrl+A -> Ctrl+C   →  剪贴板里是**完整列表**（35 行，制表符分隔）

    RSW-453  异常空间  矿石地点  中型艾克诺岩和双多特石储量  100.0%  3.72 AU
    EFD-428  异常空间  战斗地点  古斯塔斯圣坛（难度10）       100.0%  1.51 AU
    ...

这一下把**整个图像识别都省掉了**：按名字选异常，不用建模板库、
不用管 UI 缩放、换区域也不用适配。

⚠️ 两个必须注意的点
==================
1. **不选任何行时 ``Ctrl+C`` 什么都不复制**（实测剪贴板不变）。
   必须先点一行让列表拿到焦点、并选中内容。

2. ``GlobalLock`` 的 ``argtypes`` **必须声明** —— 否则 64 位句柄会被
   截断成 32 位整数，``GlobalLock`` 直接抛 ``OverflowError``。
   这个坑在 ``user32``/``kernel32`` 上很常见。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

__all__ = ["read_text", "write_text", "is_supported"]

CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL

    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    # 必须声明 —— 否则句柄被截断，GlobalLock 抛 OverflowError
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL


def is_supported() -> bool:
    return sys.platform == "win32"


def read_text() -> str:
    """读剪贴板里的文本。读不到（空 / 被别的程序占着）返回空串。"""
    if sys.platform != "win32":
        return ""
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


def write_text(text: str) -> bool:
    """写文本到剪贴板。返回是否成功。

    .. note::
       写之前会 ``EmptyClipboard()``。测试时常常先写一个哨兵，
       再触发复制 —— 这样就能确定后面读到的是不是**新复制进来的**内容
       （不写哨兵的话，复制失败时读到的还是上一次的旧内容，会被误判成成功）。
    """
    if sys.platform != "win32":
        return False
    data = text.encode("utf-16-le") + b"\x00\x00"
    handle = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
    if not handle:
        return False
    ptr = _kernel32.GlobalLock(handle)
    if not ptr:
        return False
    ctypes.memmove(ptr, data, len(data))
    _kernel32.GlobalUnlock(handle)
    if not _user32.OpenClipboard(None):
        return False
    try:
        _user32.EmptyClipboard()
        return bool(_user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        _user32.CloseClipboard()
