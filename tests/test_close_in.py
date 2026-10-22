"""**怪在锁定距离外 -> 主动环绕逼近** ✓（用户 2026-10-21）

    "怪在锁定范围之外需要去主动环绕怪"

以前的毛病：流程只会打一行"等它们靠近 ✓"就干等 ✗ —— 怪**根本不会自己飞过来** ✗
（实测就这么等到 20 秒空窗收工 ✓，一只没打 ✓）。

现在：``lock_and_attack`` 发现距离 > ``锁定距离_km`` ->
``close_in`` 先环绕最近那只（环绕距离 = 游戏里设的 50km ✓）->
每 3 秒重读总览 -> 进圈了就锁 ✓ / 超时就不锁、**绝不空按 F** ✗。

这些测试**不碰游戏** ✓：把 `BotClient` 的"读总览/点击/按键"全换成替身 ✓。
"""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from autobot.client import BotClient, rows_in_lock_range


def _settings(**over):
    st = dict(锁定距离_km=63.0, 锁定外主动环绕=True, 环绕逼近超时秒数=1.0,
              环绕逼近检查间隔秒数=0.0, 锁定快捷键="", 无人机攻击="f")
    st.update(over)
    return SimpleNamespace(**st)


class FakeClient(BotClient):
    """只实现 `lock_and_attack` / `close_in` 用到的那几个口子 ✓"""

    def __init__(self, rows_seq, settings):
        self._seq = list(rows_seq)
        self._i = 0
        self.settings = settings
        self.rng = None
        self.client = None                   # 窗口句柄（点击替身用不到 ✓）
        self.device = None                   # HID（**不连** ✓ 测试不碰硬件 ✓）
        self._log_tags = []
        self.should_stop = None
        self.logs: list[str] = []
        self.orbited: list[str] = []
        self.clicks: list[tuple] = []
        self.presses: list[str] = []

    def km(self):
        return None                          # 别去连 JDKey ✓

    # ---- 日志 ----
    def say(self, text=""):
        self.logs.append(str(text))

    # ---- 总览 ----
    def spawn_rows(self, *, fresh=False):
        i = min(self._i, len(self._seq) - 1)
        self._i += 1
        return self._seq[i]

    # ---- 环绕 ----
    def orbit_row(self, row_rec, *, what="怪"):
        self.orbited.append(str(row_rec.get("文本")))
        return True

    # ---- HUD ----
    def speed_unit_fast(self):
        return None

    def locked_target_text(self):
        return ""

    def drones_status(self):
        return {"in_space": 2, "attacking": True, "red": 0.01, "text": "ok"}

    # ---- 输入 ----
    def focus(self):
        return nullcontext()

    def release_all(self):
        pass

    def press(self, keys, *, what=""):
        self.presses.extend(keys)


def _row(km: str, name: str):
    return {"距离": km, "文本": name, "框": (0, 0, 40, 10)}


@pytest.fixture
def no_input(monkeypatch):
    """点击/按键/睡觉全变空动作 ✓（只记录 ✓）"""
    from autobot import client as C

    monkeypatch.setattr(C, "human_pause", lambda *a, **k: None)
    monkeypatch.setattr(C.time, "sleep", lambda *a, **k: None)
    monkeypatch.setattr(C, "lock_wait_seconds", lambda km: 0.0)
    monkeypatch.setattr(C, "ctrl_click_row",
                        lambda c, km, row, **k: None, raising=False)
    monkeypatch.setattr(C, "click_row",
                        lambda c, km, row, **k: None, raising=False)


def test_in_range_locks_without_orbiting(no_input):
    """本来就在射程内 -> 直接锁 ✓（不多此一举去环绕 ✗）"""
    bot = FakeClient([[_row("50km", "皮特甲")]], _settings())
    assert bot.lock_and_attack(_row("50km", "皮特甲")) is True
    assert bot.orbited == []                      # 没绕 ✓
    assert "f" in bot.presses                     # 按了 F ✓


def test_far_target_orbits_first_then_locks(no_input):
    """**核心**：82km 在锁定圈外 -> 先环绕 -> 进圈 -> 再锁 ✓"""
    far, near = _row("82km", "皮特甲"), _row("48km", "皮特甲")
    bot = FakeClient([[_row("82km", "皮特甲")], [far], [near]], _settings())
    assert bot.lock_and_attack(far) is True
    assert bot.orbited == ["皮特甲"]               # 先绕了 ✓
    assert any("主动环绕" in s or "环绕逼近" in s or "靠上去" in s for s in bot.logs)
    assert any("进圈了" in s for s in bot.logs)    # 进圈那一刻有账 ✓
    assert "f" in bot.presses                     # 进圈后才按 F ✓


def test_timeout_never_presses_f(no_input):
    """逼近超时 -> 返回 False ✓ **一下 F 都不按** ✗（隔 30km 空按只会让无人机白闲 ✓）"""
    far = _row("82km", "皮特甲")
    bot = FakeClient([[far]], _settings(环绕逼近超时秒数=0.0))
    assert bot.lock_and_attack(far) is False
    assert bot.orbited == ["皮特甲"]               # 绕还是绕了 ✓
    assert bot.presses == []                      # **没按 F** ✓
    assert any("逼近超时" in s for s in bot.logs)


def test_approach_can_be_switched_off(no_input):
    """`锁定外主动环绕 = False` -> 回到老行为（不绕、直接锁 ✓）"""
    bot = FakeClient([[_row("82km", "皮特甲")]], _settings(锁定外主动环绕=False))
    bot.lock_and_attack(_row("82km", "皮特甲"))
    assert bot.orbited == []


def test_approach_stops_when_user_presses_stop(no_input):
    """用户按停 -> 立刻不逼近 ✓（120 秒的等待里也必须能停 ✓）"""
    rows = [[_row("82km", "皮特甲")]]
    bot = FakeClient(rows, _settings(环绕逼近超时秒数=120.0,
                                     环绕逼近检查间隔秒数=0.0))
    bot.should_stop = lambda: True
    assert bot.lock_and_attack(_row("82km", "皮特甲")) is False
    assert bot.presses == []
    assert any("按停" in s for s in bot.logs)


def test_rows_in_lock_range_filters_and_sorts():
    rows = [_row("70km", "远"), _row("50km", "近"), _row("63km", "刚好"),
            {"距离": "?", "文本": "读不出", "框": (0, 0, 1, 1)},
            {"距离": "450m", "文本": "贴脸", "框": (0, 0, 1, 1)}]
    got = rows_in_lock_range(rows, 63.0)
    assert [r["文本"] for r in got] == ["贴脸", "近", "刚好"]   # 按距离升序 ✓
    assert rows_in_lock_range([], 63.0) == []


def test_in_lock_range_returns_nearest_row():
    """流程要拿"最近那一行"去逼近 ✓（只给个数字没用 ✗）"""
    from autobot.flows.rat import _in_lock_range

    bot = FakeClient([[]], _settings())
    rows = [_row("70km", "远甲"), _row("95km", "远乙")]
    keep, nearest, row = _in_lock_range(bot, rows)
    assert keep == [] and nearest == 70 and row["文本"] == "远甲"
