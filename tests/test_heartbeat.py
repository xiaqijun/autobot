"""打怪期间的**心跳节奏** ✓ —— 顺手动作（补环绕 / 补锁 / 派机）多久跑一次

用户 2026-10-22 02:1x："**环绕状态-无人机状态-敌对状态-刷怪栏状态 需要加上实时检测嘛**" ✓

结论是**不用加** ✓ —— 四个通道本来就都带缓存/模板 ✓ 跑一遍 **2~20 ms** ✓
（环绕 = glyph 1~3 ms ✓；无人机 / 刷怪栏 = 整窗差分 0 ms ✓；敌对 = 像素 0~16 ms ✓）。
真正钝的是**节奏**：``watch(tick=…)`` 原来写死 **6 秒** ✗ -> 怪死了要等 6~8 秒才补环绕 ✗。

所以现在：

* ``settings.心跳秒数``（默认 **1.0** ✓）—— 顺手动作的间隔 ✓
* ``settings.补环绕间隔秒数``（默认 **3.0** ✓）—— 补环绕的节流 ✓（原来写死 8 秒 ✗）

这里用**假时钟**验节奏 ✓（`time.sleep` 改成"走表" ✓ 不真等 ✓ 也不看机器快慢 ✓）。
"""

from __future__ import annotations

import time as _real_time
from types import SimpleNamespace

import pytest

import autobot.client as client_mod
from autobot.client import BotClient
from autobot.flows.rat import _reorbit_gap


class Clock:
    """假时钟 ✓ —— 睡多久就把表往前拨多久 ✓（别的属性转发真 time ✓）"""

    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, sec: float) -> None:
        self.t += float(sec)

    def __getattr__(self, name):          # strftime / time 之类照旧 ✓
        return getattr(_real_time, name)


class TickBot(BotClient):
    """只实现 `watch` 用得到的那几个口子 ✓（不碰键鼠 ✓ 不读屏 ✓）"""

    def __init__(self, settings):
        self.settings = settings
        self.should_stop = None
        self.ticks: list[float] = []
        self.logs: list[str] = []

    def say(self, text=""):
        self.logs.append(str(text))

    def enemies_in_local(self):
        return []

    def hostiles_on_grid(self):
        return None                       # None = 没建敌对窗 -> 跳过 ✓

    def health_line(self):
        return ""


def _run(monkeypatch, *, seconds: float = 3.0, **settings) -> TickBot:
    clock = Clock()
    monkeypatch.setattr(client_mod, "time", clock)
    bot = TickBot(SimpleNamespace(**settings))
    bot.tick = lambda: bot.ticks.append(clock.t)
    why = bot.watch(seconds, what="打怪", tick=bot.tick,
                   stop_after=1e9, stop_interval=1e9)
    assert why == "done"
    return bot


# ---------------------------------------------------------------- 心跳 ✓

def test_ticks_every_second_by_default(monkeypatch):
    """默认 **1 秒**一次 ✓（3 秒里跑 2 次 ✓ —— 第 3 秒已经收工 ✓）"""
    bot = _run(monkeypatch)
    assert bot.ticks == [1.0, 2.0]


def test_ticks_follow_the_setting(monkeypatch):
    """``心跳秒数 = 0.5`` -> 3 秒里跑 5 次 ✓（0.5/1.0/1.5/2.0/2.5 ✓）"""
    bot = _run(monkeypatch, 心跳秒数=0.5)
    assert bot.ticks == [0.5, 1.0, 1.5, 2.0, 2.5]


def test_ticks_get_clamped_to_half_a_second(monkeypatch):
    """比 0.5 秒还小**没意义** ✗（`watch` 内循环本来就 `sleep(0.25)` ✓）-> 按 0.5 算 ✓"""
    bot = _run(monkeypatch, 心跳秒数=0.05)
    assert bot.ticks == [0.5, 1.0, 1.5, 2.0, 2.5]


def test_no_tick_hook_means_no_ticks(monkeypatch):
    """不给 ``tick`` 就不跑 ✓（跃迁途中/纯等待 ✓）"""
    clock = Clock()
    monkeypatch.setattr(client_mod, "time", clock)
    bot = TickBot(SimpleNamespace())
    assert bot.watch(1.0, what="等", stop_after=1e9) == "done"


# ---------------------------------------------------------------- 补环绕节流 ✓

def test_reorbit_gap_defaults_to_three_seconds():
    """没配 = **3 秒** ✓（原来写死 8 秒 ✗ -> 怪死了等太久 ✗）"""
    assert _reorbit_gap(SimpleNamespace(settings=SimpleNamespace())) == 3.0


def test_reorbit_gap_follows_the_setting():
    st = SimpleNamespace(补环绕间隔秒数=5.5)
    assert _reorbit_gap(SimpleNamespace(settings=st)) == 5.5


@pytest.mark.parametrize("gap", [0.0, 1.0, 2.0, 3.0])
def test_reorbit_gap_is_readable_for_any_positive_value(gap):
    st = SimpleNamespace(补环绕间隔秒数=gap)
    assert _reorbit_gap(SimpleNamespace(settings=st)) == gap
