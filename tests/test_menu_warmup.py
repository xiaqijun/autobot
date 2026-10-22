"""**菜单预热** ✓ —— 用户 2026-10-22 17:4x："逃跑跃迁识别速度"

跑路 65.8 秒里，**等无人机 ~30 秒**是物理的（砍不掉 ✓），
但"**菜单第一次见**"要 OCR 4~13 秒 ✗ —— 预检时先右键一次学一遍 ✓，
之后 朝向 / 环绕 / 锁定 / 跃迁至0m 都是 glyph 快路 **~0.3 秒** ✓。

安全：只**右键 + 读字 + 点空白关菜单** ✓ —— 一个菜单项都不点 ✗。
"""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

import autobot.client as client_mod
from autobot.client import BotClient


class _Bot:
    def __init__(self, rows=()):
        self._rows = list(rows)
        self.logs: list[str] = []
        self.learned_items: list = []
        self.closed = 0
        self.right_clicks = 0
        self.client = SimpleNamespace()
        self.settings = SimpleNamespace()
        self.ocr = SimpleNamespace(read_fast=self._read_fast)
        self.glyphs = SimpleNamespace(learn=self._learn)

    def _read_fast(self, img, **k):
        return [("朝向该处", 0.9, (10, 10, 120, 26))]

    def _learn(self, img, items):
        self.learned_items = list(items)
        return len(items)

    def say(self, msg=""):
        self.logs.append(str(msg))

    def _win_box(self, cls, name):
        return (0, 0, 200, 200)

    def _table_rows(self, box, **k):
        return list(self._rows)

    def focus(self):
        return nullcontext()

    def _right_click_at(self, x, y):
        self.right_clicks += 1

    def close_menu_safe(self):
        self.closed += 1


def test_no_rows_means_skip():
    """四扇窗都是空的 -> 跳过 ✓（不右键、不点空白 ✓）"""
    bot = _Bot(rows=[])
    assert BotClient.warm_menu_cache(bot) == 0
    assert bot.right_clicks == 0
    assert any("都是空的" in s for s in bot.logs)


def test_learns_the_menu_without_clicking_any_item(monkeypatch):
    """有行 -> 右键 + 读字 + 学模板 + **点空白关菜单** ✓（不点任何菜单项 ✗）"""
    bot = _Bot(rows=[{"距离": "48km", "文本": "皮特消灭者", "框": (10, 20, 100, 40)}])
    bot._pre_click_frame = np.zeros((300, 300, 3), np.uint8)   # 右键前那一帧 ✓
    # 菜单面板：直接给一个矩形（真实那套差分/黑框逻辑不在这里测 ✓）
    monkeypatch.setattr(client_mod, "menu_rect_by_diff",
                        lambda *a, **k: (100, 100, 300, 200))
    monkeypatch.setattr(client_mod, "menu_rect_by_black_box",
                        lambda *a, **k: None)
    monkeypatch.setattr("autobot.actions.grab_frame",
                        lambda *a, **k: SimpleNamespace(image=np.zeros((300, 300, 3),
                                                                     np.uint8)))
    monkeypatch.setattr(client_mod.time, "sleep", lambda *_: None)
    monkeypatch.setattr(client_mod.cv2, "resize",
                        lambda img, *a, **k: np.zeros((150, 300, 3), np.uint8))
    n = BotClient.warm_menu_cache(bot)
    assert n == 1
    assert bot.right_clicks == 1
    assert bot.closed == 1                  # 菜单关掉了 ✓
    assert any("菜单预热" in s for s in bot.logs)
    assert bot.learned_items and bot.learned_items[0][0] == "朝向该处"


def test_menu_not_found_still_closes(monkeypatch):
    """菜单没认出来 -> 照样点空白关掉 ✓（别把菜单留在屏幕上 ✗）"""
    bot = _Bot(rows=[{"距离": "48km", "文本": "皮特消灭者", "框": (10, 20, 100, 40)}])
    monkeypatch.setattr(client_mod, "menu_rect_by_diff", lambda *a, **k: None)
    monkeypatch.setattr(client_mod, "menu_rect_by_black_box", lambda *a, **k: None)
    monkeypatch.setattr("autobot.actions.grab_frame",
                        lambda *a, **k: SimpleNamespace(image=np.zeros((300, 300, 3),
                                                                     np.uint8)))
    monkeypatch.setattr(client_mod.time, "sleep", lambda *_: None)
    assert BotClient.warm_menu_cache(bot) == 0
    assert bot.closed == 1
    assert any("没认出来" in s for s in bot.logs)


def test_never_raises(monkeypatch):
    """出错也不许把预检搞崩 ✓"""
    class Boom(_Bot):
        def _table_rows(self, box, **k):
            raise RuntimeError("读窗失败")

    bot = Boom(rows=[])
    assert BotClient.warm_menu_cache(bot) == 0
