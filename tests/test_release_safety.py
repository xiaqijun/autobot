# -*- coding: utf-8 -*-
"""修饰键（Ctrl/Shift/Alt）**绝不卡住**的守卫测试 ✓

实测血案：组合键按住修饰键期间中途一断 ✗ -> Ctrl 卡在"按住"状态 ✗ ->
之后所有点击都变成 Ctrl+点击，游戏里一片混乱 ✗（用户："ctrl键没有松开"）。

所以：所有"按住修饰键干活"的序列，**最后那发'全松'必须在 finally 里** ✓。
"""
import random

from autobot import human
from autobot.jdkey import Mode, Modifier


class _BoomKM:
    """第 N 次 keyboard() 时爆炸的假设备 ✓（记录所有报文 ✓）"""

    def __init__(self, boom_at: int = 2) -> None:
        self.boom_at = boom_at
        self.reports: list = []

    def keyboard(self, mode, modifiers, keys) -> None:
        self.reports.append((int(mode), int(modifiers), list(keys)))
        if len(self.reports) == self.boom_at:
            raise RuntimeError("模拟中途爆炸 ✗")


def _last_is_release_all(km: _BoomKM) -> bool:
    mode, mods, keys = km.reports[-1]
    return mode == int(Mode.MANUAL) and mods == 0 and not keys


def test_human_key_releases_even_if_boom() -> None:
    km = _BoomKM(boom_at=2)                      # 第 2 发（主键弹起那发）炸 ✗
    try:
        human.human_key(km, "c", Modifier.LCTRL, rng=random.Random(0))
    except RuntimeError:
        pass
    assert km.reports, "至少发过报文 ✓"
    assert km.reports[0][1] == int(Modifier.LCTRL), "先按住 Ctrl ✓"
    assert _last_is_release_all(km), "最后必须是一发'全松' ✓✓（不许卡住 Ctrl ✗）"


def test_human_key_releases_normally() -> None:
    km = _BoomKM(boom_at=999)
    human.human_key(km, "f", Modifier.LALT, rng=random.Random(1))
    assert _last_is_release_all(km), "正常走完也要以'全松'收尾 ✓"


def test_tap_releases_even_if_boom() -> None:
    km = _BoomKM(boom_at=2)
    try:
        human._tap(km, usage=0x06, modifiers=int(Modifier.LSHIFT),
                   hold=0.01, rng=random.Random(2))
    except RuntimeError:
        pass
    assert _last_is_release_all(km), "_tap 也不许卡住修饰键 ✓"
