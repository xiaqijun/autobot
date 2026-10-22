"""标题条**指纹**：没变就别重 OCR ✓（2026-10-20 提速 ✓）

冷启动第一次 `name_boxes` 要 2.3 秒 ✗（onnxruntime 首次推理 ✓），
比一次预检本身都久 ✗。上一轮把每扇窗标题行的**缩略图**存下来 ✓：
一模一样 -> 名字一定一样 ✓ 直接复用 ✓（~10ms ✓）；
挪窗 / 开关窗 / 换了总览那一页 -> 缩略图变 ✗ -> 老实 OCR ✓。

指标是**"变了多少像素"**（``|差| > 30 的占比``）✓ —— 真机实测：
同一批窗 0.00% ✓，抹掉一扇窗的标题 4.0% ✗（见 ``winfind.fingerprint_matches`` ✓）。
"""

from __future__ import annotations

import numpy as np

from autobot.winfind import fingerprint, fingerprint_matches

BOX = (100, 100, 400, 400)


def _screen(*, mark_x: int = 110, value: int = 230) -> np.ndarray:
    """造一张"窗口标题条"：深底 + 一块亮字 ✓（``mark_x`` 挪一下就变成"另一扇窗"✓）"""
    img = np.zeros((500, 500, 3), np.uint8)
    img[100:142, 100:400] = 12
    img[112:130, mark_x:mark_x + 120] = value
    return img


def test_same_titles_match():
    a = fingerprint(_screen(), [BOX])
    b = fingerprint(_screen(), [BOX])
    assert fingerprint_matches(a, b)


def test_small_noise_still_matches():
    """帧间噪声（±2 灰度级 ✓）不算"变了" ✓"""
    a = fingerprint(_screen(), [BOX])
    b = fingerprint(_screen() + 2, [BOX])
    assert fingerprint_matches(a, b)


def test_moved_text_does_not_match():
    """标题字换位置（= 换了扇窗 ✓）-> 不许复用旧名字 ✗"""
    a = fingerprint(_screen(mark_x=110), [BOX])
    b = fingerprint(_screen(mark_x=200), [BOX])
    assert not fingerprint_matches(a, b)


def test_erased_title_does_not_match():
    a = fingerprint(_screen(), [BOX])
    b = fingerprint(_screen(value=12), [BOX])       # 标题被抹掉 ✓
    assert not fingerprint_matches(a, b)


def test_box_count_mismatch():
    a = fingerprint(_screen(), [BOX])
    b = fingerprint(_screen(), [BOX, (500, 500, 700, 700)])
    assert not fingerprint_matches(a, b)
    assert not fingerprint_matches([], b)
    assert not fingerprint_matches(a, [])


def test_blank_strip_is_not_a_match():
    """框落在画面外 -> 空指纹 ✓ —— 空指纹永远不算"一样" ✗"""
    img = np.zeros((500, 500, 3), np.uint8)
    a = fingerprint(img, [(600, 600, 700, 700)])
    assert a == [b""]
    assert not fingerprint_matches(a, a)
