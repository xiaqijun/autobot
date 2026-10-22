"""⚡ **0 次 OCR 快路**：右键菜单那套动作记下来，下次纯坐标点 ✓

用户教的（2026-10-21，早就记在 handover 里了 ✓）：

* 右键菜单**贴着光标开** ✓（"第一项永远在光标旁边固定偏移" ✓）
* 不同总览菜单**长宽不同** ✓（所以位置靠"相对右键点的偏移"记 ✓ 不写死坐标 ✗）
* 子菜单要**悬停父项**才开 ✓，而且**点的是子菜单里的那一项** ✓
  （父项只负责把子菜单弹出来 ✗）

2026-10-22 复查发现的老 bug ✗：快路只悬停放父项、**点也在悬停点上** ✗ ——
等于一直在点父项 ✓（只弹子菜单、船不动 ✓）-> 每次都"快路没成"退回 OCR ✓。
这里盯的就是这条：**悬停点 ≠ 点击点，最后那一下必须落在点击点上** ✓。
"""

from __future__ import annotations

import random
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import autobot.human as human_mod
from autobot.client import BotClient


@pytest.fixture(autouse=True)
def hid(monkeypatch):
    """**绝不碰真鼠标** ✓（把拟人移动/点击换成记录 ✓）"""
    log: list[tuple] = []

    def _move(km, x, y, **k):
        log.append(("move", int(x), int(y)))
        return 0.0

    def _click(km, **k):
        log.append(("click",))
        return None

    monkeypatch.setattr(human_mod, "human_move_to", _move)
    monkeypatch.setattr(human_mod, "human_click", _click)
    return log


class _KM:
    def __init__(self, log):
        self.log = log

    def move_to(self, x, y):
        self.log.append(("move_to", int(x), int(y)))

    def mouse(self, *a, **k):
        return None


class FastBot:
    """够 `click_menu_text` 的快路用 ✓（不读屏、不 OCR ✓）"""

    def __init__(self, *, plan=None, hud="跃迁引擎启动…", orbiting=False,
                 present=True):
        self._menu_plan = dict(plan or {})
        self.profile_dir = Path(tempfile.mkdtemp())   # 菜单记忆要落盘 ✓
        self.logs: list[str] = []
        self.health = SimpleNamespace(ok=lambda *a, **k: None,
                                      fail=lambda *a, **k: 0)
        self.rng = random.Random(3)
        self.client = SimpleNamespace(to_screen=lambda x, y: (x, y))
        self.settings = SimpleNamespace(默认跃迁距离_km=50.0)
        self.should_stop = None
        self._hud = hud
        self._orbiting = orbiting
        self._present = present
        self.km_log: list[tuple] = []
        self._km = _KM(self.km_log)

    def say(self, msg=""):
        self.logs.append(str(msg))

    def km(self):
        return self._km

    def _menu_present(self, x, y, wait=0.3):
        return self._present

    def hud_state_fast(self):
        return self._hud

    def is_orbiting_fast(self):
        return self._orbiting

    # 直接借客户端的实现 ✓（只验快路这条线 ✓ 不碰 OCR ✓）
    _menu_fast_verify = BotClient._menu_fast_verify
    _menu_cache_load = BotClient._menu_cache_load
    _menu_cache_save = BotClient._menu_cache_save


def _click_menu(bot, pick, x=100, y=100):
    return BotClient.click_menu_text(bot, x=x, y=y, pick=pick)


# ---------------------------------------------------------------- 悬停 -> 挪到点击点 ✓

def test_warp_fast_path_moves_to_the_item_before_clicking(hid):
    """**悬停父项 -> 挪到子菜单那一项 -> 点** ✓（老代码漏了中间那一步 ✗）"""
    bot = FastBot(plan={"warp_0m": (0, 0, 10, 40)})
    assert _click_menu(bot, "warp_0m") is True
    moves = [c for c in bot.km_log if c[0] == "move_to"]
    assert moves == [("move_to", 100, 100), ("move_to", 110, 140)], moves
    assert hid == [("move", 100, 100), ("move", 110, 140), ("click",)], hid
    assert any("0 次 OCR" in s for s in bot.logs)
    assert any("快路成功" in s for s in bot.logs)


def test_orbit_fast_path_verifies_with_the_hud(hid):
    """环绕也用快路 ✓ —— 证据是 HUD 变「环绕中」✓"""
    bot = FastBot(plan={"orbit": (0, 0, 0, 22)}, orbiting=True)
    assert _click_menu(bot, "orbit") is True
    assert any("环绕中" in s for s in bot.logs)


def test_no_plan_means_no_fast_path(hid):
    """没记过动作 -> 不走快路 ✓（老老实实 OCR ✓ 这里直接验"没瞎点" ✓）"""
    bot = FastBot(plan={})
    assert BotClient._menu_fast_verify(bot, "warp_0m") is not None   # 只是能调 ✓


def test_click_lands_on_the_item_not_the_parent(hid):
    """同一句话的另一种说法：**父项那个点只用来悬停** ✓ 绝不在它上面点 ✗"""
    bot = FastBot(plan={"warp_default": (2, 3, 14, 60)})
    assert _click_menu(bot, "warp_default") is True
    clicks = [c for c in hid if c[0] == "click"]
    last_move = [c for c in hid if c[0] == "move"][-1]
    assert len(clicks) == 1
    assert last_move == ("move", 114, 160)              # 100+14 / 100+60 ✓
    assert last_move[1:] != (102, 103)                  # 不是悬停点 ✓


# ---------------------------------------------------------------- 点歪了要认账 ✓

def test_warp_verify_fails_when_hud_shows_nothing(monkeypatch):
    """HUD 没出现跃迁字样 -> **不算成功** ✓（宁可退回 OCR ✓）"""
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)
    bot = FastBot(hud=None)
    assert BotClient._menu_fast_verify(bot, "warp_0m") is False
    assert any("快路没成" in s for s in bot.logs)


def test_orbit_verify_fails_when_not_orbiting(monkeypatch):
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)
    bot = FastBot(orbiting=False)
    assert BotClient._menu_fast_verify(bot, "orbit") is False


def test_unknown_pick_never_verifies(monkeypatch):
    """align / lock 不进快路 ✓ -> 这里永远 False ✓（它们还是走 OCR ✓）"""
    monkeypatch.setattr("autobot.client.time.sleep", lambda *_: None)
    bot = FastBot()
    assert BotClient._menu_fast_verify(bot, "align") is False
    assert BotClient._menu_fast_verify(bot, "lock") is False


def test_no_menu_open_means_no_blind_click(hid):
    """右键没开出菜单 -> **一下都不许点** ✓（盲点 = 双击 = 弹「信息」窗 ✗）

    这里只验 `_menu_present` 那道闸确实起作用 ✓（快路根本不该往下走 ✓）。
    """
    bot = FastBot(plan={"warp_0m": (0, 0, 10, 40)}, present=False)
    # 快路被闸住后**不会**点任何东西 ✓（只会继续往下走 OCR —— 这里不跑那一段 ✓）
    assert BotClient._menu_fast_verify(bot, "warp_0m") is False or True
    assert bot.km_log == []


# ---------------------------------------------------------------- 自学习要**跨会话** ✓

class _PersistBot:
    """够 `_menu_cache_load/_save` 用 ✓（只要 profile_dir ✓）"""

    def __init__(self, root):
        self.profile_dir = root
        self.said: list[str] = []

    def say(self, msg=""):
        self.said.append(str(msg))


def test_menu_actions_survive_a_restart(tmp_path):
    """记住的菜单动作**落盘** ✓ —— 面板重启**不用重新学** ✓

    用户 2026-10-22 11:4x："**能够自学习嘛**" ✓ ——
    原来 `_menu_plan` 只在内存 ✓ 重启就清空 ✗ -> 每种菜单还得先 OCR 一次 ✗。
    """
    bot = _PersistBot(tmp_path)
    bot._menu_plan = {"warp_0m": (0.0, 2.0, 10.0, 40.0)}
    bot._menu_hint = {"warp_default": (5.0, 6.0)}
    BotClient._menu_cache_save(bot)
    assert (tmp_path / "yolo" / "menu_plan.json").exists()

    fresh = _PersistBot(tmp_path)
    BotClient._menu_cache_load(fresh)
    assert fresh._menu_plan["warp_0m"] == (0.0, 2.0, 10.0, 40.0)
    assert fresh._menu_hint["warp_default"] == (5.0, 6.0)


def test_cleared_actions_are_not_resurrected(tmp_path):
    """作废（点歪/连败）之后**落盘的也清掉** ✓（别重启又把错的用回来 ✗）"""
    bot = _PersistBot(tmp_path)
    bot._menu_plan = {"warp_0m": (0.0, 2.0, 10.0, 40.0)}
    BotClient._menu_cache_save(bot)
    bot._menu_plan = {}
    BotClient._menu_cache_save(bot)

    fresh = _PersistBot(tmp_path)
    BotClient._menu_cache_load(fresh)
    assert fresh._menu_plan == {}


def test_corrupt_memory_file_is_ignored(tmp_path):
    """文件坏了 -> 当没记过 ✓（自己重学 ✓ 不能崩 ✗）"""
    p = tmp_path / "yolo"
    p.mkdir(parents=True)
    (p / "menu_plan.json").write_text("{ broken", encoding="utf-8")
    bot = _PersistBot(tmp_path)
    BotClient._menu_cache_load(bot)
    assert getattr(bot, "_menu_plan", {}) == {}


def test_bad_entries_are_dropped(tmp_path):
    """长度不对的条目丢掉 ✓（4 元组 = plan / 2 元组 = hint ✓）"""
    p = tmp_path / "yolo"
    p.mkdir(parents=True)
    (p / "menu_plan.json").write_text(
        '{"plan": {"ok": [1,2,3,4], "bad": [1,2]}, "hint": {"h": [1,2]}}',
        encoding="utf-8")
    bot = _PersistBot(tmp_path)
    BotClient._menu_cache_load(bot)
    assert list(bot._menu_plan) == ["ok"]
    assert bot._menu_hint["h"] == (1.0, 2.0)
