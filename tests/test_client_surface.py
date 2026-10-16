"""客户端 / 流程的**表面**测试 —— 不需要游戏 ✓

盯住几件容易悄悄坏掉的事 ✓：

1 导入 ``autobot.client`` / ``autobot.flows`` **不能**把 torch / onnxruntime 拉进来 ✗
  （同一进程里跑过它们之后，抓帧必崩 —— 访问违例 ✓ 见 ocr_worker.py ✓）
2 组合键解析（``alt+f1`` -> 修饰键 + 主键 ✓）
3 异常名拆解 + 保留规则（"保留废弃老巢" ✓）
4 OCR 条目 -> **可点的行框**（y 取名字框中心、x 锁在名字列 ✓）
5 流程注册表（``bot.py`` 靠它列流程 / 发子命令 ✓）
6 区域解析 + 红名判据（合成图，不用抓屏 ✓）
"""

from __future__ import annotations

import sys

import numpy as np


def test_client_import_does_not_pull_heavy_libs():
    """命门 ✓：客户端/流程的导入路径里**不允许**出现 torch/ultralytics/onnxruntime"""
    import autobot.client  # noqa: F401
    import autobot.flows  # noqa: F401
    import autobot.window_detect  # noqa: F401

    assert "torch" not in sys.modules
    assert "ultralytics" not in sys.modules
    assert "onnxruntime" not in sys.modules


def test_hotkey_parse():
    from autobot.hotkey import parse_hotkey
    from autobot.jdkey import Modifier

    mods, key = parse_hotkey("alt+f1")
    assert mods == int(Modifier.LALT) and key == "f1"
    mods, key = parse_hotkey("shift+f")
    assert mods == int(Modifier.LSHIFT) and key == "f"
    mods, key = parse_hotkey("ctrl+shift+r")
    assert mods == int(Modifier.LCTRL) | int(Modifier.LSHIFT) and key == "r"


def test_classify_and_keep():
    from autobot.anomalies import classify, is_keep

    c = classify("废弃的古斯塔斯老巢（难度8）")
    assert c["状态"] == "废弃" and c["类型"] == "古斯塔斯老巢" and c["难度"] == 8
    assert is_keep(c)
    assert not is_keep(classify("隐秘的古斯塔斯避难所（难度5）"))
    assert not is_keep(classify("废弃的无人机小队"))


def test_row_box_from_ocr_record():
    from autobot.anomalies import row_box

    rec = {"y": 300, "名字框": (200, 300, 300, 312)}
    row = row_box(rec, (100, 200, 700, 900))
    assert (row.top, row.bottom) == (300, 312)          # 名字框中心 306 ±6 ✓
    assert (row.x1, row.x2) == (200, 480)               # 窗口 x1=100 -> 名字列 100..380 ✓

    row2 = row_box({"y": 300}, (100, 200, 700, 900))    # 没名字框 -> 按文本顶推算 ✓
    assert (row2.top, row2.bottom) == (301, 313)


def test_flows_registry():
    from autobot.flows import FLOWS, get

    assert "rat" in FLOWS
    flow = get("rat")
    assert flow is not None
    assert flow.name == "rat" and flow.title


def test_region_parse():
    from autobot.tint import parse_region

    assert parse_region("1, 2, 3, 4") == (1, 2, 3, 4)
    assert parse_region("1400，170，1910，700") == (1400, 170, 1910, 700)  # 全角逗号也行 ✓


def test_enemy_rows_synthetic():
    from autobot.tint import enemy_rows

    t = np.zeros((60, 40), dtype=bool)
    t[10:14, 5:12] = True                               # 一个约 4x7 的"红图标" = 28 像素 ✓
    rows = enemy_rows(t, offset_y=100)
    assert rows, "28 个红像素 >= 20，应该认出来 ✓"
    assert rows[0][0] == 110 and rows[0][2] == 28
    assert enemy_rows(np.zeros((60, 40), dtype=bool), 0) == []


def test_blue_rows_synthetic():
    from autobot.tint import blue_rows

    t = np.zeros((60, 200), dtype=bool)
    t[20:24, :] = True                                   # 一整行蓝底纹（4 条线 ✓）
    rows = blue_rows(t, offset_y=50, region_w=200)
    assert rows and rows[0][0] == 70 and rows[0][1] == 73


def test_hud_module_criterion():
    """装备判据（2026-10-16 重定 ✓）：平的=关着 / **脉动**=开着 / 一直很亮=开着 ✓"""
    import itertools

    from autobot.hud import sample_status

    boxes = [(0, 0, 20, 20)]
    dark = np.zeros((20, 20, 3), dtype=np.uint8)
    lit = np.zeros((20, 20, 3), dtype=np.uint8)
    lit[:, :, 1] = 200                                   # 纯绿 -> 整个框都在掩膜里 ✓

    # 关着：平的一条线（静态绿弧那种"稳" ✓）-> 关着 ✓
    st = sample_status(lambda: dark, boxes=boxes, seconds=0.3, frame_interval=0.05)
    assert not st[0]["on"] and st[0]["spread"] == 0

    # 开着（脉动）-> 波动大 -> 开着 ✓
    pulses = itertools.cycle([dark, lit, dark, lit])
    st2 = sample_status(lambda: next(pulses), boxes=boxes, seconds=0.4,
                        frame_interval=0.05)
    assert st2[0]["on"] and st2[0]["spread"] > 0

    # 开着（一直很亮，不脉动）-> 峰值高 -> 开着 ✓
    st3 = sample_status(lambda: lit, boxes=boxes, seconds=0.3, frame_interval=0.05)
    assert st3[0]["on"] and st3[0]["peak"] >= 150
