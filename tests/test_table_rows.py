"""总览表格读数 ✓ —— 2026-10-20 22:48 实弹（"刷怪窗有怪没有识别出来" ✗）

现场：刷怪窗里明明有 7 只怪（45~50 km ✓），机器人读到 **0 行** ✗。
OCR 原文（22:47 诊断，`tmp_diag_spawn.py`）::

    ① 整窗 OCR：6 块
       '刷怪'                          (1594, 548, 1626, 565)
       '距离'                          (1621, 579, 1651, 595)
       '29km皮特篡夺者*'                 (1596, 596, 1777, 617)     <- **距离+名字并一块** ✗
       '皮特篡夺者'                      (1795, 599, 1876, 615)

老代码要求一整块**正好**是 ``距离`` ✗ -> ``"29km皮特篡夺者*"`` 不算 ✓ ->
那一行「没有距离」-> 被当成表头 / 空窗提示 -> **整行丢掉** ✗✗。

OCR 什么时候把两列并一块是**随机**的（同帧放大 1.5 倍又拆成 ``'29km'`` +
``'皮特篡夺者*'`` ✓）—— 所以不能赌切分 ✓，改成"**块以距离开头**就认" ✓。
"""

from __future__ import annotations

import pytest

from autobot.anomalies import group_rows, split_distance


@pytest.mark.parametrize("text,want", [
    # ---- 并成一块（血案本体 ✓）
    ("29km皮特篡夺者*", ("29km", "皮特篡夺者*")),
    ("45km皮塔提斯 叛", ("45km", "皮塔提斯 叛")),
    ("50 km皮特 消灭者*", ("50 km", "皮特 消灭者*")),
    ("55km加达里海军金星", ("55km", "加达里海军金星")),
    # ---- 老格式：整块就是距离 ✓
    ("55 km", ("55 km", "")),
    ("29km", ("29km", "")),
    ("4.95AU", ("4.95AU", "")),
    ("1,000km", ("1,000km", "")),
    # ---- 不是距离块 ✗
    ("距离", None),
    ("名字", None),
    ("类型", None),
    ("没有发现任何东西", None),
    ("", None),
    ("   ", None),
    ("皮特 篡夺者*", None),
])
def test_split_distance(text, want):
    assert split_distance(text) == want


def test_merged_distance_row_is_not_dropped():
    """整行只有两块（距离+名字粘一块 ✓）也必须算一行 ✓ —— 就是被丢掉的那一行 ✓"""
    items = [
        ("距离", 0.9, (34, 42, 64, 58)),
        ("·名字", 0.9, (84, 42, 136, 58)),
        ("29km皮特篡夺者*", 0.9, (8, 58, 190, 80)),
        ("皮特篡夺者", 0.9, (208, 62, 288, 78)),
    ]
    rows = group_rows(items)
    assert len(rows) == 2                        # 表头 + 那一行怪 ✓
    data_row = rows[1]
    dist, rest = "", []
    for text, _s, _b in data_row:
        if not dist:
            got = split_distance(text)
            if got is not None:
                dist, tail = got
                if tail:
                    rest.append(tail)
                continue
        rest.append(text)
    assert dist == "29km"                        # **认出来了** ✓（老代码这里是 "" ✗）
    assert "皮特篡夺者" in "".join(rest)


def test_au_distance_is_not_a_table_row_distance():
    """扫描器那种 ``5.0 AU`` 也照切 ✓ —— 调用方（``_table_rows``）自己决定要不要 ✓"""
    assert split_distance("5.0 AU") == ("5.0 AU", "")
