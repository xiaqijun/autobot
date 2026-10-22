"""「敌对」总览窗 ✓ —— 用户 2026-10-22 16:4x："没有敌对但是识别到了敌对，是不是本地区域识别错了"

**是"那块区域现在不是敌对窗"** ✗ —— `hostiles_on_grid` 用的是**固定区域**
（`敌对视窗区域` ✓）：窗被挪走 / 关掉 / 换成别的窗时 ✗，那块地方照样能读到一堆字 ✓
-> "9 行" ✗ -> 白跑一次（16:40:16 那跑路花了 65.8 秒 ✓）。

修法：先验**标题/表头**（`looks_like_overview` ✓）—— 不像敌对窗就返回 `None`
（= 这块不算数 ✓ 统计算不出 ✓），并且把读到的行**打出来**（下次一眼看出读到了什么 ✓）。
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from autobot.client import BotClient, looks_like_overview


def test_header_words_mean_it_is_an_overview_window():
    assert looks_like_overview("敌对 距离 名字 类型 没有发现任何东西", "敌对") is True
    assert looks_like_overview("距离 名字 类型", "敌对") is True      # 没读全标题也算 ✓
    assert looks_like_overview("距离 类型 36km 皮特", "敌对") is True


def test_fleet_rows_without_header_do_not_count():
    """只有一堆名字、没有标题/表头 -> **不像总览窗** ✓"""
    assert looks_like_overview("36km 皮特消灭者 29km 皮特篡夺者", "敌对") is False
    assert looks_like_overview("", "敌对") is False


class _Bot:
    """够 `hostiles_on_grid` 用 ✓"""

    def __init__(self, items, *, box=(100, 200, 400, 600)):
        self._items = items
        self._box = box
        self._hostile_cache = None
        self.profile = SimpleNamespace(rect=lambda *a, **k: None)
        self.settings = SimpleNamespace(敌对视窗区域=box)
        self.ocr = SimpleNamespace(read=self._read)
        self.logs: list[str] = []

    def _read(self, img, *, region=None):
        return list(self._items)

    def grab(self):
        return np.zeros((700, 500, 3), np.uint8)

    def say(self, msg=""):
        self.logs.append(str(msg))


def _count(items):
    bot = _Bot(items)
    return BotClient.hostiles_on_grid(bot), bot


def test_not_the_hostile_window_returns_none():
    """那块区域不是敌对窗 -> ``None`` ✓（**不报有人** ✗）"""
    n, bot = _count([("36km 皮特消灭者", 0.9, (5, 60, 150, 74))])
    assert n is None
    assert any("不在设定位置" in s for s in bot.logs)


def test_real_hostile_window_counts_rows():
    items = [
        ("敌对", 0.99, (5, 5, 40, 20)),
        ("距离", 0.9, (5, 30, 40, 44)),
        ("5km Avery Cain", 0.9, (5, 60, 150, 74)),
        ("30km Texan in Saigon", 0.9, (5, 90, 150, 104)),
    ]
    n, bot = _count(items)
    assert n == 2
    assert any("「敌对」窗读到 2 行" in s for s in bot.logs)


def test_empty_hostile_window_is_zero():
    items = [
        ("敌对", 0.99, (5, 5, 40, 20)),
        ("距离", 0.9, (5, 30, 40, 44)),
        ("没有发现任何东西", 0.99, (5, 60, 240, 74)),
    ]
    n, _bot = _count(items)
    assert n == 0


# ---------------------------------------------------------------- 先看本地 ✓

class _HABot:
    """够 `hostile_alarm` 用 ✓"""

    def __init__(self, grid, local_rows=()):
        self._grid = grid
        self._local = list(local_rows)
        self.logs: list[str] = []

    def hostiles_on_grid(self):
        return self._grid

    def enemies_in_local(self):
        return list(self._local)

    def say(self, msg=""):
        self.logs.append(str(msg))


def test_hostile_window_alone_is_not_enough():
    """用户 2026-10-22 17:0x："**先看本地列表是否有敌对啊**" ✓

    敌对窗有 9 行、本地一个红名都没有 -> **不跑** ✓（16:40 那次 65 秒白跑 ✗）
    """
    bot = _HABot(9, [])
    assert BotClient.hostile_alarm(bot) is False
    assert any("本地列表里没有敌方" in s for s in bot.logs)


def test_hostile_window_plus_local_red_is_dangerous():
    bot = _HABot(1, [(10, 20, 5)])
    assert BotClient.hostile_alarm(bot) is True
    assert bot.logs == []


def test_no_rows_means_calm():
    assert BotClient.hostile_alarm(_HABot(0, [])) is False
    assert BotClient.hostile_alarm(_HABot(None, [])) is False


def test_local_red_alone_is_handled_elsewhere():
    """本地红名**单独**出现时这条不算 ✓ —— 那是 `watch` 里 1 秒一次的本地检查 ✓"""
    assert BotClient.hostile_alarm(_HABot(0, [(1, 2, 3)])) is False


# ---------------------------------------------------------------- 怪的红色不算人 ✓

def test_npc_rows_are_not_people():
    """用户 2026-10-22 17:2x："**我怀疑怪的红色影响到了敌对框**" ✓

    「敌对」总览过滤器放宽时海盗也会列进来 ✓ 而且本来就是红的 ✓ —— 那不是玩家 ✗。
    """
    from autobot.client import npc_like

    assert npc_like("36km 皮特消灭者") is True
    assert npc_like("22km 皮特篡夺者*") is True
    assert npc_like("48km 灾难皮特姆") is True
    assert npc_like("5km 加达里海军金星") is True
    assert npc_like("Avery Cain") is False
    assert npc_like("Texan in Saigon") is False


def test_hostile_window_full_of_rats_is_zero():
    """敌对窗里全是怪 -> **0 行** ✓（不是 9 行 ✗）"""
    items = [
        ("敌对", 0.99, (5, 5, 40, 20)),
        ("距离", 0.9, (5, 30, 40, 44)),
        ("36km 皮特消灭者", 0.9, (5, 60, 150, 74)),
        ("22km 皮特篡夺者", 0.9, (5, 90, 150, 104)),
        ("48km 灾难皮特姆", 0.9, (5, 120, 150, 134)),
    ]
    n, bot = _count(items)
    assert n == 0
    assert any("怪/残骸" in s for s in bot.logs)


def test_mixed_window_counts_only_players():
    items = [
        ("敌对", 0.99, (5, 5, 40, 20)),
        ("距离", 0.9, (5, 30, 40, 44)),
        ("36km 皮特消灭者", 0.9, (5, 60, 150, 74)),
        ("5km Avery Cain", 0.9, (5, 90, 150, 104)),
    ]
    n, _bot = _count(items)
    assert n == 1
