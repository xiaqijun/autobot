"""软件输入：把鼠标消息直接投递到窗口（``PostMessage``）。

⚠️ 用之前必须知道的事
=====================
**这条路径不产生任何 HID 硬件事件。**

JDKEY 硬件设备存在的意义，就是产生**真实的 HID 事件**（系统和游戏看来与真鼠标
无异）。而 ``PostMessage`` 只是往窗口的消息队列里塞了一条消息 ——
从"输入是不是人操作的真实设备发出的"这个角度看，它是**最容易被识破**的一种。

那为什么还要它？因为硬件输入有个硬限制：

    Windows 的鼠标输入按 **z 序 + 前台状态**投递 ——
    硬件报文只会送到**光标下最顶层的窗口**。
    被遮挡的窗口，硬件点击**完全送不到**，而且不报任何错。

``PostMessage`` 绕开 z 序，能操作**被遮挡**的窗口。实测（见
``docs/verification.md`` §9.6）：

  · EVE 的 UI 确实吃 ``WM_`` 鼠标消息
  · 用的是消息里的 ``lParam``（**客户区坐标**），**与真实光标位置无关**
  · 左键、右键都有效，右键能弹出真正的游戏菜单

检测风险
--------
真实点击的 ``GetMessagePos()`` 与消息里的坐标一致；``PostMessage`` 送来的消息，
``GetMessagePos()`` 会返回光标真实位置（通常在别处）。游戏对比这两者即可识别。
EVE 目前没有这么做（否则实验不会成功），但这是改几行代码就能加的。

**取舍建议**：读取用 WGC（零风险）；动作默认走硬件 + 置顶，
本模块留给高频或需要精确定位、且能接受风险的场景。
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from .window import EveClient

__all__ = [
    "WM_MOUSEMOVE",
    "WM_LBUTTONDOWN",
    "WM_LBUTTONUP",
    "WM_RBUTTONDOWN",
    "WM_RBUTTONUP",
    "pack_lparam",
    "client_point",
    "post_mouse",
    "post_click",
    "click_frame",
    "right_click_frame",
]

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
MK_LBUTTON, MK_RBUTTON, MK_MBUTTON = 0x0001, 0x0002, 0x0010

_LEFT = ("left", WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON)
_RIGHT = ("right", WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON)
_MIDDLE = ("middle", WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON)
_BUTTONS = {b[0]: b for b in (_LEFT, _RIGHT, _MIDDLE)}

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.PostMessageW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
_user32.PostMessageW.restype = wintypes.BOOL
_user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
_user32.ScreenToClient.restype = wintypes.BOOL


def pack_lparam(x: int, y: int) -> int:
    """把客户区坐标打包成 ``lParam``：低 16 位 x、高 16 位 y。"""
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def client_point(hwnd: int, screen_x: int, screen_y: int) -> tuple[int, int]:
    """屏幕坐标 → **客户区坐标**（``PostMessage`` 要的就是这个）。

    注意不是画面坐标。画面坐标（抓屏图里的像素位置）要先经
    :meth:`autobot.window.EveClient.to_screen` 换成屏幕坐标。
    """
    pt = wintypes.POINT(int(screen_x), int(screen_y))
    if not _user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(pt)):
        raise OSError(f"ScreenToClient 失败: {ctypes.get_last_error()}")
    return pt.x, pt.y


def post_mouse(hwnd: int, message: int, wparam: int = 0, lparam: int = 0) -> bool:
    """投递一条鼠标消息。返回是否成功入队（不代表对方会处理）。

    .. warning::
       ``hwnd=0`` **不是"发不出去"** —— Windows 把这个约定解释成
       "投递到**当前线程**的消息队列"（等价于 ``PostThreadMessage``），
       所以它照样返回 ``True``。传错句柄不会失败报错，只会静默地发到别处。
       要确认窗口还在，用 ``user32.IsWindow``。
    """
    return bool(_user32.PostMessageW(wintypes.HWND(hwnd), message, wparam, lparam))


def post_click(
    hwnd: int,
    x: int,
    y: int,
    *,
    button: str = "left",
    hold: float = 0.09,
    warmup: bool = True,
) -> None:
    """在**客户区坐标** ``(x, y)`` 处投递一次点击。

    :param hold: 按下到松开的间隔。
    :param warmup: 先补一条 ``WM_MOUSEMOVE``。实测有用 ——
        不带它整窗变化 6.49，带上 15.16（对照组硬件右键是 14.10）。
        很多界面要"鼠标先到位"才认这次点击。

    .. note::
       **不移动真实光标**，也不改变窗口 z 序。
    """
    spec = _BUTTONS.get(button)
    if spec is None:
        raise ValueError(f"未知按键 {button!r}，可选 {sorted(_BUTTONS)}")
    _, down, up, flag = spec
    lp = pack_lparam(x, y)
    if warmup:
        post_mouse(hwnd, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.04)
    post_mouse(hwnd, down, flag, lp)
    time.sleep(hold)
    post_mouse(hwnd, up, 0, lp)


def click_frame(
    client: EveClient,
    frame_x: int,
    frame_y: int,
    *,
    button: str = "left",
    hold: float = 0.09,
    warmup: bool = True,
) -> None:
    """在**画面坐标** ``(frame_x, frame_y)`` 处投递点击。

    自动做完两步换算：画面坐标 → 屏幕坐标 → 客户区坐标。

    用法（识别出目标后直接点，不用置顶、不用动鼠标）::

        hit = matcher.find_best(frame, "anomaly_row.png")
        if hit:
            click_frame(client, *hit.center, button="right")
    """
    sx, sy = client.to_screen(frame_x, frame_y)
    cx, cy = client_point(client.hwnd, sx, sy)
    post_click(client.hwnd, cx, cy, button=button, hold=hold, warmup=warmup)


def right_click_frame(client: EveClient, frame_x: int, frame_y: int, **kw) -> None:
    """在画面坐标处投递右键点击（弹菜单用）。"""
    click_frame(client, frame_x, frame_y, button="right", **kw)
