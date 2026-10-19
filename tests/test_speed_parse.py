"""HUD 速度解析回归（2026-10-20 实测拆块 ✓）。

真实 OCR 输出（速度区 930,970-1000,1000）::

    '201'  [32,21,59,35]     <- 数字块
    '1m/s' [51,20,87,36]     <- 单位块（多了一个 1 ✗）

拼字符串会得到 "2011m/s" ✗ -> 之前速度读成 2011 ✗✗
"""

from autobot.client import parse_speed_items


def _item(t, x1, y1, x2, y2):
    return (t, 0.9, (x1, y1, x2, y2))


def test_split_201_ms():
    items = [_item("201", 32, 21, 59, 35), _item("1m/s", 51, 20, 87, 36)]
    assert parse_speed_items(items) == (201.0, "m/s")


def test_split_224_with_space():
    items = [_item("224", 20, 20, 48, 34), _item("m/s", 52, 20, 80, 34)]
    assert parse_speed_items(items) == (224.0, "m/s")


def test_single_block():
    assert parse_speed_items([_item("0.0m/s", 20, 16, 44, 30)]) == (0.0, "m/s")


def test_au_speed():
    assert parse_speed_items([_item("1.81AU/s", 10, 10, 90, 30)]) == (1.81, "au/s")


def test_split_au_speed():
    items = [_item("2.3", 20, 10, 50, 26), _item("AU/s", 54, 10, 96, 26)]
    assert parse_speed_items(items) == (2.3, "au/s")


def test_garbage():
    assert parse_speed_items([]) == (None, "")
    assert parse_speed_items([_item("+", 80, 2, 92, 12)]) == (None, "")
