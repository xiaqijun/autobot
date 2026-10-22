"""**明明在环绕中，却识别不到** ✗ —— 用户 2026-10-22 13:1x

现场：船一直在绕 ✓，HUD 上也写着「环绕中」✓，但 `is_orbiting()` 偶尔给 `False` ✗ ->
`keep_orbiting` 每 3 秒补一发环绕 ✓ -> 用户看到"一直在重复环绕" ✗。

修法（`BotClient.is_orbiting` ✓）：

1. 模板快路**连问 3 次**（间隔 0.12 s ✓）—— HUD 那一小块偶尔会闪 ✓，
   **只要有一次**读到「环绕」就算在环绕 ✓
2. 3 次都不是，但读到的是**明确的别的状态**（接近/停靠/跃迁 ✓）-> 真的没在绕 ✓
   （**不再**多花 1.4 秒 OCR ✗）
3. 3 次都读不出东西 -> **OCR 确认一次** ✓（`hud_status` ✓ 有 8 秒缓存 ✓）
"""

from __future__ import annotations

import pytest

import autobot.client as client_mod
from autobot.client import BotClient


class _Bot:
    """只喂 `hud_state_fast` / `hud_status` ✓"""

    def __init__(self, texts, *, ocr_text=""):
        self._texts = list(texts)
        self._ocr_text = ocr_text
        self.ocr_calls = 0

    def hud_state_fast(self):
        if len(self._texts) > 1:
            return self._texts.pop(0)
        return self._texts[0] if self._texts else None

    def hud_status(self):
        self.ocr_calls += 1
        return (False, self._ocr_text, 50.0)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(client_mod.time, "sleep", lambda *_: None)


def test_one_good_frame_is_enough():
    """三次里有一次读到「环绕中」-> **算在环绕** ✓（别因为闪一下就重绕 ✗）"""
    bot = _Bot(["", "环绕中", ""])
    assert BotClient.is_orbiting(bot) is True
    assert bot.ocr_calls == 0


def test_stable_orbit_is_true():
    bot = _Bot(["环绕中"])
    assert BotClient.is_orbiting(bot) is True


def test_clear_other_state_means_not_orbiting_without_ocr():
    """读到的明确是「接近中」-> 真的没在绕 ✓（省掉那 1.4 秒 OCR ✓）"""
    bot = _Bot(["接近中", "接近中", "接近中"])
    assert BotClient.is_orbiting(bot) is False
    assert bot.ocr_calls == 0


def test_unreadable_hud_falls_back_to_ocr():
    """三次都读不出东西 -> **OCR 确认一次** ✓（读不到不等于没绕 ✗）"""
    bot = _Bot([None, None, None], ocr_text="环绕中皮特消灭者")
    assert BotClient.is_orbiting(bot) is True
    assert bot.ocr_calls == 1


def test_ocr_says_no_orbit():
    bot = _Bot([None, None, None], ocr_text="接近中皮特消灭者")
    assert BotClient.is_orbiting(bot) is False
    assert bot.ocr_calls == 1


def test_ocr_failure_is_a_conservative_false():
    """OCR 也炸了 -> `False` ✓（保守：顶多多绕一次 ✓ 不能一直当"在绕" ✗）"""

    class Boom(_Bot):
        def hud_status(self):
            self.ocr_calls += 1
            raise RuntimeError("read 挂了")

    bot = Boom([None, None, None])
    assert BotClient.is_orbiting(bot) is False
