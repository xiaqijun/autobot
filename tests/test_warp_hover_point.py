"""菜单悬停点 / 距离提取 ✓ —— 2026-10-20 二次血案（子菜单永远不开）✗

日志原文（21:43，刷怪选点 -> 跃迁）::

    单击目标那一行（选中 ✓）…
    右键 -> 找「跃迁至…」（默认距离 ✓）…
    直项里没有 —— **悬停**带 ▶ 的那一项，等子菜单 ✓
    ⚠️ 菜单里没有和「默认跃迁距离」一致的距离项 ✗
    这一轮结果：skipped

现场截图 ``menu_shot_20261020_214353_3.png``（右键点 467,190 ✓）里，
OCR 把**背景扫描器行**和**菜单项**并成了同一行 ✗::

    对势力盘踞的地52.73AUUQG-880废弃的古跃迁至0m内     <- 菜单①「跃迁至 0 m 内」
    51.46AUCGF-050废弃的古跃迁至                      <- 菜单②「跃迁至 ▶」

两个坑：
* 老代码取**整行第一个**"数+单位" = ``52.73AU`` ✗ -> 整行当"父项"跳过 ✗；
* 老代码拿**整行中点**(x≈340) 悬停 ✗ -> 鼠标在扫描器列表里 ✗ -> 子菜单不开 ✗。
"""

from __future__ import annotations

import pytest

from autobot.client import warp_km_in_line, warp_parent_hover_point

# 截图里那两行（block = (y1, 文字, (x1, y1, x2, y2))，坐标都是**区域内**的 ✓
# 区域偏移 = (87, 146) ✓ —— 所以画面 x = 区域 x + 87 ✓
ROW_DIRECT = [                       # ① 「跃迁至 0 m 内」（整行横跨画面 x 87~594 ✗）
    (70, "对势力盘踞的地", (0, 70, 130, 84)),
    (70, "52.73AU", (134, 70, 196, 84)),
    (70, "UQG-880", (200, 70, 274, 84)),
    (70, "废弃的古", (278, 70, 342, 84)),
    (70, "跃迁至0m内", (417, 70, 507, 84)),      # 画面 x 549 ✓ 在菜单上 ✓
]
ROW_PARENT = [                       # ② 「跃迁至 ▶」（= 真正悬停的目标 ✓）
    (93, "51.46AU", (0, 93, 46, 107)),
    (93, "CGF-050", (50, 93, 124, 107)),
    (93, "废弃的古", (128, 93, 192, 107)),
    (93, "跃迁至", (427, 93, 459, 107)),         # 画面 x 530 ✓ 在菜单上 ✓
    (93, "▶", (560, 93, 604, 107)),              # 菜单右边那个箭头 ✓
]

MENU_X = (470, 600)                  # 菜单实际位置 ✓（截图上量的 ✓）
RX0, RY0 = 87, 146                   # menu_read_region 给的偏移 ✓


@pytest.mark.parametrize("flat,want", [
    # **血案本体** ✓：整行第一个数是背景的 52.73 AU ✗ -> 必须认成 0 ✓
    ("对势力盘踞的地52.73AUUQG-880废弃的古跃迁至0m内", 0.0),
    ("跃迁至0m内", 0.0),
    ("跃迁至50km内", 50.0),
    ("跃迁至▶50km内", 50.0),
    ("跃迁至  10 km 内", 10.0),          # OCR 塞空格 ✓
])
def test_attached_distance(flat, want):
    assert warp_km_in_line(flat) == pytest.approx(want)


@pytest.mark.parametrize("flat", [
    "51.46AUCGF-050废弃的古跃迁至",      # 父项：只有「跃迁至」没距离 ✓
    "跃迁至",                            # 同上 ✓
    "对势力盘踞的地52.73AU",             # 背景的星系距离 ✗ 不是跃迁项 ✓
    "停靠",
    "保存地点…",
])
def test_no_attached_distance(flat):
    assert warp_km_in_line(flat) is None


def test_au_is_not_a_distance():
    """``52.73 AU`` 是星系距离 ✗ —— 换算成 km 会得到 800 万 ✗✗"""
    assert warp_km_in_line("跃迁至52.73AU") is None


def test_inner_only_when_allowed():
    """子菜单里的 "50km内" 不带「跃迁至」✓ —— 只有**悬停过**才认 ✓"""
    assert warp_km_in_line("50km内", allow_inner=True) == 50.0
    assert warp_km_in_line("50km内") is None


def test_hover_point_is_on_the_submenu_item():
    """悬停点必须落在**「跃迁至 ▶」那一块**上 ✓（不是扫描器列表 ✗ 不是直接项 ✗）"""
    xl, xr, ymid = warp_parent_hover_point([ROW_DIRECT, ROW_PARENT], RX0, RY0)
    cx, cy = (xl + xr) // 2, ymid
    assert MENU_X[0] <= cx <= MENU_X[1], f"悬停 x={cx} 不在菜单上 ✗"
    assert cy == RY0 + 100, f"悬停 y={cy} 不是「跃迁至 ▶」那一行 ✗（区域 y 100 ✓）"


def test_hover_skips_the_direct_item():
    """只有**直接项**（带数字）时也**不悬停它** ✓ —— 悬停直接项子菜单不开 ✗

    退回整行中点会落到扫描器列表里 ✗，但至少不能骗自己"已经悬停父项" ✓。
    """
    xl, xr, ymid = warp_parent_hover_point([ROW_DIRECT], RX0, RY0)
    assert (xl + xr) // 2 == (417 + 507) // 2 + RX0     # 落在「跃迁至0m内」那块上 ✓
    assert ymid == RY0 + 77


def test_no_parent_no_point():
    assert warp_parent_hover_point([], RX0, RY0) is None
