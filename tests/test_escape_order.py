"""跑路的**顺序** ✓ —— 用户 2026-10-21 定的两条口径：

    15:42："先朝向好，收无人机，敌对总览按有敌对直接跳，无敌对则等无人机收回" ✓
    16:58："**不要设置无人机等待秒数，而是应该检测还有没有无人机**" ✓

所以 `escape_steps()` 是五步，而且**等机不靠计时器** ✓：
    ① 朝向 ✓  ② 收机 ✓  ③ 读「敌对」总览（有人 -> 直接跳 ✓）
    ④ 无敌对 -> **盯无人机窗，太空里没有无人机了就走** ✓
       （中止条件只有：读不到无人机窗 / 等机期间敌对冒出来 / 被要求停下 ✓）
    ⑤ 跃迁至 0 m 内 ✓
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "scripts"))

import settings  # noqa: E402

from autobot.client import BotClient  # noqa: E402


class _FakeKM:
    def move_to(self, *a, **k):
        return None

    def mouse(self, *a, **k):
        return None


class EscapeBot:
    """够 `BotClient.escape` 用的最小替身 ✓（**不碰游戏** ✓）"""

    def __init__(self, *, hostiles=0, drones_seq=(2, 2, 0), always=None,
                 hostiles_after=None):
        self.settings = SimpleNamespace(友军排除词=("星门",))
        self.calls: list[tuple] = []
        self.logs: list[str] = []
        self.should_stop = None
        self._hostiles = hostiles
        self._hostiles_after = hostiles_after   # 等机期间才冒出来的敌对 ✓
        self._drones = list(drones_seq)
        self._always = always                   # 永远有架没回来 ✓（测"一直盯" ✓）
        self.rng = SimpleNamespace(uniform=lambda a, b: (a + b) / 2)
        self.km = lambda: _FakeKM()
        self.client = SimpleNamespace(to_screen=lambda x, y: (x, y))

    # ---- 日志 ----
    def say(self, msg="", *a, **k):
        self.logs.append(str(msg))

    def alarm(self, msg="", *a, **k):
        self.logs.append(str(msg))

    # ---- 动作（只记调用 ✓）----
    def release_all(self):
        self.calls.append(("release_all",))

    def recall_drones(self):
        self.calls.append(("recall_drones",))
        return []

    def hostiles_on_grid(self):
        self.calls.append(("hostiles_on_grid",))
        if (self._hostiles_after is not None
                and self.calls.count(("hostiles_on_grid",)) >= 2):
            return self._hostiles_after
        return self._hostiles

    def hostile_alarm(self):
        """替身版：**只看敌对窗** ✓（真身还要看本地红名 ✓ 见 BotClient.hostile_alarm ✓）"""
        return bool(self.hostiles_on_grid())

    def drones_in_space(self):
        self.calls.append(("drones_in_space",))
        if self._always is not None:
            return self._always
        return self._drones.pop(0) if self._drones else 0

    def _right_click_at(self, x, y):
        self.calls.append(("right_click",))

    def click_menu_text(self, *, x, y, pick, timeout=25.0, dry_run=False):
        self.calls.append(("menu", pick))
        return True

    def close_menu_safe(self):
        self.calls.append(("close_menu",))

    def is_warping(self):
        return True

    def hud_speed(self):
        return (2000.0, "m/s")

    def focus(self):
        class _Ctx:
            def __enter__(self_inner):
                return None

            def __exit__(self_inner, *exc):
                return False

        return _Ctx()

    # ---- 选目标 ----
    def _can_use_safespot(self):
        return False

    def friendly_rows(self):
        return [{"距离": "22 km", "文本": "Raitaru 建筑", "框": (10, 20, 100, 36)}]


def _escape(bot) -> bool:
    return BotClient.escape(bot, no_escape=False)


def _order(bot) -> list[str]:
    out = []
    for c in bot.calls:
        out.append(f"menu:{c[1]}" if c[0] == "menu" else c[0])
    return out


def test_order_is_align_recall_hostiles_drones_warp():
    """五步顺序 ✓：朝向 < 收机 < 看敌对 < 等机 < 跃迁"""
    bot = EscapeBot(hostiles=0, drones_seq=(2, 2, 0))
    assert _escape(bot) is True
    seq = _order(bot)
    i_align = seq.index("menu:align")
    i_recall = seq.index("recall_drones")
    i_host = seq.index("hostiles_on_grid")
    i_drones = seq.index("drones_in_space")
    i_warp = seq.index("menu:warp_0m")
    assert i_align < i_recall < i_host < i_drones < i_warp, seq
    assert any("没有无人机了" in s for s in bot.logs)


def test_hostiles_mean_immediate_warp():
    """**有敌对** -> 直接跳 ✓ 一架都不等 ✗（`drones_in_space` 根本不调 ✓）"""
    bot = EscapeBot(hostiles=2, drones_seq=(3, 3, 3))
    assert _escape(bot) is True
    seq = _order(bot)
    assert "drones_in_space" not in seq, seq
    assert any("不等无人机" in s for s in bot.logs)
    assert "menu:warp_0m" in seq


def test_waiting_is_based_on_drones_not_a_timer(monkeypatch):
    """用户（16:58）："不要设置等待秒数，**检测还有没有无人机**" ✓

    无人机一直有 ✓ -> 一直盯 ✓（没有任何计时器 ✓）；
    **等机期间敌对冒出来** -> 立刻跳 ✓（这是唯一的中止条件 ✓）。
    """
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)
    bot = EscapeBot(hostiles=0, always=3, hostiles_after=1)
    assert _escape(bot) is True
    assert any("等机的时候" in s and "立刻跳" in s for s in bot.logs)
    assert "menu:warp_0m" in _order(bot)


def test_unreadable_drone_count_means_none_in_space(monkeypatch):
    """用户（17:30）："**读不到无人机窗 是本地无无人机了吧，不是读不到窗口了吧**" ✓

    数不出架数 = **本地没有无人机** ✓ -> 按 0 架处理 ✓ **直接跳** ✓（不多等 ✗）。
    """
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)

    class Blind(EscapeBot):
        def drones_in_space(self):
            self.calls.append(("drones_in_space",))
            return None

    bot = Blind(hostiles=0)
    assert _escape(bot) is True
    assert any("本地没有无人机" in s for s in bot.logs)
    assert "menu:warp_0m" in _order(bot)


def test_stop_request_ends_the_wait(monkeypatch):
    """用户按「停」-> 不再等 ✓（同样不靠计时器 ✓）"""
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)
    bot = EscapeBot(hostiles=0, always=2)
    bot.should_stop = lambda: True
    assert _escape(bot) is True
    assert any("被要求停下" in s for s in bot.logs)


def test_no_timeout_setting_any_more():
    """**不要再有"等待秒数"这种设置** ✓（用户 16:58 明确否掉 ✗）"""
    assert not hasattr(settings, "无人机回收等待秒数")


# ---------------------------------------------------------------- 跑路耗时 ✓

def test_escape_logs_the_timing_line(monkeypatch):
    """跑完打一行 **⏱ 跑路总耗时** ✓（用户 2026-10-22 10:1x："看一下来敌对时的跃迁速度" ✓）

    要能看出来时间花在哪 ✓：找目标 / 朝向 / 收机 / 看敌对等机 / 跃迁+确认 ✓。
    """
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)
    bot = EscapeBot(hostiles=0, drones_seq=(2, 0))
    assert _escape(bot) is True
    line = next((s for s in bot.logs if "⏱ 跑路总耗时" in s), None)
    assert line is not None, bot.logs
    for stage in ("找目标", "朝向", "收机", "看敌对/等机", "跃迁+确认"):
        assert stage in line, line


def test_timing_line_survives_the_failure_path(monkeypatch):
    """跑不出去（手动跳）也要报耗时 ✓ —— 不然"慢在哪"永远不知道 ✗"""
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)

    class Broken(EscapeBot):
        def friendly_rows(self):
            return []

        def _table_rows(self, box):
            return []

    bot = Broken(hostiles=0)
    assert _escape(bot) is False
    assert any("⏱ 跑路总耗时" in s for s in bot.logs)


def test_format_escape_timing():
    """格式化：总耗时 + 各阶段 ✓（阶段按发生顺序 ✓）"""
    from autobot.client import format_escape_timing

    line = format_escape_timing([("找目标", 2.4), ("朝向", 2.6),
                                 ("收机", 0.3), ("跃迁+确认", 2.5)], 7.8)
    assert "7.8 秒" in line
    assert line.index("找目标") < line.index("朝向") < line.index("跃迁+确认")
    assert format_escape_timing([], 1.234).startswith("⏱ 跑路总耗时")
