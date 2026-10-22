"""glyph 的**尺度自适应** ✓ —— 换分辨率/UI 缩放**不重学** ✓

用户 2026-10-22 11:3x："**不可能重学啊，每次改变都要重学**" ✓

做法：模板保持原样 ✓，把**当前画面缩到模板的尺度**再匹配（`GlyphBank.find_scaled` ✓），
逐档试 `SCALE_LADDER` ✓；命中就记下 scale（`glyphs/scales.json` ✓ 按分辨率分开 ✓），
下次第一个试它 ✓ —— 于是"变一次重学一次"变成"变一次量一次" ✓。
"""

from __future__ import annotations

import numpy as np
import pytest

from autobot.glyphs import (SCALE_LADDER, GlyphBank, scale_load,
                            scale_save)


def _pattern() -> np.ndarray:
    """一个**固定**的 8×12 小图 ✓（随机但固定种子 ✓ 免得和别的形状撞 ✓）"""
    rng = np.random.RandomState(7)
    return ((rng.rand(8, 12) > 0.5).astype(np.uint8) * 255)


def _bank(tmp_path, tpl) -> GlyphBank:
    bank = GlyphBank(tmp_path, name="t", autosave=False)
    bank.tpl["测试词"] = tpl
    bank.score["测试词"] = 0.99
    return bank


def test_finds_a_pattern_that_is_three_times_bigger(tmp_path):
    """画面里的字比模板大 3 倍 -> **缩回去**再比 ✓（不重学 ✓）"""
    tpl = _pattern()
    bank = _bank(tmp_path, tpl)
    img = np.zeros((80, 80), np.uint8)
    big = np.kron(tpl, np.ones((3, 3), np.uint8)).astype(np.uint8)   # 精确放大 3 倍 ✓
    img[10:10 + big.shape[0], 15:15 + big.shape[1]] = big
    hits, used = bank.find_scaled(img, ["测试词"], scales=[1.0, 3.0])
    assert used == 3.0
    assert "测试词" in hits
    x1, y1, x2, y2 = hits["测试词"][0]
    assert abs(x1 - 15) <= 2 and abs(y1 - 10) <= 2, (x1, y1)
    assert abs((x2 - x1) - 36) <= 3 and abs((y2 - y1) - 24) <= 3, (x2 - x1, y2 - y1)


def test_hits_at_scale_one_are_unchanged(tmp_path):
    """同一尺度的老路径**不变** ✓（1.0 命中就立刻返回 ✓ 别多跑阶梯 ✓）"""
    tpl = _pattern()
    bank = _bank(tmp_path, tpl)
    img = np.zeros((60, 60), np.uint8)
    img[20:28, 20:32] = tpl
    hits, used = bank.find_scaled(img, ["测试词"], scales=[1.0, 3.0])
    assert used == 1.0
    x1, y1, _x2, _y2 = hits["测试词"][0]
    assert (x1, y1) == (20, 20)


def test_region_argument_is_mapped_back_to_screen_coords(tmp_path):
    """给了 region 时，返回的框还是**画面坐标** ✓（不是区域内的相对坐标 ✗）"""
    tpl = _pattern()
    bank = _bank(tmp_path, tpl)
    img = np.zeros((120, 120), np.uint8)
    big = np.kron(tpl, np.ones((2, 2), np.uint8)).astype(np.uint8)
    img[50:50 + big.shape[0], 60:60 + big.shape[1]] = big
    hits, used = bank.find_scaled(img, ["测试词"], region=(40, 40, 120, 120),
                                  scales=[1.0, 2.0])
    assert used == 2.0
    x1, y1, _x2, _y2 = hits["测试词"][0]
    assert abs(x1 - 60) <= 2 and abs(y1 - 50) <= 2, (x1, y1)


def test_no_match_returns_none_scale(tmp_path):
    """一个都对不上 -> ``({}, None)`` ✓（调用方走 OCR ✓ 不猜 ✗）"""
    bank = _bank(tmp_path, _pattern())
    img = np.zeros((60, 60), np.uint8)
    img[10:18, 10:22] = 255                       # 一块纯白：不是那个词 ✓
    hits, used = bank.find_scaled(img, ["测试词"], scales=[1.0, 2.0])
    assert hits == {} and used is None


def test_scale_ladder_starts_at_one_and_covers_ui_scaling():
    """阶梯要覆盖常见的 UI 缩放 ✓（1.0 在第一位 ✓ 范围约 ±40% ✓）"""
    assert SCALE_LADDER[0] == 1.0
    assert min(SCALE_LADDER) <= 0.7 and max(SCALE_LADDER) >= 1.35


# ---------------------------------------------------------------- 记住尺度 ✓

def test_scale_roundtrip(tmp_path):
    p = tmp_path / "scales.json"
    assert scale_load(p, "1920x1032") is None
    scale_save(p, "1920x1032", 1.25)
    assert scale_load(p, "1920x1032") == 1.25
    # 另一块分辨率互不影响 ✓
    assert scale_load(p, "2560x1440") is None
    scale_save(p, "2560x1440", 1.5)
    assert scale_load(p, "1920x1032") == 1.25
    assert scale_load(p, "2560x1440") == 1.5


def test_scale_clear(tmp_path):
    p = tmp_path / "scales.json"
    scale_save(p, "1920x1032", 1.08)
    scale_save(p, "1920x1032", None)
    assert scale_load(p, "1920x1032") is None


def test_scale_file_survives_garbage(tmp_path):
    """文件坏了 / 是空 -> 当没记过 ✓（不能崩 ✗）"""
    p = tmp_path / "scales.json"
    p.write_text("{ not json", encoding="utf-8")
    assert scale_load(p, "x") is None
    scale_save(p, "x", 1.1)                       # 坏了也要能写回来 ✓
    assert scale_load(p, "x") == 1.1


@pytest.mark.parametrize("v", [0.85, 1.0, 1.16, 1.45])
def test_scale_values_are_preserved(tmp_path, v):
    p = tmp_path / "scales.json"
    scale_save(p, "k", v)
    assert scale_load(p, "k") == v


# ---------------------------------------------------------------- 2K / 4K ✓

def test_ladder_covers_2k_and_4k():
    """用户 2026-10-22 11:5x："**2k 和 4k 也能够识别嘛**" ✓

    1080p 学出来的模板：2K ≈ **1.33 倍** ✓、4K ≈ **2.0 倍** ✓ —— 阶梯里都得有 ✓。
    """
    assert any(1.25 <= s <= 1.40 for s in SCALE_LADDER), "2K 那一档缺了 ✗"
    assert any(1.9 <= s <= 2.1 for s in SCALE_LADDER), "4K 那一档缺了 ✗"
    assert min(SCALE_LADDER) <= 0.55 and max(SCALE_LADDER) >= 2.0


def test_reference_resolution_is_stored(tmp_path):
    """模板库记住"**学它的时候画面多大**" ✓ —— 换分辨率时先按它猜 scale ✓"""
    bank = GlyphBank(tmp_path, name="r")
    img = np.zeros((600, 800), np.uint8)
    img[10:20, 10:30] = 255
    bank.learn(img, [("词", 0.9, (10, 10, 30, 20))])
    bank.set_ref(800, 600)                   # **画面**尺寸由调用方给 ✓（不是裁片 ✗）
    assert bank.ref == [800, 600]
    again = GlyphBank(tmp_path, name="r")
    assert again.ref == [800, 600]           # 存盘后读回来 ✓
    assert "词" in again.tpl


def test_guess_from_resolution_is_tried_first(tmp_path):
    """``glyph_find``：**先按分辨率猜**那档 ✓（已知尺度 > 猜的 > 阶梯 ✓）"""
    from autobot.client import BotClient

    class _Bank:
        ref = [1920, 1080]
        tpl = {"环绕（50km）": None}

        def __init__(self):
            self.seen = []

        def find_scaled(self, img, wanted=None, *, region=None, scales=None,
                        threshold=None):
            self.seen.append(list(scales or []))
            return {}, None

    class _Bot:
        def __init__(self, root):
            self.profile_dir = root
            self.said: list[str] = []
            self._glyphs = _Bank()
            self.client = type("C", (), {"size": (3840, 2160)})()

        @property
        def glyphs(self):
            return self._glyphs

        def say(self, m=""):
            self.said.append(str(m))

        _glyph_profile = BotClient._glyph_profile

    bot = _Bot(tmp_path)
    BotClient.glyph_find(bot, object(), ["环绕（50km）"], region=None)
    first = bot.glyphs.seen[0]
    assert first[0] == 2.0, first            # 2160/1080 = 2.0 ✓ 4K 直接猜中 ✓
    # 第一轮只试**预期 ±25%** 的档位 ✓（离预期太远的另算 ✓ 防假命中 ✗）
    assert all(abs(s / 2.0 - 1.0) <= 0.25 for s in first), first
    # 第一轮全空 -> 第二轮才试那些远离预期的档位（含 1.0 ✓）✓
    assert bot.glyphs.seen[1:] and 1.0 in bot.glyphs.seen[1], bot.glyphs.seen


# ---------------------------------------------------------------- ref 必须是**画面**尺寸 ✓

def test_set_ref_records_the_screen_size(tmp_path):
    """``set_ref`` 记的是**画面尺寸** ✓（不是"喂进来的那张裁片"✗）

    2026-10-22 12:5x 踩过 ✗：ref 变成 152×198（菜单裁片 ✓）-> 猜出来 ×5.2 ✗ 离谱 ✓。
    """
    bank = GlyphBank(tmp_path, name="r")
    bank.set_ref(1920, 1032)
    assert bank.ref == [1920, 1032]
    assert bank.ref_v == 2
    again = GlyphBank(tmp_path, name="r")
    assert again.ref == [1920, 1032]
    assert again.ref_v == 2


def test_old_bank_without_ref_version_is_reset(tmp_path):
    """老库（ref 是裁片尺寸、没有 ref_v ✓）-> 按**当前画面**重设 ✓"""
    import json

    from autobot.client import BotClient

    root = tmp_path / "glyphs"
    bank_dir = root / "default"
    bank_dir.mkdir(parents=True)
    (bank_dir / "index.json").write_text(
        json.dumps({"words": {}, "ref": [152, 198]}), encoding="utf-8")

    class _Bot:
        _glyphs = None
        profile_dir = tmp_path
        client = type("C", (), {"size": (1920, 1032)})()

    b = _Bot()
    bank = BotClient.glyphs.fget(b)
    assert bank.ref == [1920, 1032], bank.ref
    assert bank.ref_v == 2


# ---------------------------------------------------------------- HUD 文字要**像一句状态** ✓

class _HudBot:
    """够 `hud_state_fast` 用 ✓（glyph 命中由剧本给 ✓）"""

    def __init__(self, hits):
        self._hits = hits
        self.settings = type("S", (), {"环绕中区域": (0, 0, 20, 20)})()

    def _region(self, name, default):
        return (0, 0, 20, 20)

    def grab(self):
        return np.zeros((20, 20, 3), np.uint8)

    def glyph_find(self, img, wanted=None, *, region=None, scales=None):
        return self._hits


def test_hud_fast_rejects_a_stray_single_character():
    """只拼出 `'m'` = 不可信 ✓ -> ``None`` ✓（用户 2026-10-22 12:4x："一直在重复环绕" ✗）

    老逻辑把这个 `'m'` 当成"没在环绕" ✗ -> `keep_orbiting` 每 3 秒补一发环绕 ✗。
    """
    from autobot.client import BotClient

    assert BotClient.hud_state_fast(_HudBot({"m": [(0, 0, 10, 10)]})) is None


def test_hud_fast_accepts_a_real_state_phrase():
    """真的是状态字 -> 照旧返回 ✓（「环绕中」✓）"""
    from autobot.client import BotClient

    assert BotClient.hud_state_fast(
        _HudBot({"环绕中": [(0, 0, 10, 10)]})) == "环绕中"
