"""窗口定位、状态管理与**坐标换算**。

这个模块最容易出错的地方是坐标换算，所以先说清楚
================================================================

屏幕上有三套坐标，混用不会报错，只会静默偏移：

============  ==========================================  ==========
坐标系        含义                                        原点
============  ==========================================  ==========
画面坐标(WGC)  抓到的图里的像素位置，识别算法用它            (0,0) = 画面左上
窗口坐标      相对窗口的偏移                               (0,0) = 窗口左上
屏幕坐标       硬件鼠标的绝对位移最终落在这里               (0,0) = 主屏左上
============  ==========================================  ==========

**唯一需要记住的换算**：

    屏幕坐标 = 画面坐标 + 画面原点

而画面原点**不能想当然地取 ``GetWindowRect``** —— 实测（无边框窗口）：

============  ==================  ==========
来源          原点                尺寸
============  ==================  ==========
GetWindowRect  (-8, -8)            1936x1048
**DWM 扩展边框**  **(-1, -8)**      **1922x1041**   ← WGC 画面就是这个
============  ==================  ==========

差了 7 像素。原因：DWM 给无边框窗口留了一圈**不可见的调整边框**（用于拖拽缩放），
它占位置但不显示。``GetWindowRect`` 把它算进去了，DWM 的扩展边框不算。

验证方法见 ``scripts/measure_frame_origin.py``：
用 dxcam 的桌面图作基准，暴力搜索使两图差异最小的偏移，结果 MAD=0.58
（次佳 15.52，差 26 倍），5 轮一致命中 (-1, -8)。

**所以本模块的几何一律取 DWM 扩展边框，与抓屏画面逐像素对齐。**
"""

from __future__ import annotations

import ctypes
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from typing import Iterator

__all__ = [
    "TRINITY_CLASS",
    "WindowGeometry",
    "EveClient",
    "WindowError",
    "find_eve_clients",
    "find_client",
    "list_windows",
    "window_text",
    "is_minimized",
    "restore_window",
    "minimize_window",
    "raise_window",
    "window_at",
    "is_clickable",
    "find_occluders",
    "ensure_dpi_awareness",
    "dpi_awareness",
    "window_dpi",
]

TRINITY_CLASS = "trinityWindow"
"""EVE 游戏客户端的主窗口类名。

**识别客户端必须用这个，不能用进程名。** 详见 ``docs/tech-stack.md`` §9：
``eve-online.exe`` 是 Electron 启动器（含 6~7 个辅助进程），
真正的游戏本体是 ``exefile.exe``。按进程名过滤会把启动器当成客户端。
"""

_GW_HWNDPREV = 3
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_SW_MINIMIZE, _SW_SHOWNOACTIVATE, _SW_RESTORE = 6, 4, 9
_HWND_TOP = 0
_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010

_LAST_FOCUS_STEP = "?"
"""上一次 :func:`ensure_foreground` 走到哪一步成的 ✓（"already/setfg/attach/switch/failed" ✓）

只为了排障时能说清楚"是第几步没拿到前台" ✓（不然只知道"没拿到" ✗）。
"""


class WindowError(RuntimeError):
    """窗口相关操作失败。"""


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

    _WNDENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )
    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    _user32.GetDpiForWindow.restype = wintypes.UINT
    _dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
    ]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


# ------------------------------------------------------------------ DPI


def dpi_awareness() -> str:
    """返回当前进程的 DPI 感知级别（``"per-monitor"`` / ``"system"`` / ``"unaware"`` / ``"未知"``）。

    .. note::
       为什么要关心：**非 DPI 感知的进程拿到的是被系统缩放过的逻辑坐标**，
       而 WGC / dxcam 给的是**物理像素**。在 150% 缩放的屏幕上两者差 1.5 倍，
       据此算出的点击坐标会整体错位。
    """
    if sys.platform != "win32":
        return "未知"
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        value = ctypes.c_int()
        if shcore.GetProcessDpiAwareness(None, ctypes.byref(value)) == 0:
            return {0: "unaware", 1: "system", 2: "per-monitor"}.get(value.value, "未知")
    except (OSError, AttributeError):
        pass
    try:
        if _user32.IsProcessDPIAware():
            return "system"
        return "unaware"
    except AttributeError:
        return "未知"


def ensure_dpi_awareness() -> str:
    """确保进程是 DPI 感知的，返回设置后的级别。

    幂等：已经设置过会直接返回当前级别。三级回退是为了兼容不同 Windows 版本。
    """
    if sys.platform != "win32":
        return "未知"
    current = dpi_awareness()
    if current == "per-monitor":
        return current

    # Win10 1703+：Per-Monitor V2，能正确处理跨屏不同缩放
    for attempt in (
        lambda: _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)),
        lambda: ctypes.WinDLL("shcore").SetProcessDpiAwareness(2),
        lambda: _user32.SetProcessDPIAware(),
    ):
        try:
            if attempt():
                break
        except (OSError, AttributeError, TypeError):
            continue
    return dpi_awareness()


def window_dpi(hwnd: int) -> int:
    """窗口所在显示器的 DPI（96 = 100% 缩放）。"""
    if sys.platform != "win32":
        return 96
    try:
        return int(_user32.GetDpiForWindow(wintypes.HWND(hwnd))) or 96
    except (OSError, AttributeError):
        return 96


# ------------------------------------------------------------------ 基础查询


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
    return buf.value


def window_text(hwnd: int) -> str:
    """窗口标题。"""
    if sys.platform != "win32":
        return ""
    length = int(_user32.GetWindowTextLengthW(wintypes.HWND(hwnd)))
    buf = ctypes.create_unicode_buffer(max(length + 1, 2))
    _user32.GetWindowTextW(wintypes.HWND(hwnd), buf, len(buf))
    return buf.value


def is_minimized(hwnd: int) -> bool:
    """窗口是否处于最小化状态。

    **最小化的窗口抓不到画面** —— 这是 DWM 的硬边界，不是抓屏库的问题。
    """
    if sys.platform != "win32":
        return False
    return bool(_user32.IsIconic(wintypes.HWND(hwnd)))


def _window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _dwm_frame_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """DWM 扩展边框 —— **与 WGC 画面逐像素对应**的那个矩形。

    取不到时返回 None（极少数窗口不支持，此时只能退回 GetWindowRect，
    调用方需要知道这个退化会发生）。
    """
    r = wintypes.RECT()
    hr = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
        ctypes.byref(r),
        ctypes.sizeof(r),
    )
    if hr != 0:
        return None
    return r.left, r.top, r.right, r.bottom


# ------------------------------------------------------------------ 几何


@dataclass(frozen=True)
class WindowGeometry:
    """窗口几何。

    :param x/y/width/height: **画面矩形**（DWM 扩展边框），与抓屏画面逐像素对应。
    :param frame_from_dwm: 画面矩形是否来自 DWM。
        为 ``False`` 说明 DWM 查询失败，已退化为 ``GetWindowRect`` ——
        此时画面和矩形**很可能对不齐**，坐标换算会整体偏移。
    """

    x: int
    y: int
    width: int
    height: int
    frame_from_dwm: bool = True

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.width, self.height

    def overlaps(self, other: "WindowGeometry") -> bool:
        return not (
            self.right <= other.x
            or other.right <= self.x
            or self.bottom <= other.y
            or other.bottom <= self.y
        )

    def intersection_area(self, other: "WindowGeometry") -> int:
        w = min(self.right, other.right) - max(self.x, other.x)
        h = min(self.bottom, other.bottom) - max(self.y, other.y)
        return max(0, w) * max(0, h)


@dataclass(frozen=True)
class EveClient:
    """一个 EVE 游戏客户端窗口。

    :param hwnd: 窗口句柄。
    :param character: 从标题 ``EVE - <角色名>`` 里解出的角色名。
    :param title: 原始窗口标题。
    :param geometry: 几何信息（画面矩形）。
    :param minimized: 是否最小化。**最小化时抓不到画面**。
    :param visible: 是否可见（``WS_VISIBLE``）。
    """

    hwnd: int
    character: str
    title: str
    geometry: WindowGeometry
    minimized: bool
    visible: bool

    @property
    def size(self) -> tuple[int, int]:
        """画面尺寸 ``(宽, 高)``，应等于抓到的 numpy 数组的 ``shape[:2][::-1]``。"""
        return self.geometry.width, self.geometry.height

    @property
    def capturable(self) -> bool:
        """当前是否抓得到画面。最小化的窗口抓不到。"""
        return not self.minimized

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """**画面坐标 → 屏幕坐标。**

        识别算法给出画面里的位置后，喂给硬件鼠标前必须经过这一步。
        """
        return int(round(self.geometry.x + x)), int(round(self.geometry.y + y))

    def to_local(self, sx: float, sy: float) -> tuple[int, int]:
        """屏幕坐标 → 画面坐标。"""
        return int(round(sx - self.geometry.x)), int(round(sy - self.geometry.y))

    def region_to_screen(
        self, region: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int]:
        """把画面坐标的区域 ``(x1, y1, x2, y2)`` 换算成屏幕矩形。"""
        x1, y1 = self.to_screen(region[0], region[1])
        x2, y2 = self.to_screen(region[2], region[3])
        return x1, y1, x2, y2


def _geometry(hwnd: int) -> WindowGeometry:
    frame = _dwm_frame_rect(hwnd)
    if frame is not None:
        left, top, right, bottom = frame
        return WindowGeometry(left, top, right - left, bottom - top, True)
    left, top, right, bottom = _window_rect(hwnd)
    return WindowGeometry(left, top, right - left, bottom - top, False)


# ------------------------------------------------------------------ 查找客户端


def _enum_top_level() -> list[tuple[int, str]]:
    """当前桌面所有顶层窗口 ``[(hwnd, 类名), ...]``。"""
    out: list[tuple[int, str]] = []

    @_WNDENUMPROC
    def cb(hwnd: int, _lp: int) -> bool:
        out.append((int(hwnd), _class_name(int(hwnd))))
        return True

    _user32.EnumWindows(cb, 0)
    return out


def _character_from_title(title: str) -> str:
    """从 ``"EVE - danzifeidudu1"`` 里取出 ``"danzifeidudu1"``。

    取不到时返回空串（登录前标题可能不带头像/角色名）。
    """
    if " - " not in title:
        return ""
    return title.rsplit(" - ", 1)[-1].strip()


def _to_client(hwnd: int) -> EveClient:
    title = window_text(hwnd)
    return EveClient(
        hwnd=hwnd,
        character=_character_from_title(title),
        title=title,
        geometry=_geometry(hwnd),
        minimized=is_minimized(hwnd),
        visible=bool(_user32.IsWindowVisible(wintypes.HWND(hwnd))),
    )


def find_eve_clients() -> list[EveClient]:
    """找出所有 EVE 游戏客户端，按位置排序（左上到右下）。

    按**窗口类名** ``trinityWindow`` 识别，不用进程名 —— 见模块文档。

    会自动确保 DPI 感知，否则 ``GetWindowRect`` / DWM 返回的是缩放后的逻辑坐标，
    和抓屏画面的物理像素对不上。
    """
    if sys.platform != "win32":
        return []
    ensure_dpi_awareness()
    clients = [_to_client(h) for h, cls in _enum_top_level() if cls == TRINITY_CLASS]
    # 多开时按屏幕位置排序，让顺序和"人看着屏幕从上往下数"一致，便于对照
    clients.sort(key=lambda c: (c.geometry.y, c.geometry.x))
    return clients


def find_client(character: str | None = None) -> EveClient | None:
    """按角色名找客户端；不传则返回第一个。

    角色名用**不区分大小写的前缀**匹配，方便只写一半。
    """
    clients = find_eve_clients()
    if not clients:
        return None
    if character is None:
        return clients[0]
    want = character.strip().lower()
    for c in clients:
        if c.character.lower() == want:
            return c
    for c in clients:
        if c.character.lower().startswith(want):
            return c
    return None


# ------------------------------------------------------------------ 窗口状态


def restore_window(hwnd: int, *, activate: bool = False) -> None:
    """把窗口从最小化还原。

    :param activate: 是否让它获得焦点。默认否 —— 抢焦点会打断用户。
    """
    if sys.platform != "win32":
        raise WindowError("仅支持 Windows")
    if not _user32.IsIconic(wintypes.HWND(hwnd)):
        return
    _user32.ShowWindow(
        wintypes.HWND(hwnd), _SW_RESTORE if activate else _SW_SHOWNOACTIVATE
    )


def minimize_window(hwnd: int) -> None:
    """最小化窗口。

    .. warning::
       最小化后**抓不到画面**（DWM 停止合成该窗口）。自动化过程中不要这么做。
    """
    if sys.platform != "win32":
        raise WindowError("仅支持 Windows")
    _user32.ShowWindow(wintypes.HWND(hwnd), _SW_MINIMIZE)


def raise_window(hwnd: int, *, activate: bool = False) -> None:
    """把窗口提到最前面，**保证鼠标输入能送到**。

    .. note::
       **这不是"为了好看"，而是鼠标输入能不能送到的前提。**

       实测确认过一条根本约束：**抓屏能穿透遮挡，鼠标输入不能。**

       · ``WGC`` 抓的是窗口自己的合成表面 —— 被盖住照样抓得到（已实测：
         盖板铺满时 dxcam 看到 100% 洋红、WGC 看到 0%）。
       · 但**鼠标点击会落在屏幕上最顶层的那个窗口上**。
         实测：游戏窗口被 OpenCode 盖住时，点击全部送到了 OpenCode，
         游戏里一点反应都没有（拖动 8 轮窗口纹丝不动）。

       所以多客户端自动化的核心调度动作是：**观察（谁都能看）→ 置顶 → 操作**。

    .. warning::
       实测 ``SetWindowPos(HWND_TOP)`` **会返回成功但实际提不上去**
       （前台窗口属于别的进程时被挡住）。必须用 ``HWND_TOPMOST``，代价是
       窗口会带上 ``WS_EX_TOPMOST`` 样式 —— **用完请调 :func:`drop_topmost` 撤销**，
       否则它会把所有窗口都压在下面（包括任务栏）。

    :param activate: 是否同时激活它。默认否 —— 抢焦点会打断用户。
        但有些界面不激活就不接受输入，那种情况传 ``True``。
    """
    if sys.platform != "win32":
        raise WindowError("仅支持 Windows")
    flags = _SWP_NOSIZE | _SWP_NOMOVE
    if not activate:
        flags |= _SWP_NOACTIVATE
    if not _user32.SetWindowPos(
        wintypes.HWND(hwnd), wintypes.HWND(_HWND_TOPMOST), 0, 0, 0, 0, flags
    ):
        raise WindowError(f"SetWindowPos 失败: {ctypes.get_last_error()}")


def drop_topmost(hwnd: int) -> None:
    """撤销 :func:`raise_window` 加的"总在最前"样式。"""
    if sys.platform != "win32":
        raise WindowError("仅支持 Windows")
    if not _user32.SetWindowPos(
        wintypes.HWND(hwnd), wintypes.HWND(_HWND_NOTOPMOST),
        0, 0, 0, 0, _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE,
    ):
        raise WindowError(f"SetWindowPos 失败: {ctypes.get_last_error()}")


def release_os_modifiers() -> None:
    """把**系统层**可能卡住的修饰键松开 ✓（ALT / CTRL / SHIFT / WIN ✓）

    为什么要有这个 ✗
    ----------------
    我们的"全松"走 HID（:func:`autobot.jdkey.release_all` ✓）—— 只管**自己发的**键 ✓。
    系统层卡住的修饰键它管不着 ✗：
        * 老版本抢焦点会 ``keybd_event(VK_MENU)`` 亮一下 ALT ✗（2026-10-20 已删除 ✓）
        * 用户自己按着不放的（切窗口、菜单之类 ✓）
    HID 松不掉这些 ✗ —— 补一发 OS 层的"弹起" ✓（只发 KEYUP ✓ 按错了也没有副作用 ✓）。
    """
    if sys.platform != "win32":
        return
    try:
        keyup = 0x0002
        for vk in (0x12, 0x11, 0x10, 0x5B, 0x5C):   # ALT / CTRL / SHIFT / LWIN / RWIN
            _user32.keybd_event(vk, 0, keyup, 0)
    except Exception:
        pass


def activate_client(hwnd: int | None = None, *, character: str | None = None) -> bool:
    """**把 EVE 客户端切到前台** ✓（最小化就先还原 ✓）—— 切屏热键 / CLI 共用 ✓

    对齐 **EVE-O Preview** 的 ``ActivateWindow`` ✓：它也是"先激活、最小化才还原" ✓
    （我们多一步：还原之后再激活一次 ✓ 刚还原的窗口有时拿不到焦点 ✗）。

    :param hwnd: 指定窗口 ✓；不给就现场找（多开时用 ``character`` 挑 ✓）
    :return: ``True`` = 现在它真的在前台 ✓（``False`` = 拿不到，日志会说明 ✗）
    """
    if sys.platform != "win32":
        return False
    if hwnd is None:
        client = find_client(character) if character else None
        if client is None:
            clients = find_eve_clients()
            if not clients:
                return False
            client = clients[0]
        hwnd = client.hwnd
    if not _user32.IsWindow(wintypes.HWND(hwnd)):
        return False
    if is_minimized(hwnd):
        restore_window(hwnd, activate=True)
        time.sleep(0.25)
    if ensure_foreground(hwnd):
        return True
    # 刚还原的窗口有时第一次抢不到 ✓ —— 再试一发（这里不按任何键 ✓）
    time.sleep(0.2)
    return ensure_foreground(hwnd)


def ensure_foreground(hwnd: int) -> bool:
    """确保 ``hwnd`` **真的拿到了前台焦点**（返回成功与否 ✓）

    .. important::
       ``raise_window(activate=True)`` 只发 SetWindowPos —— 在"别的进程当前占着前台"
       的时候，Windows 会**默默拒绝**这次激活 ✗（不报错 ✓ 最难查的那种）：
       实测：面板里点按钮 → 按键确实发出去了（日志 ✓ shift+f ✓），
       游戏一点反应没有 ✗ —— 因为 **HID 是真键盘，只会送到前台窗口** ✓

    这里三重保险 ✓（2026-10-20 对着 **EVE-O Preview** 的 ``WindowManager`` 对过 ✓）：

        1 先看是不是已经是前台 —— 是就直接过 ✓
        2 ``SetForegroundWindow`` + **``SetFocus``**（EVE-O 就是这么干的 ✓ ——
          对键盘来说**焦点**才是关键 ✓ 光有前台不够 ✓）
        3 再不行：``AttachThreadInput`` 挂到当前前台线程再激活 ✓
        4 再不行：``SwitchToThisWindow``（= 任务栏点一下那种切换 ✓ **不碰键盘** ✓）

    .. important::
       **不要再用"亮一下 ALT"那一招** ✗✗ —— 2026-10-20 用户："跃迁的时候又按了 alt 键" ✗。
       老代码在最后一步 ``keybd_event(0x12)`` 按下再弹起 ✓，两个问题：
         * ALT 会**弹游戏/系统的菜单** ✗（用户直接看见了 ✗）
         * 它是 **OS 层**的按键（不走 HID ✗）—— 万一在"按下"和"弹起"之间出事 ✗，
           ``release_all()``（只发 HID 报文 ✓）**松不掉它** ✗（"alt 卡住"就是这么来的 ✓）
       现在换 ``SwitchToThisWindow`` ✓：同样的效果 ✓ 一个键都不碰 ✓。
       （EVE-O Preview 源码里也**没有** ALT 这一招 ✓ 印证了 ✓）
    """
    global _LAST_FOCUS_STEP
    if sys.platform != "win32":
        return False

    u32 = _user32
    u32.GetForegroundWindow.restype = wintypes.HWND
    u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    u32.SetForegroundWindow.restype = wintypes.BOOL
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]

    def front() -> int:
        return int(u32.GetForegroundWindow() or 0)

    def same_window(f: int, h: int) -> bool:
        """前台窗口**是不是这一扇**（或它的子窗口 ✓）

        .. important::
           2026-10-21 00:08 实弹踩过 ✗：游戏明明已经在前台、点击也真的生效了 ✓
           （菜单弹出来了 ✓），``GetForegroundWindow()`` 却返回**子窗口** ✗ ->
           ``front() != hwnd`` 成立 ✗ -> 白报一条
           ``⚠️ 游戏窗口没拿到前台焦点（最后一步：failed）`` ✓ 吓人 ✓。
           所以比较时把 **GA_ROOTOWNER / GA_ROOT** 也认上 ✓（只要根是它就算成功 ✓）。
        """
        if f == h:
            return True
        try:
            u32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
            u32.GetAncestor.restype = wintypes.HWND
            for flag in (3, 2):                   # GA_ROOTOWNER=3 / GA_ROOT=2 ✓
                root = int(u32.GetAncestor(wintypes.HWND(f), flag) or 0)
                if root == h:
                    return True
        except Exception:
            pass
        return False

    def focus(h: int) -> None:
        """**设焦点** ✓ —— EVE-O Preview 也是 ``SetFocus`` + 前台一起要 ✓"""
        try:
            u32.SetFocus(wintypes.HWND(h))
        except Exception:
            pass

    if same_window(front(), int(hwnd)):
        _LAST_FOCUS_STEP = "already"
        return True

    # ① 普通激活（EVE-O Preview 的做法 ✓：SetForegroundWindow + SetFocus ✓）
    u32.SetForegroundWindow(wintypes.HWND(hwnd))
    focus(hwnd)
    if same_window(front(), int(hwnd)):
        _LAST_FOCUS_STEP = "setfg"
        return True

    # ② AttachThreadInput 之后再激活
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fg = front()
    tid_fg = int(u32.GetWindowThreadProcessId(wintypes.HWND(fg), None)) if fg else 0
    tid_me = int(kernel32.GetCurrentThreadId())
    attached = False
    ok = False
    try:
        if fg and tid_fg and tid_fg != tid_me:
            attached = bool(u32.AttachThreadInput(tid_fg, tid_me, True))
        u32.SetForegroundWindow(wintypes.HWND(hwnd))
        focus(hwnd)
        ok = same_window(front(), int(hwnd))
        if ok:
            _LAST_FOCUS_STEP = "attach"
        else:
            # ③ **换窗口顺序**（不按任何键 ✓）——
            # 老代码这里"亮一下 ALT" ✗：会弹菜单 ✗，而且是 OS 层按键、
            # HID 的 release_all 松不掉 ✗（见上面 important ✓）。
            try:
                u32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
                u32.SwitchToThisWindow(wintypes.HWND(hwnd), True)
            except Exception:
                pass
            time.sleep(0.12)
            u32.SetForegroundWindow(wintypes.HWND(hwnd))
            focus(hwnd)
            ok = same_window(front(), int(hwnd))
            _LAST_FOCUS_STEP = "switch" if ok else "failed"
    finally:
        if attached:
            u32.AttachThreadInput(tid_fg, tid_me, False)
    return ok


@contextmanager
def input_focus(hwnd: int, *, activate: bool = False) -> Iterator[None]:
    """临时把窗口提到最前，离开时撤销。

    用法::

        with input_focus(client.hwnd):
            km.move_to(sx, sy)
            km.click()

    保证鼠标输入真的送到这个窗口 —— 不用它的话，被遮挡时点击会送到
    别的窗口上，而且**不会报任何错**，只是"点了没反应"。
    """
    raise_window(hwnd, activate=activate)
    try:
        yield
    finally:
        drop_topmost(hwnd)


def window_at(x: int, y: int) -> int:
    """屏幕坐标 ``(x, y)`` 处**最顶层**的顶层窗口句柄。

    用来判断"在这个点点击能不能送到目标窗口" —— 结果不等于目标句柄，
    就说明被挡住了，点了也是点到别人身上。
    """
    if sys.platform != "win32":
        return 0

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    _user32.WindowFromPoint.argtypes = [_POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
    _user32.GetAncestor.restype = wintypes.HWND
    hwnd = _user32.WindowFromPoint(_POINT(int(x), int(y)))
    if not hwnd:
        return 0
    # GA_ROOT = 2
    return int(_user32.GetAncestor(hwnd, 2) or hwnd)


def is_clickable(client: "EveClient", x: float, y: float) -> bool:
    """目标窗口里的某个**画面坐标**处，点击能不能真的送到游戏。

    这就是"能看"和"能操作"的分界线：抓屏不需要它，点击必须要。
    """
    sx, sy = client.to_screen(x, y)
    return window_at(sx, sy) == client.hwnd


# ------------------------------------------------------------------ 遮挡分析


def find_occluders(hwnd: int, *, min_area: int = 4096) -> list[dict]:
    """找出**盖在目标窗口上面**的可见窗口，按 z 序从高到低。

    用 ``GetWindow(hwnd, GW_HWNDPREV)`` 沿 z 序向上走，而不是靠 ``EnumWindows``
    的枚举顺序 —— 后者不保证是 z 序。

    :param min_area: 重叠面积小于这个值的不算（默认 4096 像素），
        免得把边角蹭到一点的窗口也报出来。

    .. note::
       这只影响"**看**"—— 本项目用 WGC 抓窗口自身，被遮挡照样抓得到
       （已实测：盖板铺满时 dxcam 看到 100% 洋红，WGC 看到 0%）。
       这个函数主要用于**诊断**和判断哪个客户端在"最前面"。

    .. warning::
       这里只判断 **z 序 + 可见 + 几何重叠**，**不看窗口是不是透明的**。
       所以可能列出实际上不挡视线的窗口（例如 IME 的透明输入层
       ``Windows.UI.Core.CoreWindow``，它铺满全屏但看不见）。
       要判断"肉眼是否被挡"，还得结合画面内容。
    """
    if sys.platform != "win32":
        return []
    if not _user32.IsWindow(wintypes.HWND(hwnd)):
        return []

    target = _geometry(hwnd)
    out: list[dict] = []
    cur = _user32.GetWindow(wintypes.HWND(hwnd), _GW_HWNDPREV)
    while cur:
        cur_int = int(cur)
        if _user32.IsWindowVisible(wintypes.HWND(cur_int)):
            geo = _geometry(cur_int)
            area = target.intersection_area(geo)
            if area >= min_area:
                out.append({
                    "hwnd": cur_int,
                    "class": _class_name(cur_int),
                    "title": window_text(cur_int),
                    "geometry": geo,
                    "overlap_area": area,
                    "overlap_ratio": area / max(1, target.width * target.height),
                })
        cur = _user32.GetWindow(wintypes.HWND(cur_int), _GW_HWNDPREV)
    return out


def list_windows(*, visible_only: bool = True) -> list[dict]:
    """列出顶层窗口，用于诊断"到底哪个窗口是哪个"。

    返回项含 ``hwnd`` / ``class`` / ``title`` / ``geometry`` / ``visible`` / ``minimized``。
    """
    if sys.platform != "win32":
        return []
    out: list[dict] = []
    for hwnd, cls in _enum_top_level():
        visible = bool(_user32.IsWindowVisible(wintypes.HWND(hwnd)))
        if visible_only and not visible:
            continue
        out.append({
            "hwnd": hwnd,
            "class": cls,
            "title": window_text(hwnd),
            "geometry": _geometry(hwnd),
            "visible": visible,
            "minimized": is_minimized(hwnd),
        })
    return out
