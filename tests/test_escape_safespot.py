"""跑路①「安全点」：**认窗时认到才用** ✓（2026-10-20 用户提的 ✓）

用户："预检没识别安全点，流程是不是就可以直接跳过跳安全点了" ✓ —— 对 ✓。
没认到还去读它：OCR 白跑 2~3 秒 ✗ + ``_win_box`` 触发整窗重认 3~7 秒 ✗，
出红名的时候这几秒是要命的 ✓。
"""

from __future__ import annotations

from autobot.client import BotClient


def _bot(detected: set, *, windows_fails: bool = False) -> BotClient:
    bot = BotClient.__new__(BotClient)          # 不连游戏 ✓
    bot._detected = set(detected)

    def windows(*a, **k):
        if windows_fails:
            raise RuntimeError("认窗挂了")
        return {}

    bot.windows = windows
    return bot


def test_safespot_missing_is_skipped():
    bot = _bot({"scanner", "local", "spawn", "friendly"})
    assert bot._can_use_safespot() is False


def test_safespot_detected_is_used():
    bot = _bot({"scanner", "local", "safespot"})
    assert bot._can_use_safespot() is True


def test_windows_failure_means_skip():
    """认窗本身炸了 -> 当没有 ✓（逃命时别在这上面耗 ✗）"""
    bot = _bot(set(), windows_fails=True)
    assert bot._can_use_safespot() is False
