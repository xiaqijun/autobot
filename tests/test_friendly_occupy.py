"""「有人才判不进入」—— 占点判定 + 冷却表 + 刷怪流程接线 ✓（都不需要游戏 ✓）

用户口径（2026-10-20）：
    **只有"有人"才判"不进入"** ✓ —— 刷怪窗空不算（那只是这站没货 ✓），
    **友军窗里有人**才算 ✓；判了就不打了 -> 拉黑这个站 -> **立刻跃迁走** ✓。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from autobot import anomalies
from autobot.anomalies import distance_km
from autobot.flows.rat import RatFlow
from autobot.site_cooldown import SiteCooldown, site_key


# ---------------------------------------------------------------- 距离换算

def test_distance_km_units():
    assert distance_km("12,345km") == pytest.approx(12345.0)
    assert distance_km("450m") == pytest.approx(0.45)
    assert distance_km("1au") == pytest.approx(anomalies.AU_KM)
    assert distance_km("13,394k") == pytest.approx(13_394_000.0)   # k = 千公里 ✓


def test_distance_km_garbage_is_inf():
    assert distance_km("") == float("inf")
    assert distance_km("没有发现任何东西") == float("inf")


# ---------------------------------------------------------------- 冷却表

def test_cooldown_blocks_and_expires():
    now = [1000.0]
    cd = SiteCooldown(ttl=600.0, clock=lambda: now[0])
    cd.block("NMD-768", note="有人占点")
    assert cd.blocked("NMD-768")
    assert cd.remaining("NMD-768") == pytest.approx(600.0)

    now[0] += 599.0
    assert cd.blocked("NMD-768")

    now[0] += 1.0                              # 到点了 ✓
    assert not cd.blocked("NMD-768")
    assert len(cd) == 0                        # 顺手清掉 ✓


def test_cooldown_empty_key_is_noop():
    cd = SiteCooldown()
    assert cd.block("") == 0.0
    assert len(cd) == 0


def test_cooldown_filtered_keeps_order():
    cd = SiteCooldown(ttl=600.0)
    cd.block("B")
    rows = [{"ID": "A"}, {"ID": "B"}, {"ID": "C"}]
    keep, skip = cd.filtered(rows)
    assert [r["ID"] for r in keep] == ["A", "C"]      # 顺序不变 ✓
    assert [r["ID"] for r in skip] == ["B"]


def test_cooldown_persists(tmp_path):
    p = tmp_path / "site_cooldown.json"
    cd = SiteCooldown(p, ttl=600.0)
    cd.block("NMD-768", note="有人占点")

    again = SiteCooldown(p, ttl=600.0)                # 重开面板 ✓
    assert again.blocked("NMD-768")
    assert len(again) == 1


def test_cooldown_corrupt_file_is_empty(tmp_path):
    p = tmp_path / "site_cooldown.json"
    p.write_text("{ 这不是 JSON", encoding="utf-8")
    cd = SiteCooldown(p)
    assert len(cd) == 0 and not cd.blocked("X")


def test_site_key_prefers_id():
    assert site_key({"ID": "NMD-768", "名字": "废弃的古斯塔斯老巢（难度8）"}) == "NMD-768"
    assert site_key({"名字": "废弃的古斯塔斯老巢"}) == "废弃的古斯塔斯老巢"
    assert site_key(None) == ""


# ---------------------------------------------------------------- 友军窗判定

def _bot(**settings):
    from autobot.client import BotClient

    bot = BotClient.__new__(BotClient)        # 不连游戏 ✓
    base = dict(友军检查=True, 友军距离阈值_km=100.0,
                友军排除词=["星门"], 自己的号=[])
    base.update(settings)
    bot.settings = SimpleNamespace(**base)
    bot.logs = []
    bot.say = lambda msg="", *a, **k: bot.logs.append(str(msg))
    return bot


def test_friendly_empty_window_means_nobody():
    bot = _bot()
    bot.friendly_rows = lambda: []            # 窗里「没有发现任何东西」✓
    assert bot.friendlies_in_friendly_window() == []


def test_friendly_near_is_occupation():
    bot = _bot()
    bot.friendly_rows = lambda: [
        {"距离": "12.5km", "文本": "Vexor 某某", "y": 10, "框": (0, 0, 1, 1)},
    ]
    who = bot.friendlies_in_friendly_window()
    assert len(who) == 1 and who[0]["km"] == pytest.approx(12.5)


def test_friendly_far_is_ignored():
    bot = _bot()
    bot.friendly_rows = lambda: [{"距离": "3.2au", "文本": "过路的", "y": 10}]
    assert bot.friendlies_in_friendly_window() == []


def test_friendly_gate_is_not_a_person():
    bot = _bot()
    bot.friendly_rows = lambda: [{"距离": "30km", "文本": "星门（某某）", "y": 10}]
    assert bot.friendlies_in_friendly_window() == []


def test_friendly_own_alt_is_exempt():
    bot = _bot(自己的号=["小号甲"])
    bot.friendly_rows = lambda: [{"距离": "5km", "文本": "小号甲 秃鹫级", "y": 10}]
    assert bot.friendlies_in_friendly_window() == []


def test_friendly_check_can_be_turned_off():
    bot = _bot(友军检查=False)
    bot.friendly_rows = lambda: [{"距离": "5km", "文本": "有人", "y": 10}]
    assert bot.friendlies_in_friendly_window() == []


def test_friendly_ocr_failure_counts_as_nobody():
    bot = _bot()

    def boom():
        raise RuntimeError("OCR 挂了")

    bot.friendly_rows = boom
    assert bot.friendlies_in_friendly_window() == []   # 读不到不跳走 ✓


# ---------------------------------------------------------------- 挑站跳过冷却

def test_pick_anomaly_skips_cooled_site():
    bot = _bot()
    bot.should_stop = None
    bot._cooldown = SiteCooldown(ttl=600.0)
    bot._cooldown.block("NMD-768")
    bot.read_anomalies = lambda: [
        {"距离": "2.1au", "ID": "NMD-768", "名字": "废弃的古斯塔斯老巢（难度8）",
         "keep": True},
        {"距离": "3.4au", "ID": "PPM-059", "名字": "废弃的古斯塔斯老巢（难度8）",
         "keep": True},
    ]
    t = bot.pick_anomaly()
    assert t is not None and t["ID"] == "PPM-059"


def test_pick_anomaly_all_cooled_waits():
    bot = _bot()
    bot.should_stop = None
    bot._cooldown = SiteCooldown(ttl=600.0)
    bot._cooldown.block("NMD-768")
    bot.read_anomalies = lambda: [
        {"距离": "2.1au", "ID": "NMD-768", "名字": "废弃的古斯塔斯老巢", "keep": True},
    ]
    assert bot.pick_anomaly() is None          # 全在冷却 -> 不瞎跳 ✓
    assert any("全在冷却里" in s for s in bot.logs)


# ---------------------------------------------------------------- 流程接线

class FakeBot:
    """够 RatFlow.cycle 跑一遍的最小替身 ✓（不碰游戏 ✓）"""

    def __init__(self, *, friendlies=(), landing="done", friendlies_rounds=None):
        self.settings = SimpleNamespace()
        self.cooldown = SiteCooldown(ttl=600.0)
        self.friendlies = list(friendlies)
        self._rounds = [list(r) for r in (friendlies_rounds or [])]
        self.landing = landing
        self.logs = []
        self.calls = []

    def say(self, msg="", *a, **k):
        self.logs.append(str(msg))

    def alarm(self, msg="", *a, **k):
        self.logs.append(str(msg))

    def pick_anomaly(self):
        self.calls.append("pick_anomaly")
        return {"距离": "2.1au", "ID": "NMD-768",
                "名字": "废弃的古斯塔斯老巢（难度8）"}

    def warp_to_anomaly(self, target):
        self.calls.append("warp")
        return True

    def ensure_modules(self, keys, *, what=""):
        self.calls.append("ensure_modules")
        return list(keys)

    def wait_landing(self, timeout, *, assume_warping=False):
        self.calls.append("wait_landing")
        return self.landing

    def friendlies_in_friendly_window(self):
        self.calls.append("friendlies")
        if self._rounds:
            return self._rounds.pop(0)
        return list(self.friendlies)

    def launch_drones(self):
        self.calls.append("launch_drones")
        return []

    def spawn_rows(self, *, fresh=False):
        self.calls.append("spawn_rows")
        return []

    def lock_and_attack(self, row):
        self.calls.append("lock")

    def orbit_first(self):
        self.calls.append("orbit")

    def module_status(self):
        return []

    def rat_count(self):
        return 0

    def watch(self, seconds, **kw):
        self.calls.append("watch")
        return "done"

    def recall_drones(self):
        self.calls.append("recall")
        return []

    def escape(self, *, no_escape=False):
        self.calls.append("escape")
        return True


def _args(**over):
    base = dict(travel=45.0, farm=300.0, no_escape=False,
                no_attack=False, no_friendly=False)
    base.update(over)
    return SimpleNamespace(**base)


def test_cycle_vacant_means_nobody_lands_drones():
    """落地发现有人 -> ``vacant`` ✓ 拉黑 ✓ **一架无人机都不放** ✓"""
    bot = FakeBot(friendlies=[{"距离": "9.8km", "文本": "Vexor 某某",
                               "km": 9.8, "框": (0, 0, 1, 1)}])
    out = RatFlow().cycle(bot, _args())
    assert out == "vacant"
    assert "launch_drones" not in bot.calls
    assert bot.cooldown.blocked("NMD-768")


def test_cycle_empty_window_with_nobody_still_farms():
    """刷怪窗空、**但是没人** -> 照常放机 ✓（"空"不是判据 ✗）"""
    bot = FakeBot(friendlies=[])
    out = RatFlow().cycle(bot, _args())
    assert out == "done"
    assert "launch_drones" in bot.calls
    assert not bot.cooldown.blocked("NMD-768")


def test_cycle_no_friendly_flag_skips_check():
    bot = FakeBot(friendlies=[{"距离": "9.8km", "文本": "有人",
                               "km": 9.8, "框": (0, 0, 1, 1)}])
    out = RatFlow().cycle(bot, _args(no_friendly=True))
    assert out == "done"
    assert "friendlies" not in bot.calls


def test_cycle_ghost_row_is_ignored():
    """第一眼像有人、隔 1 秒复查又空了 = 总览刷新的残影 ✓ 照常打 ✓"""
    bot = FakeBot(friendlies_rounds=[
        [{"距离": "9.8km", "文本": "残影", "km": 9.8, "框": (0, 0, 1, 1)}],
        [],
    ])
    out = RatFlow().cycle(bot, _args())
    assert out == "done"
    assert "launch_drones" in bot.calls
    assert not bot.cooldown.blocked("NMD-768")


def test_cycle_friendly_read_failure_keeps_farming():
    """读友军窗失败 -> 当没人 ✓（OCR 抽风不该白扔一个站 ✗）"""

    class Boom(FakeBot):
        def friendlies_in_friendly_window(self):
            raise RuntimeError("OCR 挂了")

    bot = Boom()
    assert RatFlow().cycle(bot, _args()) == "done"
    assert "launch_drones" in bot.calls
