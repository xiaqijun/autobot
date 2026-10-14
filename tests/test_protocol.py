"""协议层单元测试 —— 不需要连接设备。

这些测试把「报文字节布局」锁死；一旦有人改动协议实现，测试会立刻报警。
"""

from __future__ import annotations

import pytest

from autobot.jdkey import (
    BODY_SIZE,
    KEYS,
    TYPE_MOUSE,
    JDKeyError,
    Mode,
    Modifier,
    MouseButton,
    _char_to_key,
    _split_move,
    build_keyboard_report,
    build_mouse_report,
)


class TestKeyboardReport:
    def test_layout(self) -> None:
        """键盘报文体 = [mode, modifiers, 0x00, k1..k6, 0x00 x 55]"""
        body = build_keyboard_report(Mode.AUTO_100MS, 0, [])
        assert len(body) == BODY_SIZE == 64
        assert body[0] == 0x03  # mode 在最前
        assert body[1] == 0x00  # modifiers
        assert body[2] == 0x00  # reserved
        assert body[3:] == bytes(61)

    def test_modifiers_and_keys(self) -> None:
        body = build_keyboard_report(
            Mode.AUTO_10MS, Modifier.LSHIFT | Modifier.LCTRL, [KEYS["a"], KEYS["b"]]
        )
        assert body[0] == 0x04
        assert body[1] == 0x02 | 0x01  # LSHIFT | LCTRL
        assert body[3] == 0x04  # a
        assert body[4] == 0x05  # b
        assert body[5] == 0x00

    def test_six_keys_max(self) -> None:
        keys = [KEYS[c] for c in "abcdef"]
        body = build_keyboard_report(Mode.MANUAL, 0, keys)
        assert body[3:9] == bytes(keys)
        with pytest.raises(JDKeyError):
            build_keyboard_report(Mode.MANUAL, 0, keys + [KEYS["g"]])

    def test_device_mode_values(self) -> None:
        """设备真正接收的 mode 值 —— 与官方 MODE_* 宏是错位的。"""
        assert int(Mode.HUMAN) == 0x01
        assert int(Mode.AUTO_100MS) == 0x03  # 官方 MODE_NORMAL(0)
        assert int(Mode.AUTO_10MS) == 0x04  # 官方 MODE_FAST(1)
        assert int(Mode.MANUAL) == 0x05  # 官方 MODE_NAKED(3)

    def test_modifier_bits(self) -> None:
        assert int(Modifier.LCTRL) == 0x01
        assert int(Modifier.LSHIFT) == 0x02
        assert int(Modifier.LALT) == 0x04
        assert int(Modifier.LGUI) == 0x08
        assert int(Modifier.RCTRL) == 0x10
        assert int(Modifier.RSHIFT) == 0x20
        assert int(Modifier.RALT) == 0x40
        assert int(Modifier.RGUI) == 0x80

    def test_modifier_iterable(self) -> None:
        body = build_keyboard_report(Mode.AUTO_10MS, [Modifier.LCTRL, Modifier.LALT], [])
        assert body[1] == 0x01 | 0x04


class TestMouseReport:
    def test_layout(self) -> None:
        """鼠标报文体 = [0x02, buttons, dx, dy, 0x00, 0x00 x 59]"""
        body = build_mouse_report(MouseButton.LEFT, 10, -20)
        assert len(body) == BODY_SIZE == 64
        assert body[0] == TYPE_MOUSE == 0x02
        assert body[1] == 0x01
        assert body[2] == 10
        assert body[3] == (256 - 20) & 0xFF  # -20 的补码
        assert body[4] == 0x00  # 滚轮恒 0
        assert body[5:] == bytes(59)

    def test_button_bits(self) -> None:
        assert int(MouseButton.LEFT) == 0x01
        assert int(MouseButton.RIGHT) == 0x02
        assert int(MouseButton.MIDDLE) == 0x04

    def test_dx_dy_truncated_to_int8(self) -> None:
        """+128 与 -128 的低 8 位相同 —— 这是官方 API「-128~+128」说法的根因。"""
        assert build_mouse_report(0, 128, 0)[2] == build_mouse_report(0, -128, 0)[2]
        assert build_mouse_report(0, 384, 0)[2] == build_mouse_report(0, 128, 0)[2]

    def test_type_byte_never_collides_with_mode(self) -> None:
        """报文体首字节是类型判别：鼠标 0x02，键盘 mode 永远不等于 0x02。"""
        assert TYPE_MOUSE not in {int(m) for m in Mode}


class TestKeyNames:
    def test_basic_names(self) -> None:
        assert KEYS["a"] == 4
        assert KEYS["z"] == 29
        assert KEYS["1"] == 30
        assert KEYS["0"] == 39
        assert KEYS["enter"] == 40
        assert KEYS["space"] == 44
        assert KEYS["f1"] == 58
        assert KEYS["f12"] == 69
        assert KEYS["uparrow"] == 82

    def test_punctuation_aliases(self) -> None:
        assert KEYS["dashes"] == 45
        assert KEYS["equal"] == 46
        assert KEYS["left_br"] == 47
        assert KEYS["right_br"] == 48
        assert KEYS["backslash"] == 49
        assert KEYS["fenhao"] == 51
        assert KEYS["maohao"] == 52
        assert KEYS["dunhao"] == 53
        assert KEYS["douhao"] == 54
        assert KEYS["dian"] == 55
        assert KEYS["slash"] == 56

    def test_keypad_names(self) -> None:
        assert KEYS["keypad_1"] == 89
        assert KEYS["keypad_0"] == 98
        assert KEYS["keypad_enter"] == 88
        assert KEYS["kp_numlock"] == 83
        # 数字键与数字键盘键不能混
        assert KEYS["1"] == 30 != KEYS["keypad_1"] == 89

    def test_unknown_name_raises(self) -> None:
        with pytest.raises(JDKeyError):
            build_keyboard_report(Mode.MANUAL, 0, ["nosuchkey"])

    def test_usage_range_checked(self) -> None:
        with pytest.raises(JDKeyError):
            build_keyboard_report(Mode.MANUAL, 0, [256])


class TestCharMapping:
    @pytest.mark.parametrize(
        ("ch", "usage"),
        [
            ("a", 4),
            ("A", 4),
            ("1", 30),
            (" ", 44),
            ("-", 45),
            ("=", 46),
            ("[", 47),
            ("]", 48),
            ("\\", 49),
            (";", 51),
            ("'", 52),
            ("`", 53),
            (",", 54),
            (".", 55),
            ("/", 56),
        ],
    )
    def test_unshifted(self, ch: str, usage: int) -> None:
        key, mods = _char_to_key(ch)
        assert key == usage
        assert mods == (int(Modifier.LSHIFT) if ch.isupper() else 0)

    @pytest.mark.parametrize(
        ("ch", "usage"),
        [
            ("!", 30), ("@", 31), ("#", 32), ("$", 33), ("%", 34),
            ("^", 35), ("&", 36), ("*", 37), ("(", 38), (")", 39),
            ("_", 45), ("+", 46), ("{", 47), ("}", 48), ("|", 49),
            (":", 51), ('"', 52), ("~", 53), ("<", 54), (">", 55), ("?", 56),
        ],
    )
    def test_shifted(self, ch: str, usage: int) -> None:
        key, mods = _char_to_key(ch)
        assert key == usage
        assert mods == int(Modifier.LSHIFT)

    def test_non_ascii_skipped(self) -> None:
        assert _char_to_key("中") == (None, 0)


class TestSplitMove:
    @pytest.mark.parametrize(
        ("dx", "dy"),
        [(0, 0), (10, -10), (127, 127), (-127, -127), (128, 0), (300, 0),
         (-300, -250), (1000, 0), (0, -1000)],
    )
    def test_sum_preserved(self, dx: int, dy: int) -> None:
        steps = _split_move(dx, dy)
        assert sum(x for x, _ in steps) == dx
        assert sum(y for _, y in steps) == dy

    @pytest.mark.parametrize("d", [0, 1, 127, 128, 300, 1000, -300])
    def test_each_step_within_int8(self, d: int) -> None:
        for sx, sy in _split_move(d, 0):
            assert -127 <= sx <= 127, f"{d} 拆分出越界步进 {sx}"
            assert -127 <= sy <= 127

    def test_zero_move_is_single_step(self) -> None:
        assert _split_move(0, 0) == [(0, 0)]
