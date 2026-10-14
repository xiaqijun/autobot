"""对真实设备做功能自测（会真的按键 / 移动鼠标，运行期间请勿操作键鼠）。

验证项：
  1. 鼠标相对移动与位移拆分（超 ±127 自动分步）
  2. 鼠标按键按下 / 松开（状态保持特性）
  3. 键盘按下 / 弹起（用 GetAsyncKeyState 从系统层面确认）
  4. 各 mode 的自动弹起时长（验证逆向出的模式映射）

测试会把光标移回原位，并把键盘输入聚焦到一个临时窗口里。
"""

from __future__ import annotations

import ctypes
import time
import tkinter as tk
from ctypes import wintypes

from autobot.jdkey import JDKeyDevice, Mode, MouseButton


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL

SAFE_ORIGIN = (200, 200)  # 测试用起点，保证向右有足够空间

VK = {
    "a": 0x41,
    "b": 0x42,
    "lshift": 0xA0,
    "lctrl": 0xA2,
}


def pointer_settings() -> str:
    """读取系统指针速度 / 加速设置，用于解释鼠标位移被放大的现象。"""
    class MOUSEKEYS(ctypes.Structure):
        _fields_ = [("iThreshold1", wintypes.UINT),
                    ("iThreshold2", wintypes.UINT),
                    ("iAcceleration", wintypes.UINT)]

    SPI_GETMOUSE, SPI_GETMOUSESPEED = 0x0003, 0x0070
    mk = MOUSEKEYS()
    speed = ctypes.c_int()
    user32.SystemParametersInfoW(SPI_GETMOUSE, 0, ctypes.byref(mk), 0)
    user32.SystemParametersInfoW(SPI_GETMOUSESPEED, 0, ctypes.byref(speed), 0)
    accel = "开" if mk.iAcceleration else "关"
    return (f"指针速度={speed.value}/20，加速={accel}"
            f"（阈值 {mk.iThreshold1}/{mk.iThreshold2}，倍率 {mk.iAcceleration}）")


def cursor() -> tuple[int, int]:
    p = POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def is_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def wait_state(vk: int, want: bool, timeout: float = 1.0) -> float | None:
    """等待按键进入指定状态，返回耗时（秒）；超时返回 None。"""
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        if is_down(vk) is want:
            return time.perf_counter() - t0
        time.sleep(0.0005)
    return None


results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def test_mouse(km: JDKeyDevice) -> None:
    print("\n=== 1/4 鼠标移动 ===")
    print(f"    系统设置: {pointer_settings()}")
    print("    注意：Windows 会对 HID 相对位移做指针加速，实际位移通常大于报文值")

    # 把光标放到安全起点，避免撞到屏幕边缘导致位移被裁剪
    user32.SetCursorPos(*SAFE_ORIGIN)
    time.sleep(0.08)
    x0, y0 = cursor()
    print(f"    测试起点: ({x0}, {y0})")

    km.move(40, 25)
    time.sleep(0.15)
    dx, dy = cursor()[0] - x0, cursor()[1] - y0
    check("鼠标位移方向正确", dx > 0 and dy > 0,
          f"发送 (+40, +25) → 实际 (+{dx}, +{dy})，系统放大 {dx / 40:.2f}x / {dy / 25:.2f}x")

    # 验证「大位移自动拆分」忠实性：同样起点下，一次 move(300) 应等价于三次 mouse(100)
    user32.SetCursorPos(*SAFE_ORIGIN)
    time.sleep(0.08)
    xa = cursor()[0]
    km.move(300, 0)
    time.sleep(0.25)
    one_call = cursor()[0] - xa

    user32.SetCursorPos(*SAFE_ORIGIN)
    time.sleep(0.08)
    xb = cursor()[0]
    for _ in range(3):
        km.mouse(0, 100, 0)  # 不 sleep，保持与内部拆分相同的节奏
    time.sleep(0.25)
    three_calls = cursor()[0] - xb

    check("拆分与原语义等价", abs(one_call - three_calls) <= 3,
          f"move(300) → {one_call}，3×mouse(100) → {three_calls}")
    check("超出 ±127 的位移能一次走完", one_call > 0,
          f"单次 move(300, 0) 实际移动 {one_call} 像素（未截断成 -128）")


def test_mouse_buttons(km: JDKeyDevice) -> None:
    print("\n=== 2/4 鼠标按键（状态保持） ===")
    vk_lbtn = 0x01  # VK_LBUTTON
    km.button_down(MouseButton.LEFT)
    time.sleep(0.05)
    check("左键按下并保持", is_down(vk_lbtn), f"GetAsyncKeyState(左键)={is_down(vk_lbtn)}")

    km.button_up()
    t = wait_state(vk_lbtn, False, 1.0)
    check("左键松开", t is not None, f"释放耗时 {t * 1000:.1f}ms" if t else "超时未松开")

    # 中键、右键
    for name, btn, vk in (("右键", MouseButton.RIGHT, 0x02), ("中键", MouseButton.MIDDLE, 0x04)):
        km.button_down(btn)
        time.sleep(0.05)
        down = is_down(vk)
        km.button_up()
        time.sleep(0.05)
        up = not is_down(vk)
        check(f"{name}按下/松开", down and up, f"按下={down} 松开={up}")


def test_keyboard(km: JDKeyDevice) -> None:
    print("\n=== 3/4 键盘按下 / 弹起 ===")
    km.key_down("a")
    t = wait_state(VK["a"], True, 1.0)
    check("手动模式按下保持", t is not None, f"按下耗时 {t * 1000:.1f}ms" if t else "超时未按下")

    time.sleep(0.2)
    still = is_down(VK["a"])
    check("手动模式不会自动弹起", still, f"200ms 后仍按下={still}")

    km.key_up()
    t = wait_state(VK["a"], False, 1.0)
    check("手动模式弹起", t is not None, f"弹起耗时 {t * 1000:.1f}ms" if t else "超时未弹起")

    # 修饰键：Shift + b
    km.keyboard(Mode.MANUAL, 0x02, ["b"])  # FLAG_SHIFT_LEFT
    time.sleep(0.05)
    sh, b = is_down(VK["lshift"]), is_down(VK["b"])
    km.keyboard(Mode.MANUAL, 0, [])
    time.sleep(0.05)
    check("Shift+b 组合键", sh and b, f"按下时 Shift={sh} b={b}")
    time.sleep(0.1)


def test_modes(km: JDKeyDevice) -> None:
    print("\n=== 4/4 各 mode 的自动弹起时长 ===")
    expect = {
        Mode.AUTO_10MS: 0.010,
        Mode.AUTO_100MS: 0.100,
    }
    for mode, want in expect.items():
        # 先确保是弹起状态
        km.keyboard(Mode.MANUAL, 0, [])
        time.sleep(0.05)

        km.keyboard(mode, 0, ["a"])
        t0 = time.perf_counter()
        if wait_state(VK["a"], True, 0.5) is None:
            check(f"mode=0x{mode:02X} 自动弹起", False, "键未按下")
            continue
        t_up = wait_state(VK["a"], False, 1.0)
        dur = (time.perf_counter() - t0)
        ok = t_up is not None and abs(dur - want) < max(0.05, want * 0.6)
        check(f"mode=0x{mode:02X} 自动弹起", ok,
              f"实测保持 {dur * 1000:.0f}ms，期望 ≈{want * 1000:.0f}ms")
        time.sleep(0.15)


def main() -> None:
    origin = cursor()  # 记住用户原本的光标位置，测试结束后还原

    # 建一个窗口并抢焦点，避免测试按键落到用户正在用的窗口里
    root = tk.Tk()
    root.title("autobot 自测 - 键鼠输入会落在这里")
    root.geometry("380x90+80+80")
    label = tk.Label(root, text="autobot 自测中…", font=("Segoe UI", 11))
    label.pack(expand=True)
    root.attributes("-topmost", True)
    root.lift()
    root.focus_force()
    root.update()

    with JDKeyDevice() as km:
        print(f"设备已打开，控制通道:\n    {km.path!r}\n")
        time.sleep(0.3)
        try:
            test_mouse(km)
            test_mouse_buttons(km)
            test_keyboard(km)
            test_modes(km)
        finally:
            km.keyboard(Mode.MANUAL, 0, [])
            km.mouse(0)
            user32.SetCursorPos(*origin)

    root.destroy()

    print("\n" + "=" * 62)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"结果：{passed}/{len(results)} 通过")
    for name, ok, detail in results:
        if not ok:
            print(f"  FAIL {name}: {detail}")


if __name__ == "__main__":
    main()
