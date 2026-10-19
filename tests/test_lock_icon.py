"""锁定成功检测：右上角锁定图标文字 vs 总览目标名（2026-10-20 实测回归）。

实测右上角图标文字：`5-O8B1- / Glory Navy We / 0 m`
总览行文字示例：`AAAA 皮特消灭者* 皮特消灭者*`
"""

from autobot.client import name_keys


def test_keys_from_rat_row():
    keys = name_keys("AAAA 皮特消灭者* 皮特消灭者*")
    assert "皮特消" in keys
    assert "aaaa" in keys


def test_keys_match_truncated_icon_text():
    # 图标名字会被换行/截断 —— 取前 3 字正好能对上 ✓
    icon = "aaaa皮特消灭者27km"  # 去掉空格/小写后的样子
    keys = name_keys("AAAA 皮特消灭者*")
    assert any(k in icon for k in keys)


def test_keys_site_name_not_confused():
    keys = name_keys("AAAA 皮特消灭者*")
    icon = "5-o8b1-glorynavywe0m"
    assert not any(k in icon for k in keys)


def test_empty_text():
    assert name_keys("") == []
