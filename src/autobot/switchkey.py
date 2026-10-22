"""全局切屏热键 —— 一把键把 EVE 客户端切到前台 ✓

做法和 **EVE-O Preview 一样** ✓（``Hotkeys/HotkeyHandler.cs`` ✓）：
``RegisterHotKey`` 注册一个系统级组合键 ✓ -> 系统把 ``WM_HOTKEY`` 投递到
**注册它的那个线程** ✓ -> 那个线程跑消息循环接住 ✓ -> 干活 ✓。

为什么不用键盘钩子（``SetWindowsHookEx``）✗
-------------------------------------------
钩子要进**每一个**按键的路径 ✓，被安全软件盯得紧 ✗，写错还容易把输入吃掉 ✗。
``RegisterHotKey`` 是系统提供的正路 ✓：只拦你注册的那一个组合 ✓，
`Alt+Tab`、游戏里的键一概不碰 ✓，也不需要管理员权限 ✓。

注意（踩过就知道 ✓）
--------------------
* ``RegisterHotKey(hwnd=None, ...)`` 注册到**当前线程**的消息队列 ✓ ——
  所以必须在**开热键的那个线程**里跑 ``GetMessage`` ✓，不能换到别的线程 ✗。
* 组合键被别的程序占了 -> ``RegisterHotKey`` 直接返回 False ✓（不抛 ✗）——
  这时**别崩** ✗，日志说一声就行 ✓。
"""

from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes

__all__ = ["MOD_ALT", "MOD_CONTROL", "MOD_SHIFT", "MOD_WIN", "WM_HOTKEY",
           "parse_spec", "GlobalHotkey"]

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
"""``RegisterHotKey`` 的修饰键位 ✓（和 EVE-O Preview 里那几个常量一样 ✓）"""

WM_HOTKEY = 0x0312
"""系统投递"热键被按了"的消息号 ✓"""

MOD_NAMES = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "control": MOD_CONTROL,
             "shift": MOD_SHIFT, "win": MOD_WIN, "super": MOD_WIN}

VK_NAMES: dict[str, int] = {}
for _i in range(1, 25):                       # F1~F24
    VK_NAMES[f"f{_i}"] = 0x6F + _i
for _c in "0123456789":                       # 0~9
    VK_NAMES[_c] = 0x30 + int(_c)
for _c in "abcdefghijklmnopqrstuvwxyz":       # A~Z
    VK_NAMES[_c] = 0x41 + (ord(_c) - ord("a"))
VK_NAMES.update({
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B,
    "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21,
    "pagedown": 0x22, "pause": 0x13, "`": 0xC0,
})


def parse_spec(spec: str) -> tuple[int, int]:
    """``"alt+f9"`` -> ``(MOD_ALT, VK_F9)`` ✓

    >>> parse_spec("alt+f9")
    (1, 120)
    >>> parse_spec("ctrl+shift+f12")
    (6, 123)
    """
    mods = 0
    key = ""
    parts = [p.strip().lower() for p in str(spec or "").replace(" ", "").split("+")]
    for part in parts:
        if not part:
            continue
        if part in MOD_NAMES:
            mods |= MOD_NAMES[part]
        else:
            key = part
    if not key:
        raise ValueError(f"热键里没认到主键：{spec!r}")
    if key not in VK_NAMES:
        raise ValueError(f"认不出这个键：{key!r}（支持 F1~F24 / 字母 / 数字 / 少数几个 ✓）")
    if not mods:
        raise ValueError(f"热键必须带修饰键（alt/ctrl/shift/win）：{spec!r}")
    return mods, VK_NAMES[key]


class GlobalHotkey:
    """系统级热键 ✓ —— ``start()`` 之后按组合键就回调 ✓（线程里跑 ✓）

    :param spec: ``"alt+f9"`` 这种组合 ✓
    :param callback: 按下时调用（**在热键线程里** ✓ —— 别在里面碰 Tk ✗）
    """

    def __init__(self, spec: str, callback):
        self.spec = spec
        self.callback = callback
        self.mods, self.vk = parse_spec(spec)
        self.ok = False
        self._tid = 0
        self._thread: threading.Thread | None = None

    # ---------------- 线程里的消息循环 ----------------

    def _run(self) -> None:
        k32 = ctypes.windll.kernel32
        u32 = ctypes.windll.user32
        u32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int,
                                       ctypes.c_uint, ctypes.c_uint]
        u32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG),
                                    wintypes.HWND, ctypes.c_uint, ctypes.c_uint]

        self._tid = int(k32.GetCurrentThreadId())
        if not u32.RegisterHotKey(None, 1, self.mods, self.vk):
            # 被别人占了 / 组合不合法 ✓ —— 不抛 ✗，让调用方打日志 ✓
            self.ok = False
            return
        self.ok = True
        msg = wintypes.MSG()
        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            try:
                u32.UnregisterHotKey(None, 1)
            except Exception:
                pass

    # ---------------- 开 / 关 ----------------

    def start(self, *, wait: float = 1.0) -> bool:
        """开起来 ✓ -> ``True`` = 注册成功 ✓（``False`` = 组合被占了 / 平台不对 ✗）"""
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"hotkey-{self.spec}")
        self._thread.start()
        self._thread.join(timeout=wait)       # 等它注册完 ✓（失败会立刻返回 ✓）
        return self.ok and self._thread.is_alive()

    def stop(self) -> None:
        """关掉 ✓（``WM_QUIT`` 让消息循环退出 ✓ -> 循环里自己注销 ✓）"""
        if sys.platform != "win32" or not self._tid:
            return
        try:
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)
        except Exception:
            pass
        self.ok = False
