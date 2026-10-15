"""鼠标按键状态与拖拽的回归测试。

**为什么要单独一个文件**：这里钉的是一个"不报错但功能整个不成立"的 bug。

``move()`` 曾经写成 ``self.mouse(0, sx, sy)`` —— 每发一个移动报文就把按键状态
清零。于是 ``button_down()`` 之后一移动就等于松开了，**拖拽完全失效**，
而且不抛异常、不返回错误，只是"窗口不动"。真机上极难定位。

这类 bug 只有靠断言报文内容才能抓住，所以这里绕开真实设备，
直接把 ``_write_body`` 换成记录器，逐字节检查发出去的报文。
"""

from __future__ import annotations

import pytest

from autobot.jdkey import BODY_SIZE, JDKeyDevice, MouseButton

LEFT = int(MouseButton.LEFT)
RIGHT = int(MouseButton.RIGHT)


def make_bare_device() -> JDKeyDevice:
    """造一个不碰真实设备的实例：``_write_body`` 换成记录器。

    不走 ``__init__``（那会真的去打开 HID 设备）。
    """
    dev = JDKeyDevice.__new__(JDKeyDevice)
    dev._dev = None
    dev._path = None
    dev._held = 0
    dev.written = []  # type: ignore[attr-defined]

    def record(body: bytes) -> None:
        dev.written.append(bytes(body))  # type: ignore[attr-defined]

    dev._write_body = record  # type: ignore[method-assign]
    return dev


def buttons_of(body: bytes) -> int:
    """鼠标报文体的第 2 个字节是按键位掩码。"""
    return body[1]


# ---------------------------------------------------------------- 状态跟踪


def test_initial_state_has_no_buttons_held() -> None:
    assert make_bare_device().held_buttons == 0


def test_button_down_records_state() -> None:
    dev = make_bare_device()
    dev.button_down(MouseButton.LEFT)
    assert dev.held_buttons == LEFT
    assert buttons_of(dev.written[-1]) == LEFT


def test_button_down_accumulates_multiple_buttons() -> None:
    """同时按住左键和右键时要能叠加，不能互相覆盖。"""
    dev = make_bare_device()
    dev.button_down(MouseButton.LEFT)
    dev.button_down(MouseButton.RIGHT)
    assert dev.held_buttons == LEFT | RIGHT


def test_button_up_clears_everything() -> None:
    dev = make_bare_device()
    dev.button_down(MouseButton.LEFT)
    dev.button_down(MouseButton.RIGHT)
    dev.button_up()
    assert dev.held_buttons == 0
    assert buttons_of(dev.written[-1]) == 0


# ---------------------------------------------------------------- 拖拽（核心）


def test_move_preserves_held_button() -> None:
    """**核心回归**：移动报文必须带上当前按住的键。

    修之前这里发的是 ``buttons=0``，按键被静默清掉 —— 拖拽不成立。
    """
    dev = make_bare_device()
    dev.button_down(MouseButton.LEFT)
    pressed = len(dev.written)

    dev.move(10, 10)

    moved = dev.written[pressed:]
    assert moved, "move() 一个报文都没发"
    for body in moved:
        assert buttons_of(body) == LEFT, (
            f"移动报文把按键状态清掉了: {buttons_of(body)} != {LEFT}"
        )


def test_move_sends_zero_when_nothing_held() -> None:
    """没按住键时仍然是 0 —— 别修成"永远带着按键"。"""
    dev = make_bare_device()
    dev.move(10, 10)
    for body in dev.written:
        assert buttons_of(body) == 0


def test_move_splits_large_delta_and_keeps_button_on_every_step() -> None:
    """大位移会被拆成多步，**每一步**都要带着按键。"""
    dev = make_bare_device()
    dev.button_down(MouseButton.LEFT)
    start = len(dev.written)

    dev.move(400, 400)

    assert len(dev.written) - start > 1, "400 的位移应当被拆成多步"
    for body in dev.written[start:]:
        assert buttons_of(body) == LEFT


def test_reports_are_full_body_size() -> None:
    dev = make_bare_device()
    dev.button_down(MouseButton.LEFT)
    dev.move(5, 5)
    for body in dev.written:
        assert len(body) == BODY_SIZE, f"报文体应是 {BODY_SIZE} 字节，实际 {len(body)}"


# ---------------------------------------------------------------- 滚轮


def test_wheel_byte_is_written() -> None:
    """滚轮写进报文体第 5 字节（实测设备认它，官方 DLL 里恒填 0）。"""
    dev = make_bare_device()
    dev.scroll(1)
    assert dev.written[-1][4] == 0x01


def test_scroll_down_uses_twos_complement() -> None:
    """向下滚要写成 0xFF（int8 的 -1），不是 0x01。方向反了就滚错边。"""
    dev = make_bare_device()
    dev.scroll(-1)
    assert dev.written[-1][4] == 0xFF


def test_scroll_zero_is_a_noop() -> None:
    """``scroll(0)`` 不该发任何报文 —— 否则每次空滚都会多滚一点。"""
    dev = make_bare_device()
    dev.scroll(0)
    assert dev.written == []


def test_scroll_splits_large_values() -> None:
    """单次报文最多 ±127，更大的要拆开。128 格应当拆成两条。"""
    dev = make_bare_device()
    dev.scroll(128)
    assert len(dev.written) == 2
    assert dev.written[0][4] == 127
    assert dev.written[1][4] == 1


def test_scroll_splits_negative_large_values() -> None:
    dev = make_bare_device()
    dev.scroll(-200)
    assert [b[4] for b in dev.written] == [(-127) & 0xFF, (-73) & 0xFF]


def test_scroll_preserves_held_buttons() -> None:
    """按着键滚轮，按键状态不能丢 —— 游戏里常用"按住不放 + 滚轮"。"""
    dev = make_bare_device()
    dev.button_down(MouseButton.RIGHT)
    dev.scroll(3)
    assert all(b[1] == RIGHT for b in dev.written)


def test_scroll_does_not_touch_dx_dy() -> None:
    dev = make_bare_device()
    dev.scroll(2)
    body = dev.written[-1]
    assert body[2] == 0 and body[3] == 0


# ---------------------------------------------------------------- 点击


def test_click_does_not_disturb_other_buttons() -> None:
    """点左键不该把正按住的右键放开 —— 否则点一下就破坏了进行中的操作。"""
    dev = make_bare_device()
    dev.button_down(MouseButton.RIGHT)
    dev.click(MouseButton.LEFT)
    assert dev.held_buttons == RIGHT, "右键被点击操作误放了"


def test_click_releases_only_its_own_button() -> None:
    dev = make_bare_device()
    dev.click(MouseButton.LEFT)
    assert dev.held_buttons == 0


# ---------------------------------------------------------------- drag_to


def test_drag_to_presses_moves_releases() -> None:
    dev = make_bare_device()
    calls: list[tuple[str, int]] = []

    def fake_move_to(x: int, y: int, **kw: object) -> None:
        calls.append(("move_to", dev.held_buttons))

    dev.move_to = fake_move_to  # type: ignore[method-assign]
    dev.drag_to(500, 300)

    assert calls == [("move_to", LEFT)], "移动时左键必须是按下的"
    assert dev.held_buttons == 0, "拖拽结束后必须松开"


def test_drag_to_releases_button_even_when_move_fails() -> None:
    """移动过程中出错也必须松开 —— 否则鼠标会一直按住，用户手动都救不回来。"""
    dev = make_bare_device()

    def boom(x: int, y: int, **kw: object) -> None:
        raise RuntimeError("模拟移动失败")

    dev.move_to = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        dev.drag_to(500, 300)
    assert dev.held_buttons == 0
    assert buttons_of(dev.written[-1]) == 0
