""""按了修饰键没松开"—— 全松要**发多遍** ✓（2026-10-20 用户反馈 ✓）

根因：这台 HID 设备**偶发丢一个"松开"包** ✓（代码里早记着 ✓），
而关闭面板 / 应急 ``autobot release`` / 每次按键的兜底**都只发了一遍** ✗。
现在统一走 :func:`autobot.jdkey.release_all`（默认 3 遍 ✓），
关键路径（``press`` / ``close`` / ``human_key`` / CLI）全都用它 ✓。
"""

from __future__ import annotations

import random

import pytest

from autobot.human import human_key
from autobot.jdkey import Modifier, release_all


class FakeKM:
    """只记调用、不碰设备的替身 ✓"""

    def __init__(self, *, fail_on_press: bool = False):
        self.calls: list[tuple] = []
        self.fail_on_press = fail_on_press

    def keyboard(self, mode, modifiers=0, keys=()):
        mods, ks = int(modifiers), tuple(keys)
        self.calls.append(("kb", mods, ks))
        if self.fail_on_press and mods and ks:
            raise RuntimeError("设备卡了")

    def mouse(self, buttons=0, dx=0, dy=0, wheel=0):
        self.calls.append(("mouse", int(buttons)))


def _kb(km):
    return [c for c in km.calls if c[0] == "kb"]


def test_release_all_sends_several_rounds():
    km = FakeKM()
    release_all(km, rounds=3, gap=0.0)
    kbs = _kb(km)
    assert len(kbs) == 3
    assert all(mods == 0 and keys == () for _t, mods, keys in kbs)   # 纯"全松"报文 ✓
    assert len([c for c in km.calls if c[0] == "mouse"]) == 3


def test_release_all_swallows_device_errors():
    class Boom(FakeKM):
        def keyboard(self, mode, modifiers=0, keys=()):
            raise RuntimeError("设备拔了")

    release_all(Boom(), rounds=2, gap=0.0)      # 不许抛 ✗（松不了也不能把流程炸掉）


def test_human_key_always_ends_with_full_release():
    """按 alt+f1 之后，最后两发必须是**全松** ✓（哪怕中间炸了 ✓）"""
    km = FakeKM(fail_on_press=True)
    with pytest.raises(RuntimeError):
        human_key(km, "f1", Modifier.LALT, rng=random.Random(0))
    tail = _kb(km)[-2:]
    assert len(tail) == 2
    assert all(mods == 0 and keys == () for _t, mods, keys in tail)


def test_human_key_release_order():
    """正常路径：Alt 先按下（包住主键）✓ -> 主键弹起 ✓ -> 全松 ✓"""
    km = FakeKM()
    human_key(km, "f1", Modifier.LALT, rng=random.Random(0))
    kbs = _kb(km)
    assert kbs[0][1] == int(Modifier.LALT) and kbs[0][2] == (58,)    # F1 = usage 58
    assert kbs[-1][1] == 0 and kbs[-1][2] == ()
