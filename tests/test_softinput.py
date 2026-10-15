"""``autobot.softinput`` 的单元测试。

只测**不依赖真实窗口**的部分 —— 报文打包和参数校验。
真机行为（EVE 认不认这些消息）由 ``scripts/test_postmessage3.py``
和 ``scripts/test_rclick.py`` 验证。
"""

from __future__ import annotations

import ctypes

import pytest

from autobot.softinput import (
    MK_LBUTTON,
    MK_MBUTTON,
    MK_RBUTTON,
    WM_CONTEXTMENU,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MBUTTONDOWN,
    WM_MOUSEMOVE,
    WM_RBUTTONDOWN,
    WM_RBUTTONUP,
    _BUTTONS,
    pack_lparam,
    post_click,
    post_mouse,
)

# ---------------------------------------------------------------- lParam 打包


def test_pack_lparam_layout() -> None:
    """低 16 位是 x、高 16 位是 y —— 搞反了点击就会落在镜像位置上。"""
    lp = pack_lparam(0x01C5, 0x00AD)
    assert lp & 0xFFFF == 0x01C5
    assert (lp >> 16) & 0xFFFF == 0x00AD


def test_pack_lparam_zero() -> None:
    assert pack_lparam(0, 0) == 0


def test_pack_lparam_known_value() -> None:
    """实测用过的一对真实坐标（画面 454,204 → 客户区 453,173）。"""
    assert pack_lparam(453, 173) == 0x00AD01C5


def test_pack_lparam_masks_to_16_bits() -> None:
    """超出 16 位的部分要被截掉而不是溢出到另一半。"""
    assert pack_lparam(0x10000 + 7, 0x10000 + 9) == pack_lparam(7, 9)


def test_pack_lparam_roundtrip() -> None:
    for x, y in [(0, 0), (1, 1), (640, 480), (1921, 1040), (65535, 65535)]:
        lp = pack_lparam(x, y)
        assert (lp & 0xFFFF, (lp >> 16) & 0xFFFF) == (x, y)


# ---------------------------------------------------------------- 按键表


def test_button_table_covers_three_buttons() -> None:
    assert set(_BUTTONS) == {"left", "right", "middle"}


def test_button_table_messages_and_flags() -> None:
    assert _BUTTONS["left"] == ("left", WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON)
    assert _BUTTONS["right"][1] == WM_RBUTTONDOWN
    assert _BUTTONS["right"][3] == MK_RBUTTON
    assert _BUTTONS["middle"][1] == WM_MBUTTONDOWN
    assert _BUTTONS["middle"][3] == MK_MBUTTON


def test_unknown_button_raises_before_sending_anything() -> None:
    """参数错就该当场报错，而不是静默什么都没发。"""
    with pytest.raises(ValueError, match="未知按键"):
        post_click(0, 0, 0, button="wheel")


def test_unknown_button_error_lists_valid_choices() -> None:
    with pytest.raises(ValueError) as exc:
        post_click(0, 0, 0, button="nope")
    assert "left" in str(exc.value) and "right" in str(exc.value)


# ---------------------------------------------------------------- 实际投递


def test_post_mouse_returns_bool_and_never_raises() -> None:
    """投递失败只返回 False，不抛异常 —— 调用方可能只是窗口刚关掉。"""
    assert isinstance(post_mouse(0xDEADBEEF, WM_MOUSEMOVE, 0, 0), bool)


def test_hwnd_zero_posts_to_thread_not_nowhere() -> None:
    """``hwnd=0`` 不是"发不出去"，而是**发到当前线程的消息队列**。

    这是 Windows 的约定：``PostMessage(NULL, ...)`` 等价于 ``PostThreadMessage``。
    所以传错句柄时**不会失败报错**，只会静默地发到别处 —— 值得记一笔。
    真要不报错地判断"窗口还在不在"，得用 ``IsWindow``。
    """
    assert post_mouse(0, WM_MOUSEMOVE, 0, 0) is True


def test_post_click_to_invalid_handle_is_silent() -> None:
    """点击一个不存在的窗口不该炸 —— 调用方可能只是窗口刚关掉。"""
    post_click(0xDEADBEEF, 10, 10, hold=0.0, warmup=False)


def test_post_click_sends_mousemove_first_with_warmup() -> None:
    """warmup=True 时第一条必须是 WM_MOUSEMOVE（实测不带它效果差一半）。"""
    sent: list[tuple[int, int, int]] = []
    original = ctypes.WinDLL("user32").PostMessageW
    import autobot.softinput as si

    def fake(hwnd, msg, wp, lp):
        sent.append((msg, wp, lp))
        return True

    si._user32.PostMessageW = fake  # type: ignore[assignment]
    try:
        post_click(1234, 100, 50, warmup=True)
    finally:
        si._user32.PostMessageW = original  # type: ignore[assignment]

    assert [m for m, _, _ in sent] == [WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP]
    lp = pack_lparam(100, 50)
    assert all(v == lp for _, _, v in sent), "三条消息的坐标必须一致"
    assert sent[1][1] == MK_LBUTTON, "按下那条要带 MK_LBUTTON"
    assert sent[2][1] == 0, "松开那条不该带标志"


def test_post_click_without_warmup_sends_two_messages() -> None:
    sent: list[tuple[int, int, int]] = []
    original = ctypes.WinDLL("user32").PostMessageW
    import autobot.softinput as si

    def fake(hwnd, msg, wp, lp):
        sent.append((msg, wp, lp))
        return True

    si._user32.PostMessageW = fake  # type: ignore[assignment]
    try:
        post_click(1234, 100, 50, warmup=False, hold=0.0)
    finally:
        si._user32.PostMessageW = original  # type: ignore[assignment]

    assert [m for m, _, _ in sent] == [WM_LBUTTONDOWN, WM_LBUTTONUP]


def test_post_click_right_uses_right_messages() -> None:
    sent: list[tuple[int, int, int]] = []
    original = ctypes.WinDLL("user32").PostMessageW
    import autobot.softinput as si

    def fake(hwnd, msg, wp, lp):
        sent.append((msg, wp, lp))
        return True

    si._user32.PostMessageW = fake  # type: ignore[assignment]
    try:
        post_click(1234, 1, 2, button="right", warmup=False, hold=0.0)
    finally:
        si._user32.PostMessageW = original  # type: ignore[assignment]

    assert [m for m, _, _ in sent] == [WM_RBUTTONDOWN, WM_RBUTTONUP, WM_CONTEXTMENU]


def test_right_click_appends_context_menu() -> None:
    """**关键一条**：右键必须补 ``WM_CONTEXTMENU``。

    ``PostMessage`` 绕过了 ``DefWindowProc``，而真实右键的 ``WM_CONTEXTMENU``
    正是 ``DefWindowProc`` 合成出来的。不补的话菜单根本不会出现 ——
    实测整窗变化 0.07（什么都没发生）vs 补上 15.18（弹出菜单）。
    """
    sent: list[tuple[int, int, int]] = []
    original = ctypes.WinDLL("user32").PostMessageW
    import autobot.softinput as si

    def fake(hwnd, msg, wp, lp):
        sent.append((msg, wp, lp))
        return True

    si._user32.PostMessageW = fake  # type: ignore[assignment]
    try:
        post_click(0xABC, 10, 20, button="right", warmup=False, hold=0.0)
    finally:
        si._user32.PostMessageW = original  # type: ignore[assignment]

    msg, wparam, lparam = sent[-1]
    assert msg == WM_CONTEXTMENU
    assert wparam == 0xABC, "wParam 按约定是右键点所在的窗口"
    assert lparam == pack_lparam(10, 20)


def test_right_click_context_menu_can_be_disabled() -> None:
    sent: list[tuple[int, int, int]] = []
    original = ctypes.WinDLL("user32").PostMessageW
    import autobot.softinput as si

    def fake(hwnd, msg, wp, lp):
        sent.append((msg, wp, lp))
        return True

    si._user32.PostMessageW = fake  # type: ignore[assignment]
    try:
        post_click(1234, 1, 2, button="right", context_menu=False, warmup=False, hold=0.0)
    finally:
        si._user32.PostMessageW = original  # type: ignore[assignment]

    assert [m for m, _, _ in sent] == [WM_RBUTTONDOWN, WM_RBUTTONUP]


def test_left_click_never_sends_context_menu() -> None:
    """左键不该带上下文菜单消息 —— 那会让普通点击弹出菜单。"""
    sent: list[tuple[int, int, int]] = []
    original = ctypes.WinDLL("user32").PostMessageW
    import autobot.softinput as si

    def fake(hwnd, msg, wp, lp):
        sent.append((msg, wp, lp))
        return True

    si._user32.PostMessageW = fake  # type: ignore[assignment]
    try:
        post_click(1234, 1, 2, button="left", warmup=False, hold=0.0)
    finally:
        si._user32.PostMessageW = original  # type: ignore[assignment]

    assert WM_CONTEXTMENU not in [m for m, _, _ in sent]
