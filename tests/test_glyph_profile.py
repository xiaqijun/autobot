"""glyph 模板库**跟分辨率绑不绑** ✓ —— 用户 2026-10-22 11:2x："glyph 能自适应各种分辨率嘛"

结论（修之前 ✗）：

* 档案名本来想按**客户区分辨率**分 ✓，但代码调的是 `self.client.get_geometry()` ✗ ——
  `EveClient` 没这个方法 ✓ -> 永远抛异常 -> **永远叫 `default`** ✗ ->
  换到别的分辨率**还是同一份库** ✗（旧尺寸的模板一直堆着 ✗ 越找越慢 ✓）
* 现在按**实际画面尺寸**（`client.size` / 抓到的帧 ✓）分档案 ✓
* 老库 `default/` 在第一次用新档案时会**拷过去** ✓（学过的词不白丢 ✓）

**它不是"缩放自适应"** ✗ —— 模板是**像素级 1:1** ✓：
分辨率/UI 缩放一变，就对不上 ✓ -> 退回 OCR ✓ 顺手把新尺寸的词学进新档案 ✓
（第一次慢 ✓ 之后快 ✓）。这条是**有意的**：宁可重学一次，也不要缩放匹配去猜（猜错就点错 ✗）。
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from autobot.client import BotClient, migrate_glyph_bank


class _Client:
    def __init__(self, size=None, boom=False):
        if not boom:
            self.size = size

    @property
    def size(self):
        if not hasattr(self, "_size"):
            raise AttributeError("没有 size")
        return self._size

    @size.setter
    def size(self, v):
        self._size = v


class _Bot:
    def __init__(self, client, frame=None):
        self.client = client
        self._frame = frame

    def grab(self):
        if self._frame is None:
            raise RuntimeError("抓不到帧")
        return self._frame


def _profile(bot) -> str:
    return BotClient._glyph_profile(bot)


# ---------------------------------------------------------------- 档案名 ✓

def test_profile_uses_the_real_frame_size():
    """按**画面尺寸**分档案 ✓（1920x1032 ✓）—— 不再永远叫 default ✗"""
    assert _profile(_Bot(_Client((1920, 1032)))) == "1920x1032"
    assert _profile(_Bot(_Client((2560, 1440)))) == "2560x1440"


def test_profile_falls_back_to_the_grabbed_frame():
    """没有 size（或读不出来）-> 用抓到的帧尺寸 ✓"""
    frame = np.zeros((1080, 1920, 3), np.uint8)
    assert _profile(_Bot(_Client(boom=True), frame)) == "1920x1080"


def test_profile_last_resort_is_default():
    """两条路都不行 -> default ✓（不能崩 ✗）"""
    assert _profile(_Bot(_Client(boom=True), None)) == "default"


def test_zero_size_is_ignored():
    """最小化那一瞬间 size 可能是 0 ✓ -> 换下一条路 ✓（别拿 0x0 当档案名 ✗）"""
    frame = np.zeros((900, 1600, 3), np.uint8)
    assert _profile(_Bot(_Client((0, 0)), frame)) == "1600x900"


# ---------------------------------------------------------------- 老库迁移 ✓

def test_migrates_the_old_default_bank(tmp_path):
    """老的 default/ -> **拷**成 1920x1032/ ✓（学过的词照用 ✓）"""
    root = tmp_path / "glyphs"
    (root / "default").mkdir(parents=True)
    (root / "default" / "index.json").write_text(
        json.dumps({"words": {"环绕（50km）": {"file": "a.png", "score": 0.9}}}),
        encoding="utf-8")
    assert migrate_glyph_bank(root, "1920x1032") is True
    assert (root / "1920x1032" / "index.json").exists()
    assert (root / "default" / "index.json").exists()      # 老的不删 ✓


def test_migration_does_not_overwrite_an_existing_bank(tmp_path):
    """新档案已经有了 -> **不动** ✗（别拿老的盖掉新学的 ✗）"""
    root = tmp_path / "glyphs"
    (root / "default").mkdir(parents=True)
    (root / "default" / "index.json").write_text("{}", encoding="utf-8")
    (root / "1920x1032").mkdir(parents=True)
    (root / "1920x1032" / "index.json").write_text('{"new":1}', encoding="utf-8")
    assert migrate_glyph_bank(root, "1920x1032") is False
    assert "new" in (root / "1920x1032" / "index.json").read_text(encoding="utf-8")


def test_migration_noop_without_a_default_bank(tmp_path):
    """没有 default/ -> 什么也不做 ✓（返回 False ✓ 不抛异常 ✓）"""
    root = tmp_path / "glyphs"
    root.mkdir()
    assert migrate_glyph_bank(root, "1920x1032") is False


@pytest.mark.parametrize("name", ["", "default", "  "])
def test_migration_skips_the_default_name(tmp_path, name):
    """档案名就是 default（或空）-> 不拷 ✓（自己拷自己没有意义 ✗）"""
    root = tmp_path / "glyphs"
    (root / "default").mkdir(parents=True)
    assert migrate_glyph_bank(root, name) is False
