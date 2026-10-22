"""JDKEY 自动键盘鼠标（AutoKeyBoard）驱动。

设备：九鼎 JDKEY 自动键鼠，USB HID，VID 0x16C0 / PID 0x0900。
本模块直接通过 HID 输出报文控制设备，不依赖官方 AutoKeyBoard.dll。

协议（逆向所得，详见 docs/protocol.md）：

    设备是 USB 复合设备，对外暴露 3 个 HID 顶层集合：

    ┌── 接口 0 (MI_00) ──┬── Col01  usage_page=0x01 usage=0x06  键盘（只读，1 字节 LED 输出报文）
    │                    └── Col02  usage_page=0x01 usage=0x02  鼠标（只读）
    └── 接口 1 (MI_01) ──────  usage_page=0xFFA0 usage=0xA2   控制通道（64 字节「输出」报文）

    所有控制命令都写往接口 1 的 64 字节输出报文：

      Report ID 占位(0x00) + 报文体(64 字节)
      = 65 字节

    键盘报文体：
      [ mode, modifiers, 0x00, k1, k2, k3, k4, k5, k6, 0x00 x 54 ]

    鼠标报文体：
      [ 0x02, buttons, dx(int8), dy(int8), 0x00, 0x00 x 59 ]

    报文体首字节即类型判别：0x02 = 鼠标，其余 = 键盘模式。
"""

from __future__ import annotations

import sys
import time
from enum import IntEnum
from typing import Iterable, Sequence

import hid

from . import cursor as _cursor
from .cursor import CursorUnsupportedError

__all__ = [
    "JDKeyError",
    "DeviceNotFound",
    "JDKeyDevice",
    "Mode",
    "Modifier",
    "MouseButton",
    "KEY",
    "KEYS",
    "build_keyboard_report",
    "build_mouse_report",
]

VID = 0x16C0
PID = 0x0900

#: 控制通道（接口 1）的 HID 顶层集合标识
CONTROL_USAGE_PAGE = 0xFFA0
CONTROL_USAGE = 0x00A2

#: 每次写出的总字节数 = 1 字节 Report ID 占位 + 64 字节报文体
REPORT_ID = 0x00
BODY_SIZE = 64
WRITE_SIZE = 1 + BODY_SIZE

#: 报文体首字节：鼠标类型判别位
TYPE_MOUSE = 0x02


class JDKeyError(RuntimeError):
    """驱动使用错误。"""


class DeviceNotFound(JDKeyError):
    """找不到（或打不开）自动键鼠设备。"""


class Mode(IntEnum):
    """键盘按键模式 —— 注意这里是「设备实际接收」的值。

    官方 AutoKeyBoard.h 的 MODE_* 宏与设备值存在错位映射，官方 DLL 内部做了转换：

        MODE_NORMAL (0) -> AUTO_100MS (0x03)
        MODE_FAST   (1) -> AUTO_10MS  (0x04)
        MODE_HUMAN  (2) -> HUMAN      (0x01)
        MODE_NAKED  (3) -> MANUAL     (0x05)
    """

    HUMAN = 0x01  #: 模拟人手按键的先后顺序
    AUTO_100MS = 0x03  #: 按下 100ms 后自动弹起（官方 MODE_NORMAL）
    AUTO_10MS = 0x04  #: 按下 10ms 后自动弹起（官方 MODE_FAST）
    MANUAL = 0x05  #: 不自动弹起，需要显式发一次「空报文」弹起（官方 MODE_NAKED）


class Modifier(IntEnum):
    """键盘修饰键位掩码，可位或组合。"""

    LCTRL = 1 << 0
    LSHIFT = 1 << 1
    LALT = 1 << 2
    LGUI = 1 << 3  #: 左 Windows 键
    RCTRL = 1 << 4
    RSHIFT = 1 << 5
    RALT = 1 << 6
    RGUI = 1 << 7


class MouseButton(IntEnum):
    """鼠标按键位掩码（状态保持，需要显式松开）。

    .. important::
       **只有这三个** ✓ —— 2026-10-20 实测（低级鼠标钩子 ``WH_MOUSE_LL`` 抓事件 ✓）：
       ``1<<3`` / ``1<<4``（标准 HID 里是 X1 后退 / X2 前进）**不是侧键** ✗ ——
       抓不到任何 ``WM_XBUTTON`` 事件 ✓；厂商头文件 ``AutoKeyBoard.h`` 也只定义了
       三个 ``FLAG_MOUSE_*`` ✓。

       更坑的是：**发这些高位会蹦出莫名其妙的左键事件** ✗（实测发 ``1<<3`` 冒出
       "左键按下" ✓、``1<<4`` 冒出"左键弹起" ✓）—— 固件不认就是未定义行为 ✗。
       所以**别往 buttons 里塞 0~7 以外的值** ✗（``release_all`` 发 0 ✓ 没问题 ✓）。
    """

    LEFT = 1 << 0
    RIGHT = 1 << 1
    MIDDLE = 1 << 2


def _mask(values: int | IntEnum | Iterable[int | IntEnum]) -> int:
    """把单个枚举值或枚举集合折叠成位掩码。"""
    if isinstance(values, (int, IntEnum)):
        return int(values)
    m = 0
    for v in values:
        m |= int(v)
    return m


# --------------------------------------------------------------------------
# 键码表（USB HID Keyboard Usage ID，与官方 AutoKeyBoard.h 的 KEY_* 宏一致）
# --------------------------------------------------------------------------

_LETTERS = "abcdefghijklmnopqrstuvwxyz"
_DIGITS = "1234567890"

KEY: dict[str, int] = {}
KEY.update({f"KEY_{c}": 4 + i for i, c in enumerate(_LETTERS)})
KEY.update({f"KEY_{c}": 30 + i for i, c in enumerate(_DIGITS)})
KEY.update(
    {
        "KEY_ENTER": 40,
        "KEY_ESC": 41,
        "KEY_BACKSPACE": 42,
        "KEY_TAB": 43,
        "KEY_SPACE": 44,
        "KEY_DASHES": 45,  # - _
        "KEY_EQUAL": 46,  # = +
        "KEY_LEFT_BR": 47,  # [ {
        "KEY_RIGHT_BR": 48,  # ] }
        "KEY_BACKSLASH": 49,  # \ |
        # 50：Keyboard Non-US # and ~，官方未定义
        "KEY_FENHAO": 51,  # ; :
        "KEY_MAOHAO": 52,  # ' "
        "KEY_DUNHAO": 53,  # ` ~
        "KEY_DOUHAO": 54,  # , <
        "KEY_DIAN": 55,  # . >
        "KEY_SLASH": 56,  # / ?
        "KEY_CAPSLK": 57,
    }
)
KEY.update({f"KEY_F{i}": 57 + i for i in range(1, 13)})
KEY.update(
    {
        "KEY_PrtSc": 70,
        "KEY_ScrLK": 71,
        "KEY_Pause": 72,
        "KEY_Insert": 73,
        "KEY_Home": 74,
        "KEY_PageUp": 75,
        "KEY_Delete": 76,
        "KEY_End": 77,
        "KEY_PageDown": 78,
        "KEY_RightArrow": 79,
        "KEY_LeftArrow": 80,
        "KEY_DownArrow": 81,
        "KEY_UpArrow": 82,
        "KEYPAD_NumLock": 83,
        "KEYPAD_BACKSLASH": 84,  # /
        "KEYPAD_XINHAO": 85,  # *
        "KEYPAD_SUB": 86,  # -
        "KEYPAD_ADD": 87,  # +
        "KEYPAD_ENTER": 88,
        "KEYPAD_1": 89,
        "KEYPAD_2": 90,
        "KEYPAD_3": 91,
        "KEYPAD_4": 92,
        "KEYPAD_5": 93,
        "KEYPAD_6": 94,
        "KEYPAD_7": 95,
        "KEYPAD_8": 96,
        "KEYPAD_9": 97,
        "KEYPAD_0": 98,
        "KEYPAD_DIAN": 99,  # .
        "KEY_POWER": 102,
        "KEY_HELP": 117,
        "KEY_MUTE": 127,
        "KEY_VOLUME_UP": 128,
        "KEY_VOLUME_DOWN": 129,
    }
)

#: 「键名 -> Usage ID」的便捷别名（小写名），例如 KEYS["a"], KEYS["enter"], KEYS["f5"]
#: 小键盘键同时提供两套名字：KEYS["keypad_1"] 与 KEYS["kp_1"]
KEYS: dict[str, int] = {}
for _k, _v in KEY.items():
    if _k.startswith("KEYPAD_"):
        _name = _k[len("KEYPAD_") :].lower()
        KEYS[f"keypad_{_name}"] = _v
        KEYS.setdefault(f"kp_{_name}", _v)
    else:
        KEYS[_k[len("KEY_") :].lower()] = _v
del _k, _v, _name


def build_keyboard_report(
    mode: Mode | int = Mode.AUTO_10MS,
    modifiers: int | Modifier | Iterable[int | Modifier] = 0,
    keys: Sequence[int] = (),
) -> bytes:
    """构造 64 字节键盘报文体。

    :param mode: 见 :class:`Mode`。
    :param modifiers: 修饰键位掩码。
    :param keys: 最多 6 个 Usage ID。
    """
    if len(keys) > 6:
        raise JDKeyError(f"一次最多按 6 个键，实际 {len(keys)} 个")
    body = bytearray(BODY_SIZE)
    body[0] = int(mode)
    body[1] = _mask(modifiers)
    for i, k in enumerate(keys):
        body[3 + i] = _usage(k)
    return bytes(body)


def build_mouse_report(
    buttons: int | MouseButton | Iterable[int | MouseButton] = 0,
    dx: int = 0,
    dy: int = 0,
    wheel: int = 0,
) -> bytes:
    """构造 64 字节鼠标报文体。``dx``/``dy`` 会被截断为低 8 位（与硬件一致）。

    :param wheel: 滚轮，**int8 有符号** ✓（正 = 向上，负 = 向下 ✓）。
        官方 DLL 里这一字节恒填 0 ✓，但设备**认它** ✓ —— 2026-10-20 又验了一遍
        （Tk 探针，窗口置顶 + 指针挪进窗口 ✓）：``+2`` -> Tk delta **+240** ✓、
        ``-2`` -> **-240** ✓、``+1`` -> **+120** ✓，**1 单位 = 1 格 = 120 delta** ✓，
        内容真的跟着滚动 ✓。要"拟人地滚"用 :meth:`JDKeyDevice.scroll` /
        :func:`autobot.human.human_scroll` ✓（拆成 1~3 格 + 停顿 ✓）。
    """
    body = bytearray(BODY_SIZE)
    body[0] = TYPE_MOUSE
    body[1] = _mask(buttons)
    body[2] = dx & 0xFF
    body[3] = dy & 0xFF
    body[4] = wheel & 0xFF
    return bytes(body)


def _usage(key: int | str) -> int:
    """把键名或键码解析成 Usage ID。"""
    if isinstance(key, str):
        name = key.lower()
        if name not in KEYS:
            raise JDKeyError(f"未知键名 {key!r}")
        return KEYS[name]
    key = int(key)
    if not 0 <= key <= 0xFF:
        raise JDKeyError(f"键码超出范围: {key}")
    return key


class JDKeyDevice:
    """JDKEY 自动键鼠设备。

    典型用法::

        with JDKeyDevice() as km:
            km.press("a", modifiers=Modifier.LSHIFT)   # Shift+A
            km.move(30, 0)
            km.click(MouseButton.LEFT)

    设备对所有调用方都是单例资源：同一时刻只应有一个实例持有它。
    """

    def __init__(self, path: bytes | None = None, *, open_timeout: float = 0.0) -> None:
        """打开设备。

        :param path: 指定 HID 接口路径；默认自动挑选控制通道（接口 1）。
        :param open_timeout: 秒；>0 时在找不到设备的情况下轮询等待。
        """
        self._dev: hid.device | None = None
        self._path = path
        # 当前按住的鼠标键（位掩码）。move() 必须把它带上 ——
        # 否则一移动就等于松开了按键，拖拽会完全失效。
        self._held: int = 0
        self._open(open_timeout)

    # ------------------------------------------------------------------ 打开

    @staticmethod
    def enumerate() -> list[dict]:
        """列出设备的所有 HID 接口。"""
        return list(hid.enumerate(VID, PID))

    @classmethod
    def _pick_path(cls) -> bytes:
        """挑出控制通道：优先接口 1（供应商自定义集合，64 字节输出报文）。"""
        ifaces = cls.enumerate()
        if not ifaces:
            raise DeviceNotFound(
                f"未找到设备 VID=0x{VID:04X} PID=0x{PID:04X}；请确认 USB 已插好"
            )
        for d in ifaces:
            if (
                d.get("usage_page") == CONTROL_USAGE_PAGE
                and d.get("usage") == CONTROL_USAGE
            ):
                return d["path"]
        # 兜底：接口号 1，或第一个
        for d in ifaces:
            if d.get("interface_number") == 1:
                return d["path"]
        return ifaces[0]["path"]

    def _open(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        last_err: Exception | None = None
        while True:
            path = self._path or self._pick_path()
            dev = hid.device()
            try:
                dev.open_path(path)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if time.monotonic() >= deadline:
                    raise DeviceNotFound(f"打开 HID 接口失败: {exc}") from exc
                time.sleep(0.2)
                continue
            self._dev, self._path = dev, path
            return

    def close(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            finally:
                self._dev = None

    def __enter__(self) -> "JDKeyDevice":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @property
    def is_open(self) -> bool:
        return self._dev is not None

    @property
    def path(self) -> bytes | None:
        """当前使用的 HID 接口路径。"""
        return self._path

    # ------------------------------------------------------------------ 收发

    def _write_body(self, body: bytes) -> None:
        """写入 64 字节报文体（自动补 Report ID 占位）。"""
        if self._dev is None:
            raise JDKeyError("设备未打开")
        if len(body) != BODY_SIZE:
            raise JDKeyError(f"报文体必须是 {BODY_SIZE} 字节，实际 {len(body)}")
        written = self._dev.write(bytes([REPORT_ID]) + body)
        if written != WRITE_SIZE:
            raise JDKeyError(f"写入失败：期望 {WRITE_SIZE} 字节，实际 {written}")

    # ------------------------------------------------------------------ 键盘

    def keyboard(
        self,
        mode: Mode | int = Mode.AUTO_10MS,
        modifiers: int | Modifier | Iterable[int | Modifier] = 0,
        keys: Sequence[int | str] = (),
    ) -> None:
        """发送一次键盘报文。

        :param mode: 见 :class:`Mode`。
        :param modifiers: 修饰键位掩码，可以是 :class:`Modifier` 或其集合。
        :param keys: 最多 6 个键，取 Usage ID 或 :data:`KEYS` 里的名字。
        """
        self._write_body(
            build_keyboard_report(mode, modifiers, [_usage(k) for k in keys])
        )

    def key_down(
        self,
        key: int | str,
        modifiers: int | Modifier | Iterable[int | Modifier] = 0,
    ) -> None:
        """按下并**保持**（MODE_MANUAL），需自行调用 :meth:`key_up`。"""
        self.keyboard(Mode.MANUAL, modifiers, [key])

    def key_up(self) -> None:
        """全部弹起（发一次全 0 键盘报文）。"""
        self.keyboard(Mode.MANUAL, 0, [])

    def press(
        self,
        key: int | str,
        modifiers: int | Modifier | Iterable[int | Modifier] = 0,
        *,
        mode: Mode | int = Mode.AUTO_10MS,
        hold: float | None = None,
    ) -> None:
        """按一次键并弹起。

        :param hold: 仅 ``mode=Mode.MANUAL`` 时有意义；保持的秒数。
        """
        if hold is None:
            self.keyboard(mode, modifiers, [key])
        else:
            self.key_down(key, modifiers)
            time.sleep(hold)
            self.key_up()

    def hotkey(
        self,
        *keys: int | str,
        modifiers: int | Modifier | Iterable[int | Modifier] = 0,
        mode: Mode | int = Mode.AUTO_10MS,
    ) -> None:
        """同按多个键（最多 6 个），例如 ``hotkey("KEY_LCTRL", "KEY_LSHIFT", "KEY_ESC")``。"""
        self.keyboard(mode, modifiers, list(keys))

    def modifier_down(self, *mods: Modifier | int) -> None:
        """**按住**修饰键（Ctrl / Shift / Alt / Win）并保持。

        .. important::
           必须用 ``Mode.MANUAL`` —— 其他模式会**自动弹起**。
           实测：``MANUAL`` 下发的 Ctrl 能保持住，之后点鼠标就是 Ctrl+单击；
           ``AUTO_10MS`` 发同样的报文，点下去只算普通左键（实测确认）。

           用法（Ctrl+单击多选）::

               km.modifier_down(Modifier.LCTRL)
               try:
                   for row in rows:
                       km.move_to(*screen_of(row))
                       km.click()
               finally:
                   km.modifier_up()
        """
        value = 0
        for m in mods:
            value |= int(m)
        self.keyboard(Mode.MANUAL, value, [])

    def modifier_up(self) -> None:
        """松开所有修饰键。"""
        self.keyboard(Mode.MANUAL, 0, [])
    def type_text(self, text: str, *, interval: float = 0.03) -> None:
        """以自动弹起模式输入一段可见 ASCII 文本。

        非 ASCII 字符会被跳过（HID 键盘无法直接输入，需配合剪贴板）。
        """
        shift = int(Modifier.LSHIFT)
        for ch in text:
            key, mods = _char_to_key(ch)
            if key is None:
                continue
            self.keyboard(Mode.AUTO_10MS, mods, [key])
            time.sleep(interval)

    # ------------------------------------------------------------------ 鼠标

    def mouse(self, buttons: int | MouseButton | Iterable[int | MouseButton] = 0,
              dx: int = 0, dy: int = 0, wheel: int = 0) -> None:
        """发送一次鼠标报文。

        .. warning::
           设备只接受 **int8** 位移，``dx``/``dy`` 会被截断到低 8 位再当有符号数解释，
           所以 ``+128`` 会变成 ``-128``。大位移请用 :meth:`move`。

        .. warning::
           ``buttons`` 是**状态**而非事件：按下后不再次发送就不会弹起。

           本方法会记下这个状态（:attr:`held_buttons`），
           后续 :meth:`move` 发的报文会自动带上它 —— 这是拖拽能成立的前提。

        .. warning::
           ``wheel`` 对应报文体第 5 字节，**官方 DLL 里恒为 0、协议未定义**。
           在 ``scripts/test_wheel.py`` 验证出结论之前别在正式流程里用它。
        """
        self._held = int(buttons)
        self._write_body(build_mouse_report(buttons, dx, dy, wheel))

    def move(self, dx: int, dy: int, *, step_delay: float = 0.0) -> None:
        """相对移动鼠标，自动把超出 ±127 的位移拆成多步。

        **会保持当前按住的鼠标键**（:attr:`held_buttons`）——
        所以 ``button_down()`` 之后调它可以拖拽。

        .. note::
           这是**开环**移动：报文里写的位移不等于屏幕像素（受 Windows
           指针加速影响）。需要落到确定坐标请用 :meth:`move_to`。

        .. note::
           早先这里写的是 ``self.mouse(0, sx, sy)`` —— 每发一个移动报文
           就把按键状态清零，于是 ``button_down()`` 之后一移动就等于松开了，
           **拖拽整个不成立**，而且不报任何错（只是窗口不动）。
        """
        for sx, sy in _split_move(dx, dy):
            self.mouse(self._held, sx, sy)
            if step_delay:
                time.sleep(step_delay)

    def _await_settled(
        self,
        before: tuple[int, int] | None,
        *,
        interval: float = 0.005,
        effect_timeout: float = 0.15,
        stable_timeout: float = 0.4,
    ) -> tuple[int, int]:
        """等待光标落定后返回位置。

        分两个阶段，缺一不可：

        1. **确认位移生效**：报文从我们写出到光标真正移动是异步的，
           若不等就连续读两次，很容易读到「两次相同的旧位置」而误判为稳定。
           所以先等到位置与 ``before`` 不同。
        2. **确认已稳定**：再等到连续两次读数一致。

        ``before`` 为 None 时跳过第 1 阶段。
        """
        prev = _cursor.position()
        if before is not None and prev != before:
            pass  # 位移已经生效
        elif before is not None:
            # 等位移生效（撞到屏幕边缘时可能一直不生效，靠超时退出）
            deadline = time.monotonic() + effect_timeout
            while time.monotonic() < deadline:
                time.sleep(interval)
                cur = _cursor.position()
                if cur != before:
                    prev = cur
                    break
                prev = cur
        # 等稳定
        deadline = time.monotonic() + stable_timeout
        while time.monotonic() < deadline:
            time.sleep(interval)
            cur = _cursor.position()
            if cur == prev:
                return cur
            prev = cur
        return prev

    def move_to(
        self,
        x: int,
        y: int,
        *,
        tolerance: int = 2,
        max_steps: int = 60,
        settle: float = 0.005,
        max_step: int = 80,
        initial_gain: float = 0.6,
    ) -> int:
        """**闭环**把光标移到屏幕坐标 ``(x, y)``，返回实际用掉的步数。

        设备只能做相对移动，且系统会对位移做指针加速（非线性、与速度相关），
        因此绝对定位只能靠「移动 → 读回位置 → 修正」迭代收敛。

        算法要点：

        - **等位置落定**：报文生效是异步的，直接读会读到滞后值，
          所以每次判断前都先确认位移生效、再确认稳定（见 :meth:`_await_settled`）。
        - **单步幅度**（``max_step``）：位移越大放大越明显（非线性），
          所以不能一味求大；但太小又要走很多步。
          实测 ``max_step=80`` 在加速开/关两种系统设置下都稳定在 ~88ms，
          比 30 快约 40%（见 ``scripts/test_move_to_params.py``）。
        - **自适应阻尼**：一旦发现某步没让距离变小（过冲了），
          就把 ``gain`` 减半，逐步逼近而不再振荡。

        :param tolerance: 允许的最终误差（像素）。
        :param max_steps: 最大迭代次数；到上限仍未收敛就返回该值。
        :param settle: 判断落定时的轮询间隔（秒）。
        :param max_step: 单次报文的位移上限（≤127）。默认 80，实测较优。
        :param initial_gain: 初始阻尼系数（0~1）。
        """
        if not _cursor.is_supported():
            raise CursorUnsupportedError(
                f"move_to 需要读取光标位置，当前平台 {sys.platform} 不支持"
            )
        gain = initial_gain
        prev_dist: int | None = None
        pos = self._await_settled(None, interval=settle)
        for step in range(1, max_steps + 1):
            cx, cy = pos
            ex, ey = x - cx, y - cy
            dist = max(abs(ex), abs(ey))
            if dist <= tolerance:
                return step - 1
            if prev_dist is not None and dist >= prev_dist:
                gain = max(gain * 0.5, 0.06)  # 没变好 → 过冲，收敛阻尼
            prev_dist = dist
            self.mouse(
                0,
                _axis_step(ex, gain, max_step),
                _axis_step(ey, gain, max_step),
            )
            pos = self._await_settled(pos, interval=settle)
        return max_steps

    def move_to_start(self, *, steps: int = 1) -> None:
        """把指针尽量推到屏幕左上角（用于相对定位前的归零）。"""
        for _ in range(steps):
            self.move(-127, -127)

    def click(
        self,
        button: MouseButton = MouseButton.LEFT,
        *,
        hold: float = 0.05,
    ) -> None:
        """按下并松开一个鼠标键。**不影响其他已按住的键。**"""
        pressed = self._held | int(button)
        self.mouse(pressed)
        time.sleep(hold)
        self.mouse(pressed & ~int(button))

    @property
    def held_buttons(self) -> int:
        """当前按住的鼠标键（位掩码）。"""
        return self._held

    def button_down(self, button: MouseButton = MouseButton.LEFT) -> None:
        """按下鼠标键并保持。之后调 :meth:`move` / :meth:`move_to` 就是拖拽。"""
        self.mouse(self._held | int(button))

    def button_up(self) -> None:
        """松开所有鼠标键。"""
        self.mouse(0)

    def drag_to(
        self,
        x: int,
        y: int,
        *,
        button: MouseButton = MouseButton.LEFT,
        hold: float = 0.15,
    ) -> None:
        """**按住**鼠标键拖到绝对坐标（拖窗口、拖物品、拖航线都用它）。

        :param hold: 按下之后、开始移动之前的停顿。太短的话有些界面
            会把"按下"和"移动"当成两次独立事件，不认这是拖拽。
        """
        self.button_down(button)
        try:
            time.sleep(hold)
            self.move_to(x, y)
        finally:
            self.button_up()

    def scroll(self, notches: int, *, step_delay: float = 0.012) -> None:
        """滚轮滚动 ``notches`` 格。**正 = 向上，负 = 向下。**

        .. note::
           协议里滚轮那一字节官方 DLL **恒填 0**，文档原本记着"未验证"。
           现在验证过了（见 ``scripts/test_wheel.py``）：

           · 它是普通的 **int8 有符号**值，写 ``-1``（字节 ``0xFF``）就是向下滚一格
           · **1 单位 = 1 格 = 标准鼠标的 120 delta**（用 Tk 探针量的）

           单次报文最多 ±127 格，超了会自动拆成多次。
        """
        if notches == 0:
            return
        remaining = int(notches)
        while remaining:
            step = max(-127, min(127, remaining))
            self.mouse(self._held, 0, 0, wheel=step & 0xFF)
            remaining -= step
            if remaining and step_delay:
                time.sleep(step_delay)

    # ------------------------------------------------------------------ 拟人化

    def move_human(self, dx: int, dy: int, **kw) -> None:
        """以拟人轨迹做相对移动（弯曲路径 + 变速 + 抖动）。见 :mod:`autobot.human`。"""
        from .human import human_move

        human_move(self, dx, dy, **kw)

    def move_to_human(self, x: int, y: int, *, tolerance: int = 12, **kw) -> int:
        """拟人地移动到绝对坐标，返回最终误差（像素）。"""
        from .human import human_move_to

        return human_move_to(self, x, y, tolerance=tolerance, **kw)

    def click_human(self, button: MouseButton = MouseButton.LEFT, **kw) -> None:
        """拟人点击：按下前停顿、按住时长随机、松手后偶尔带尾动。"""
        from .human import human_click

        human_click(self, button, **kw)

    def type_human(self, text: str, **kw) -> None:
        """拟人打字：击键间隔不等、按键时长随机、偶发停顿。"""
        from .human import human_type

        human_type(self, text, **kw)

    # ------------------------------------------------------------------ 工具


def _axis_step(delta: int, gain: float, max_step: int = 30) -> int:
    """单轴步进量：按 gain 阻尼、限制幅度，且不能因取整变成 0。

    限制单步幅度很重要：系统的指针加速是非线性的，位移越大放大越狠，
    小步长的响应更接近线性、更可预测。
    """
    if delta == 0:
        return 0
    limit = max(1, min(127, max_step))
    step = int(round(delta * gain))
    if step == 0:
        step = 1 if delta > 0 else -1
    return max(-limit, min(limit, step))


def _split_move(dx: int, dy: int) -> list[tuple[int, int]]:
    """把任意位移拆成若干 (±127 以内) 的步进。"""
    steps = max(1, (abs(dx) + 126) // 127, (abs(dy) + 126) // 127)
    out: list[tuple[int, int]] = []
    rem_x, rem_y = dx, dy
    for i in range(steps):
        n = steps - i
        sx, sy = rem_x // n, rem_y // n
        out.append((sx, sy))
        rem_x -= sx
        rem_y -= sy
    return out


_SHIFT_CHARS = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
    "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
    "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\",
    ":": ";", '"': "'", "~": "`", "<": ",", ">": ".", "?": "/",
}
#: 无需 Shift 的可见字符 -> KEYS 中的键名
_UNSHIFTED = {**{c: c for c in "abcdefghijklmnopqrstuvwxyz1234567890"}}
_UNSHIFTED.update(
    {
        " ": "space",
        "-": "dashes",
        "=": "equal",
        "[": "left_br",
        "]": "right_br",
        "\\": "backslash",
        ";": "fenhao",
        "'": "maohao",
        "`": "dunhao",
        ",": "douhao",
        ".": "dian",
        "/": "slash",
    }
)


def _char_to_key(ch: str) -> tuple[int | None, int]:
    """把单个字符映射为 (Usage ID, 修饰键掩码)。"""
    if ch in _UNSHIFTED:
        name = _UNSHIFTED[ch]
        return KEYS[name], 0
    if ch in _SHIFT_CHARS:
        base = _SHIFT_CHARS[ch]
        return KEYS[_UNSHIFTED[base]], int(Modifier.LSHIFT)
    if ch.isupper():
        return KEYS[ch.lower()], int(Modifier.LSHIFT)
    return None, 0

def release_all(km: "JDKeyDevice", *, rounds: int = 3, gap: float = 0.03) -> None:
    """**全松**：键盘修饰键 + 鼠标键，**连发几遍** ✓

    .. important::
       一遍**不够** ✗ —— 2026-10-20 实测：面板里点完「开防御装备」（alt+f1 / alt+f2）
       之后用户反馈"alt 好像没松开" ✓。原因就是这个设备**偶发丢一个"松开"包** ✗
       （代码里早就记着这条："HID 偶发丢一个松开包就会卡住" ✓），
       而关闭面板 / 应急 release / 每次按键的兜底**都只发了一遍** ✗。

       松错没有代价 ✓，卡住代价很大 ✗（修饰键卡着 = 之后所有点击都变成
       Alt+单击 / Ctrl+单击 ✗）。所以：**关键路径一律发多遍** ✓。
    """
    for i in range(max(1, rounds)):
        try:
            km.keyboard(Mode.MANUAL, 0, [])
            km.mouse(0)
        except Exception:
            pass
        if gap and i + 1 < rounds:
            time.sleep(gap)
