"""无人机攻击状态判读（2026-10-19 真打窗文回归 ✓）。

实测无人机窗原文：

* 「挂舱中的无人机（10）太空中的无人机（0/4）没有物品」
* 「…太空中的无人机（2/4）★金星（2)加达里海军金星*>空闲 加达里海军金星*>空闲」

`空闲` 出现 = 至少一架没在打 ✗ -> 补锁 + 派机 ✓
"""

from autobot.client import _drone_attacking


def test_in_bay_is_not_attacking():
    assert not _drone_attacking(0, "太空中的无人机（0/4）没有物品", 0.0, 0.004)


def test_idle_text_means_not_attacking():
    text = ("挂舱中的无人机（10）太空中的无人机（2/4）"
            "★金星（2)加达里海军金星*>空闲加达里海军金星*>空闲")
    assert not _drone_attacking(2, text, 0.0, 0.004)


def test_attacking_text():
    text = ("太空中的无人机（2/4）★金星（2)加达里海军金星*>攻击"
            "加达里海军金星*>攻击")
    assert _drone_attacking(2, text, 0.0, 0.004)


def test_fighting_text_from_real_log():
    """实测窗文（2026-10-20 00:14）：加达里海军金星*战斗中 ✓"""
    text = ("太空中的无人机（2/4）★金星（2)加达里海军金星*战斗中"
            "加达里海军金星*战斗中")
    assert _drone_attacking(2, text, 0.0, 0.004)


def test_red_fallback_without_text():
    assert _drone_attacking(2, "太空中的无人机（2/4）金星 金星", 0.01, 0.004)
    assert not _drone_attacking(2, "太空中的无人机（2/4）金星 金星", 0.0, 0.004)
