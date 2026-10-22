"""模板字形库 ✓ —— 目标：**毫秒级**认出菜单/HUD 里那些固定词 ✓

思路（详见 :mod:`autobot.glyphs`）：
    第一次用 OCR 认出来 -> 把那块小图**存成模板** -> 以后用 matchTemplate 找（1~3 ms ✓）

这里验三件事：
  1. 学进去 -> 找得出来（同图 ✓ 而且坐标对得上 ✓）
  2. 换了内容 -> 匹配不上（宁可找不到 ✓ 也不能认错 ✗）
  3. 存盘/重载 -> 还找得出来 ✓（面板重启后不用重新学 ✓）
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from autobot.glyphs import GlyphBank, safe_name


def _canvas(texts, *, size=(360, 120), font_scale=0.55, seed=0):
    """画一张"假菜单"：白字黑底 ✓（和 EVE 菜单一个观感 ✓）

    :return: ``(img, items)`` —— items 就是 OCR 的格式 ``[(文字, 分, 框)]`` ✓
    """
    img = np.full((size[1], size[0], 3), 12, np.uint8)
    rng = np.random.default_rng(seed)
    items = []
    y = 18
    for t in texts:
        (tw, th), base = cv2.getTextSize(t, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
        x = 10 + int(rng.integers(0, 3))
        cv2.putText(img, t, (x, y + th), cv2.FONT_HERSHEY_SIMPLEX, font_scale,
                    (235, 235, 235), 1, cv2.LINE_AA)
        items.append((t, 0.98, (x, y, x + tw, y + th + base // 2)))
        y += th + 26
    return img, items


@pytest.fixture()
def bank(tmp_path):
    return GlyphBank(tmp_path / "glyphs", name="测试机")


def test_safe_name_strips_path_chars():
    assert safe_name("a/b\\c:d") == "a_b_c_d"
    assert safe_name("跃迁至 0 m 内") == "跃迁至 0 m 内"
    assert safe_name("   ") == "_"


def test_learn_then_find_same_frame(bank):
    img, items = _canvas(["跃迁至", "环绕", "锁定目标"])
    assert bank.learn(img, items) == 3
    hits = bank.find(img, ["跃迁至", "环绕"])
    assert set(hits) == {"跃迁至", "环绕"}
    # 坐标要和画上去的位置对得上（±3px ✓ 抗锯齿边界）
    (x1, y1, x2, y2), = hits["跃迁至"]
    _tx, _ty, (ex1, ey1, ex2, ey2) = next(i for i in items if i[0] == "跃迁至")
    assert abs(x1 - ex1) <= 3 and abs(y1 - ey1) <= 3
    assert abs(x2 - ex2) <= 3 and abs(y2 - ey2) <= 3


def test_find_misses_when_text_changed(bank):
    img, items = _canvas(["跃迁至", "环绕"])
    bank.learn(img, items)
    other, _ = _canvas(["停靠", "观察"], seed=7)
    assert bank.find(other, ["跃迁至", "环绕"]) == {}      # 认不到 = 空 ✓ 不许瞎认 ✗


def test_find_returns_all_hits_sorted(bank):
    img, items = _canvas(["50 km 内"])
    bank.learn(img, items)
    # 同一词贴两份（模拟子菜单里重复出现的场景 ✓）
    twice = np.vstack([img, img])
    bank.learn(img, items)
    hits = bank.find(twice, ["50 km 内"])
    assert len(hits["50 km 内"]) == 2
    ys = [b[1] for b in hits["50 km 内"]]
    assert ys == sorted(ys)                                # 从上到下 ✓


def test_region_offsets_are_absolute(bank):
    """给 region 时返回的框必须是**画面坐标** ✓（调用方直接拿去点 ✓）"""
    img, items = _canvas(["跃迁至"])
    bank.learn(img, items)
    hits = bank.find(img, ["跃迁至"], region=(0, 0, 200, 120))
    (x1, _y1, _x2, _y2), = hits["跃迁至"]
    assert x1 >= 0
    # 往右挪 5px 再找（字还完整在里面 ✓）-> **返回的仍是画面坐标** ✓（不是区域内的相对坐标 ✗）
    hits2 = bank.find(img, ["跃迁至"], region=(5, 0, 200, 120))
    (x1b, _y1b, _x2b, _y2b), = hits2["跃迁至"]
    assert abs(x1b - x1) <= 1


def test_persist_and_reload(tmp_path):
    img, items = _canvas(["跃迁引擎启动", "正在建立跃迁航向"])
    b1 = GlyphBank(tmp_path / "glyphs", name="x")
    b1.learn(img, items)
    assert (tmp_path / "glyphs" / "x" / "index.json").exists()
    b2 = GlyphBank(tmp_path / "glyphs", name="x")
    assert len(b2) == 2
    assert b2.find(img, ["跃迁引擎启动"])


def test_refuses_to_learn_low_confidence(bank):
    img, items = _canvas(["噪声"])
    low = [(t, 0.2, b) for t, _s, b in items]
    assert bank.learn(img, low) == 0                       # 学错了会一直错 ✗
    assert len(bank) == 0


def test_refuses_tiny_and_out_of_bounds(bank):
    img = np.zeros((40, 40, 3), np.uint8)
    items = [("tiny", 0.99, (0, 0, 3, 3)),                 # 太小 ✗
             ("outside", 0.99, (30, 30, 200, 200))]        # 越界 -> 裁剪后仍可学 ✓
    bank.learn(img, items)
    assert not bank.has("tiny")
    assert bank.has("outside")                             # 裁到边界内就能学 ✓


def test_template_larger_than_frame_is_skipped(bank, monkeypatch):
    img, items = _canvas(["大块头"])
    bank.learn(img, items)
    small = img[:10, :10]
    assert bank.find(small, ["大块头"]) == {}              # 不炸 ✓ 只是找不到 ✓


def test_bench_is_fast(bank):
    """毫秒级 ✓ —— 一帧 360×120 找 4 个词，30 轮平均 < 60 ms ✓（空闲时 1~3 ms ✓）

    阈值别卡太死 ✗：2026-10-22 13:2x 实测在**游戏 + 面板 + 测试一起跑**时，
    这台机抖到过 **33 ms** ✓（同一份代码空闲时 ~2 ms ✓）。
    这个用例要防的是"退化成 100+ ms（OCR 那个量级）" ✗，不是测绝对性能 ✓，
    所以留足余量 ✓。
    """
    img, items = _canvas(["跃迁至", "环绕", "锁定目标", "50 km 内"])
    bank.learn(img, items)
    ms = bank.bench(img, ["跃迁至", "环绕", "锁定目标", "50 km 内"], rounds=30)
    assert ms < 60.0, f"太慢了：{ms:.1f} ms"
