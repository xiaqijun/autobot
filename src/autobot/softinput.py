"""软件输入：把鼠标消息直接投递到窗口（``PostMessage``）。

🚫 **本项目不使用这条路径。**
============================
保留这个模块只为保留研究结论，**不要在正式流程里调用它**。两个原因：

1. **它是纯软件消息注入，不产生任何 HID 硬件事件。**
   而 JDKEY 硬件设备存在的意义就是产生真实 HID 事件。技术上有检测手段：
   真实点击的 ``GetMessagePos()`` 与消息里的坐标一致，``PostMessage`` 送来的
   不一致。游戏对比这两者就能识别。

2. **实测它不可靠。** 同一套代码，有时能弹出右键菜单（有截图为证），
   有时连续 8 次全部无效 —— 连左键选中都会失效。

   ============================  ==========
   时机                          左键选中行
   ============================  ==========
   刚跑完一轮实验（干净状态）    ✅（当时的结论）
   后来又跑了一批实验之后         **0/8 全部失效**
   ============================  ==========

   "有时行有时不行"比"稳定不行"更糟 —— 在真机上会表现为**随机失效**，
   而且不报任何错，只是"点了没反应"。

**动作一律走硬件：置顶窗口 → 硬件鼠标 → 操作 → 撤销置顶**（见
:func:`autobot.window.input_focus` 和 ``docs/verification.md`` §9）。

---

以下是原始研究记录，供将来参考。
=================================

⚠️ 用之前必须知道的事
=====================
**这条路径不产生任何 HID 硬件事件。**

JDKEY 硬件设备存在的意义，就是产生**真实的 HID 事件**（系统和游戏看来与真鼠标
无异）。而 ``PostMessage`` 只是往窗口的消息队列里塞了一条消息。

那为什么还要研究它？因为硬件输入有个硬限制：

    Windows 的鼠标输入按 **z 序 + 前台状态**投递 ——
    硬件报文只会送到**光标下最顶层的窗口**。
    被遮挡的窗口，硬件点击**完全送不到**，而且不报任何错。

``PostMessage`` 能绕开 z 序（曾经实测有效，并拍到了真的跃迁菜单）。

研究结论（有价值的几条，即使不用这条路也该知道）
------------------------------------------------

· **EVE 的 UI 吃 ``WM_`` 鼠标消息**，用的是消息里的 ``lParam``（客户区坐标），
  **与真实光标位置无关**。判别方法：把光标放到第 8 行、消息里写第 2 行 ——
  选中了第 2 行。

· **右键必须补一条 ``WM_CONTEXTMENU``**。真实右键的这条消息是
  ``DefWindowProc`` 合成出来的，而 ``PostMessage`` 绕过了它。不补的话菜单不会出现。

· **游戏内菜单是模态的**：只要它还开着，后面所有点击都会被它吃掉，
  **不报任何错**。实测吃过一次大亏：一个菜单没关掉，之后连续十几个实验
  全部"失败"，一度误判成"消息送法不对"。用 :func:`close_menu` 发 Escape 关它。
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
WM_CONTEXTMENU = 0x007B
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
VK_ESCAPE = 0x1B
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
    context_menu: bool = True,
) -> None:
    """在**客户区坐标** ``(x, y)`` 处投递一次点击。

    :param hold: 按下到松开的间隔。
    :param warmup: 先补一条 ``WM_MOUSEMOVE``。实测有用 ——
        不带它整窗变化 6.49，带上 15.16（对照组硬件右键是 14.10）。
        很多界面要"鼠标先到位"才认这次点击。
    :param context_menu: **右键时补一条 ``WM_CONTEXTMENU``**，默认开。

        .. important::
           这条**不能省**。真实的右键，``DefWindowProc`` 会在 ``WM_RBUTTONUP``
           之后**合成**一条 ``WM_CONTEXTMENU``；而 ``PostMessage`` 是直接把消息
           塞给窗口过程，**绕过了 ``DefWindowProc``**，所以得自己补。

           实测（同一个右键，只差这一条）：

           ====================  ==========
           送法                  整窗像素变化
           ====================  ==========
           只发 RBUTTONDOWN/UP   **0.07**（什么都没发生）
           补上 WM_CONTEXTMENU   **15.18**（弹出菜单）
           置顶 + 硬件右键        15.15（对照组）
           ====================  ==========

           典型的"静默无效"—— 不报错，只是菜单不出现。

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
    if button == "right" and context_menu:
        time.sleep(0.04)
        # wParam 按约定是"右键点在哪个窗口上"
        post_mouse(hwnd, WM_CONTEXTMENU, hwnd, lp)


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


def close_menu(hwnd: int, *, wait: float = 0.4) -> None:
    """关掉可能弹出的游戏内菜单（按 Escape）。

    .. important::
       **这个不能省。** 游戏内的右键菜单是**模态**的：只要它还开着，
       后面所有的点击都会被它吃掉，而**不会报任何错** —— 表现为"点了没反应"。

       实测吃过一次大亏：一次右键的菜单没关掉，之后连续十几个实验全部
       "失败"，一度以为是消息送法不对，最后抓图才发现屏幕上一直开着个菜单。

       所以**每次弹菜单、点完菜单项之后，都要调一次这个**。

    .. note::
       用键盘消息而不是 ``WM_CANCELMODE``：菜单是游戏自己画的，
       不是 Win32 菜单，系统那套取消机制对它无效。
    """
    post_mouse(hwnd, WM_KEYDOWN, VK_ESCAPE, 0)
    time.sleep(0.05)
    post_mouse(hwnd, WM_KEYUP, VK_ESCAPE, 0)
    time.sleep(wait)
