"""全局切屏热键 ✓（照着 EVE-O Preview 的 ``HotkeyHandler`` 做的 ✓）

``RegisterHotKey`` 注册系统级组合键 ✓ -> 系统投递 ``WM_HOTKEY`` -> 我们的消息循环接住 ✓。
不用键盘钩子 ✗（那要进每一个按键的路径，安全软件盯得紧 ✗）。

实测要点（这台机 ✓）：
    * ``RegisterHotKey(None, ...)`` 注册到**当前线程** ✓ -> 消息循环必须同线程 ✓
    * 组合键被别的程序占了 -> 返回 False ✓ 不抛 ✗
"""

from __future__ import annotations

import pytest

from autobot.switchkey import (MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN,
                               GlobalHotkey, parse_spec)


def test_parse_basic():
    assert parse_spec("alt+f9") == (MOD_ALT, 0x78)
    assert parse_spec("ctrl+f1") == (MOD_CONTROL, 0x70)
    assert parse_spec("shift+a") == (MOD_SHIFT, 0x41)
    assert parse_spec("win+d") == (MOD_WIN, 0x44)


def test_parse_combos_and_case():
    assert parse_spec("Ctrl+Shift+F12") == (MOD_CONTROL | MOD_SHIFT, 0x7B)
    assert parse_spec(" alt + f9 ") == (MOD_ALT, 0x78)      # 空格无所谓 ✓
    assert parse_spec("control+f2") == (MOD_CONTROL, 0x71)  # control == ctrl ✓


def test_parse_rejects_bad_specs():
    with pytest.raises(ValueError):
        parse_spec("")                    # 空
    with pytest.raises(ValueError):
        parse_spec("f9")                  # 裸键不行 ✗（会把游戏里的键抢走 ✗）
    with pytest.raises(ValueError):
        parse_spec("alt+某个不存在的键")   # 认不出的键


def test_hotkey_object_construction_and_stop():
    """构造时就把写法校验掉 ✓（写错立刻炸 ✓ 别等注册时才炸 ✗）；没开过也能安全 stop ✓"""
    hk = GlobalHotkey("alt+f9", lambda: None)
    assert hk.spec == "alt+f9" and hk.mods == MOD_ALT and hk.vk == 0x78
    hk.stop()

    with pytest.raises(ValueError):
        GlobalHotkey("f9", lambda: None)          # 裸键：会把游戏里的键抢走 ✗
