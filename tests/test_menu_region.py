"""菜单 OCR 读哪块 ✓ —— 从"猜边"到"预测 + 贴着父项读子菜单 + 宽区域兜底" ✓

历史（都留了痕 ✓）：

* 2026-10-20 21:22 **猜错边** ✗：右键 (1660,567)，菜单往右下开 ✓，
  老代码判"x 靠右 -> 往左读" ✗ -> 读到背后「跃迁」窗的字 ✗ -> 整轮 24 秒白等 ✗
* 2026-10-21 00:08 **纵向门槛太高** ✗（`h-440`）：右键 y≈606 ✓，
  菜单明明**往下**开 ✓ 却被当成"要往上翻" ✗ -> 「环绕」被切掉 ✗
* 2026-10-21 00:27 **子菜单在左边** ✗：菜单贴右边缘 ✓ -> 子菜单往左开 ✓
  （用户："贴近屏幕右边距离不够所以往左边显示" ✓）
* 2026-10-21 00:5x **太慢** ✗：区域 760×390 ✓ 里大半是背后的总览窗（86 个文字块 ✗，
  5.6~8.4 秒 ✗）。现在：第一层**预测菜单面板**（~380 宽 ✓ 2.5~2.9 秒 ✓）、
  子菜单**只读父项旁边那 260px 窄带** ✓、预测失手才退 ``wide=True`` 兜底 ✓。
"""

from __future__ import annotations

from autobot.client import menu_read_region, menu_rect, menu_sub_region

W, H = 1920, 1032


# ---------------------------------------------------------------- 第一层

def test_menu_rect_sticks_to_the_cursor_when_there_is_room():
    """左边放得下 -> 菜单从光标往右长 ✓（实测 刷怪 x≈467 -> 菜单 470~600 ✓）"""
    left, _top, right, _bottom = menu_rect(467, 190, W, H)
    assert left <= 470 and right >= 600


def test_menu_rect_clamps_to_right_edge():
    """贴右边缘 -> **右边缘对齐屏幕** ✓（实测 跃迁 x≈1660 -> 菜单 1640~1920 ✓）"""
    left, _top, right, _bottom = menu_rect(1660, 370, W, H)
    assert right == W
    assert left <= 1640 + 20


def test_first_level_region_is_tight_but_covers_the_menu():
    """第一层：要紧 ✓（快 ✓）但必须把菜单包进去 ✓"""
    x, y = 467, 190
    x0, y0, x1, y1 = menu_read_region(x, y, W, H)
    assert x0 <= 470, f"左边界要包住菜单 470（实际 {x0}）✗"
    assert x1 >= 600, f"右边界要包住菜单 600（实际 {x1}）✗"
    assert y0 <= 210 and y1 >= 340, "菜单纵向量到的 210~340 要包住 ✓"
    assert (x1 - x0) * (y1 - y0) < 400 * 400, "区域得比老版 760×390 小 ✓"


def test_first_level_near_right_edge_covers_menu():
    """贴右边缘（跑路那次 1640~1920 ✓）也要包住 ✓"""
    x0, _y0, x1, _y1 = menu_read_region(1660, 370, W, H)
    assert x1 == W
    assert x0 <= 1640, f"菜单左边缘 1640 要包住（实际 {x0}）✗"


# ---------------------------------------------------------------- 子菜单

RAT_PARENT = (504, 216, 594, 230)
"""刷怪那次「跃迁至」那块（画面坐标 ✓）—— 子菜单实测在右边 601~720 ✓"""

ESC_PARENT = (1702, 378, 1780, 394)
"""跑路那次「跃迁至（0 m）」那块 ✓ —— 菜单贴右边缘，子菜单实测在左边 1560~1660 ✓"""


def test_submenu_reads_the_strip_right_of_parent():
    """父项右边放得下 -> 只读**右边那 260px** ✓（实测子菜单 601~720 ✓）"""
    x0, _y0, x1, _y1 = menu_sub_region(RAT_PARENT, W, H)
    assert x0 <= 601 and x1 >= 720, f"没包住子菜单：{x0}~{x1}"
    assert x1 - x0 <= 280, f"读太宽了（{x1 - x0}）✗ —— 就是它让 OCR 变慢的 ✗"


def test_submenu_reads_the_strip_left_of_parent_near_right_edge():
    """**00:27 血案** ✓：父项贴右边缘 -> 子菜单往**左**开 -> 只读左边那条 ✓"""
    x0, _y0, x1, _y1 = menu_sub_region(ESC_PARENT, W, H)
    assert x0 <= 1560 and x1 >= 1660, f"没包住子菜单：{x0}~{x1}"
    assert x0 > 1380, f"往左读太远了（{x0}）✗"


def test_submenu_wide_fallback_covers_both_sides():
    """``wide=True``：两边都读 ✓（预测失手时用 ✓）"""
    x0, _y0, x1, _y1 = menu_sub_region(ESC_PARENT, W, H, wide=True)
    assert x0 <= ESC_PARENT[0] - 400, f"左边没兜住（{x0}）✗"
    assert x1 >= ESC_PARENT[2], f"右边没兜住（{x1}）✗"   # 贴屏幕边就到底 ✓
    assert x1 <= W


# ---------------------------------------------------------------- 兜底

def test_wide_fallback_still_covers_both_sides():
    """``wide=True`` 是**兜底** ✓ —— 老的大区域还在 ✓"""
    x0, y0, x1, y1 = menu_read_region(1660, 567, W, H, wide=True)
    assert x0 <= 1660 - 300 and x1 == W
    assert y0 <= 585 and y1 >= 795


def test_wide_fallback_flips_up_near_bottom():
    """贴底右键 -> 兜底区域往上读 ✓"""
    _x0, y0, _x1, y1 = menu_read_region(900, H - 20, W, H, wide=True)
    assert y1 <= H and y0 < H - 300
