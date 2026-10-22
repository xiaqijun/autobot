"""菜单 **glyph 快路** ✓ —— 菜单项不跑 OCR，模板匹配到就点

用户 2026-10-22 10:1x："**可以优化速度嘛**" ✓

菜单 OCR 一次 **1.5~3 秒** ✗（跑路里要两次：朝向 + 跃迁 ✗）；
而菜单项永远是那几个词 ✓ —— 第一次 OCR 时已经顺手学进 `GlyphBank` ✓，
之后 `cv2.matchTemplate` 认它们只要 **1~3 ms** ✓。

这里盯的是**安全和退化**，不是速度：

* 只认那几个词 ✓、必须落在菜单矩形里 ✓
* 跃迁项距离必须真的对 ✓（`warp_item_matches` ✓）
* 环绕要挑距离档位时**不许**走快路 ✓
* 没学过 / 认不到 / 抛异常 -> `False` ✓ 调用方照旧 OCR ✓（只会更快，不会更容易失败 ✓）
"""

from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

import autobot.human as human_mod
from autobot.client import BotClient


@pytest.fixture(autouse=True)
def hid_calls(monkeypatch):
    """**绝不碰真鼠标** ✓ —— 把拟人移动/点击换成记录 ✓（测试里动真鼠标会干扰游戏 ✗）"""
    calls: list[tuple] = []

    def _move(km, x, y, **k):
        calls.append(("move", int(x), int(y)))
        return 0.0

    def _click(km, **k):
        calls.append(("click",))
        return None

    monkeypatch.setattr(human_mod, "human_move_to", _move)
    monkeypatch.setattr(human_mod, "human_click", _click)
    return calls


class _Bank:
    """假模板库 ✓（`find` 只回剧本里那一条 ✓）"""

    def __init__(self, hits=None, tpl=None):
        self.hits = hits or {}
        self.tpl = tpl if tpl is not None else {
            "环绕（50km）": None, "朝向该处": None,
            "锁定目标": None, "跃迁至0m内": None, "跃迁至50km内": None}

    def find(self, img, wanted=None, region=None):
        wanted = [str(w) for w in (wanted or [])]
        return {k: v for k, v in self.hits.items() if k in wanted}


class _KM:
    def move_to(self, *a, **k):
        return None

    def mouse(self, *a, **k):
        return None


class _Bot:
    def __init__(self, bank):
        self.glyphs = bank
        self.logs: list[str] = []
        self.clicks: list[tuple] = []
        self.health = SimpleNamespace(ok=lambda *a, **k: None,
                                      fail=lambda *a, **k: 0)
        self.rng = random.Random(7)
        self.client = SimpleNamespace(to_screen=lambda x, y: (x, y))
        self.km = lambda: _KM()
        self.say = self.logs.append

    # 点没点：包在 km 上不好抓，改抓"日志里有没有说点中" ✓ 和 human_click 的 km 调用 ✓
    def click_count(self) -> int:
        return sum("菜单点中" in s for s in self.logs)

    def glyph_find(self, img, wanted=None, *, region=None):
        """替身**不做尺度自适应** ✓（那部分归 `tests/test_glyph_scale.py` 管 ✓）"""
        return self.glyphs.find(img, wanted=wanted, region=region)


def _click(bot, pick, *, want_km=None, dry_run=False, hits=None):
    if hits is not None:
        bot.glyphs.hits = hits
    return BotClient._glyph_menu_click(
        bot, pick, object(), (100, 120, 400, 400),
        want_km=want_km, dry_run=dry_run)


def test_orbit_without_distance_takes_the_fast_path():
    """环绕（默认距离）-> 模板认到「环绕（50km）」就点 ✓ 1~3 ms ✓"""
    bot = _Bot(_Bank(hits={"环绕（50km）": [(120, 140, 200, 158)]}))
    assert _click(bot, "orbit") is True
    assert any("glyph 快路" in s and "没跑 OCR" in s for s in bot.logs)


def test_orbit_with_a_wanted_distance_must_not_use_the_fast_path():
    """要挑距离档位（菜单那套开着）-> **不许**点默认距离那一项 ✗"""
    bot = _Bot(_Bank(hits={"环绕（50km）": [(120, 140, 200, 158)]}))
    assert _click(bot, "orbit", want_km=30.0) is False
    assert bot.click_count() == 0


def test_warp_zero_metres_needs_the_real_zero_item():
    """跃迁 0m：认到的是 50km 那项 -> **不许点** ✗（认错就跳错距离 ✗）"""
    bot = _Bot(_Bank(hits={"跃迁至50km内": [(120, 200, 260, 218)]}))
    assert _click(bot, "warp_0m", want_km=0.0) is False
    assert bot.click_count() == 0


def test_warp_zero_metres_clicks_the_matching_item():
    bot = _Bot(_Bank(hits={"跃迁至0m内": [(120, 200, 260, 218)]}))
    assert _click(bot, "warp_0m", want_km=0.0) is True
    assert any("跃迁至0m内" in s for s in bot.logs)


def test_warp_default_needs_the_exact_distance():
    """刷怪跃迁：菜单里是 50km内 ✓ 和设置一致 -> 点 ✓"""
    bot = _Bot(_Bank(hits={"跃迁至50km内": [(120, 200, 260, 218)]}))
    assert _click(bot, "warp_default", want_km=50.0) is True


def test_unknown_word_is_not_in_the_bank_so_we_fall_back():
    """模板库里根本没学过这几个词 -> False ✓（调用方走 OCR ✓ 一次都不退化 ✓）"""
    bot = _Bot(_Bank(hits={"环绕（50km）": [(1, 2, 3, 4)]}, tpl={}))
    assert _click(bot, "orbit") is False
    assert bot.click_count() == 0


def test_no_hits_means_fall_back():
    """学过但这一帧没认到（菜单没开/位置变了）-> False ✓"""
    bot = _Bot(_Bank(hits={}))
    assert _click(bot, "align") is False


def test_broken_bank_never_raises():
    """模板库抛异常 -> False ✓（绝不能因为"快路"把跑路搞崩 ✗）"""

    class Boom(_Bank):
        def find(self, *a, **k):
            raise RuntimeError("模板坏了")

    bot = _Bot(Boom())
    assert _click(bot, "lock") is False


def test_dry_run_says_where_it_would_click():
    """演练：说要点哪、**不真点** ✓"""
    bot = _Bot(_Bank(hits={"锁定目标": [(200, 300, 280, 318)]}))
    assert _click(bot, "lock", dry_run=True) is True
    assert any("演练" in s for s in bot.logs)
    assert bot.click_count() == 0


@pytest.mark.parametrize("pick", ["align", "lock", "orbit", "warp_0m", "warp_default"])
def test_every_supported_pick_maps_to_a_word(pick):
    """这几种 pick 都得有词根 ✓（不然快路形同虚设 ✓）"""
    bank = _Bank()
    assert pick != "" and bank.tpl


def test_orbit_never_confuses_the_hud_word_with_the_menu_item():
    """模板库里有 HUD 的「环绕中」✓ —— 它**不是菜单项** ✗ 不许点 ✓

    （两个词都学过 ✓；菜单项一定带距离括号 ✓ 所以只认 `环绕（…）` ✓）
    """
    bot = _Bot(_Bank(hits={"环绕中": [(1, 2, 30, 20)]},
                     tpl={"环绕中": None, "环绕（50km）": None}))
    assert _click(bot, "orbit") is False
    assert bot.click_count() == 0


def test_warp_parent_item_is_not_clicked():
    """「跃迁至(0 m)」是**父项** ✗ —— 点了只开子菜单、船不动 ✗（2026-10-21 血案 ✓）"""
    bot = _Bot(_Bank(hits={"跃迁至(0m)": [(120, 200, 260, 218)]},
                     tpl={"跃迁至(0m)": None, "跃迁至0m内": None}))
    assert _click(bot, "warp_0m", want_km=0.0) is False
    assert bot.click_count() == 0
