"""菜单项「是不是**子菜单父项**」✓ —— 2026-10-21 00:27 跑路实弹 ✗

现场（`menu_shot_20261021_002744_1.png` ✓，右键「跃迁」窗里的阿塔诺那一行）::

    »  跃迁至（0 m）   ▶          <- **父项**：点它只弹子菜单，船不动 ✗
    ☞  朝向该处
    -  停靠
       观察
       重置视角
       ⓘ 显示信息

老代码把 `跃迁至（0 m）` 当成"跃迁至 0 m 内"**直接项** ✓ -> 点下去 ✗ ->
日志"点完了但没看到跃迁迹象 —— 当没跳成" ✗ -> 跑路失败 ✗。

而刷怪那边的直接项写的是 `跃迁至 0 m 内`（**没有括号** ✓）—— 两者必须分开认 ✓。
"""

from __future__ import annotations

import pytest

from autobot.client import warp_item_matches


def _is_parent(flat: str) -> bool:
    """和 ``click_menu_text`` 里的判据一致 ✓（▶ / 括号紧跟在「跃迁至」后面 ✓）"""
    import re

    return "▶" in flat or re.search(r"跃迁至\s*[（(]", flat) is not None


@pytest.mark.parametrize("flat", [
    "跃迁至（0m）",          # 血案本体 ✓
    "跃迁至(0m)",           # 半角括号 ✓（OCR 会换）
    "跃迁至（50km）",
    "跃迁至▶0m内",          # 带箭头的父项 ✓
    "22.7AU5-O8B跃迁至（0m）",   # 和背景窗并成一行 ✓
])
def test_parent_items_are_recognized(flat):
    assert _is_parent(flat), "这是父项，不能直接点 ✗"


@pytest.mark.parametrize("flat", [
    "跃迁至0m内",           # 直接项 ✓（刷怪那边就是这个 ✓）
    "跃迁至0m",
    "跃迁至50km内",
    "朝向该处",
    "停靠",
])
def test_direct_items_are_not_parents(flat):
    assert not _is_parent(flat)


def test_parent_still_matches_distance_but_wont_be_clicked():
    """父项**能**匹配上距离 ✓（所以要另加"父项"这一道闸 ✓），但不该点 ✓"""
    flat = "跃迁至（0m）"
    assert warp_item_matches(flat, "warp_0m", 0.0) is True   # 距离确实对 ✓
    assert _is_parent(flat) is True                          # 但是父项 ✗ -> 只悬停 ✓
