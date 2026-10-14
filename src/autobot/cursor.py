"""光标位置读取（平台适配）。

设备本身只能做**相对**移动，绝对定位必须靠"读回光标位置 → 修正"的闭环。
本模块提供读回能力。

目前只实现了 Windows（本设备的目标平台）。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

__all__ = ["position", "set_position", "screen_size", "is_supported"]


class CursorUnsupportedError(RuntimeError):
    """当前平台不支持读取光标位置。"""


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    _user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCursorPos.restype = wintypes.BOOL
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int

    _SM_CXSCREEN, _SM_CYSCREEN = 0, 1


def is_supported() -> bool:
    """当前平台是否支持读取光标位置。"""
    return sys.platform == "win32"


def position() -> tuple[int, int]:
    """返回当前光标屏幕坐标 ``(x, y)``。"""
    if sys.platform != "win32":
        raise CursorUnsupportedError(
            f"暂不支持在 {sys.platform} 上读取光标位置；"
            "设备只能相对移动，需要读回位置才能做绝对定位"
        )
    p = _POINT()
    if not _user32.GetCursorPos(ctypes.byref(p)):
        raise OSError(f"GetCursorPos 失败: {ctypes.get_last_error()}")
    return p.x, p.y


def set_position(x: int, y: int) -> None:
    """直接设置光标位置（用于测试对照，绕过设备）。

    .. note::
       这是操作系统的 API，不是通过设备完成的。仅供测试/归零使用。
    """
    if sys.platform != "win32":
        raise CursorUnsupportedError(f"暂不支持在 {sys.platform} 上设置光标位置")
    if not _user32.SetCursorPos(int(x), int(y)):
        raise OSError(f"SetCursorPos 失败: {ctypes.get_last_error()}")


def screen_size() -> tuple[int, int]:
    """返回主显示器分辨率 ``(宽, 高)``。"""
    if sys.platform != "win32":
        raise CursorUnsupportedError(f"暂不支持在 {sys.platform} 上获取屏幕尺寸")
    return _user32.GetSystemMetrics(_SM_CXSCREEN), _user32.GetSystemMetrics(_SM_CYSCREEN)
