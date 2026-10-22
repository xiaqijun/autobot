"""「信息」窗别再弹了 ✓ —— 两个办法：**别点出它** ✓ + 已经弹了**关掉它** ✓

用户（2026-10-21 23:0x 给了截图）："**把这个跳异常弹窗删了**" ✓ ——
那扇窗是 EVE 的「信息」（双击总览条目就弹 ✓）。

根因（这次的）✗：**毫秒级快路不验证菜单开没开就点** ✓
—— 右键要是没开菜单（行被总览按距离重排挪走 ✓ / 右键丢包 ✓），
那一下左键就落在**总览行本身**上 ✓，和"选中这一行"的上一发左键凑成**双击** ✗ ->
游戏判定"显示信息" ✓ 窗就出来了 ✗。

所以两道闸：

1. `_menu_present` ✓：**菜单没真开出来就不许盲点** ✓（右键前后差分 ✓ 2~10ms ✓）
2. `stray_window_boxes` / `close_info_window` ✓：真弹出来了就**认出来并点 × 关掉** ✓
   （只认标题写着「信息」的 ✓ —— 认错窗就点错地方 ✗）
"""

from __future__ import annotations

import cv2
import numpy as np

from autobot.client import BotClient, stray_window_boxes


def _scene():
    """一帧"啥都没弹"的画面 ✓（左下角有扇我们的总览窗 ✓）"""
    canvas = np.full((400, 500, 3), (11, 11, 11), np.uint8)
    cv2.rectangle(canvas, (20, 200), (240, 380), (36, 35, 34), 1)
    cv2.putText(canvas, "overview", (30, 250), cv2.FONT_HERSHEY_SIMPLEX,
                0.5, (200, 200, 200), 1, cv2.LINE_AA)
    return canvas


def _with_menu(scene):
    """右键之后：多出一块菜单面板 ✓"""
    out = scene.copy()
    cv2.rectangle(out, (100, 100), (240, 300), (240, 240, 240), 1)
    cv2.rectangle(out, (101, 101), (239, 299), (10, 10, 10), -1)
    for i in range(3):
        cv2.putText(out, "Yue Qian", (110, 130 + i * 26), cv2.FONT_HERSHEY_SIMPLEX,
                    0.5, (235, 235, 235), 1, cv2.LINE_AA)
    return out


class _Snap:
    """够 `_menu_present` 用的最小替身 ✓（不碰游戏 ✓）"""

    def __init__(self, before, after):
        self._pre_click_frame = before
        self._img = after

    def grab(self):
        return self._img


# ---------------------------------------------------------------- 闸一：别盲点 ✓

def test_menu_present_true_when_menu_drew():
    """菜单真的开出来了 -> 许点 ✓"""
    bot = _Snap(_scene(), _with_menu(_scene()))
    assert BotClient._menu_present(bot, 120, 120, wait=0.05) is True


def test_menu_present_false_when_nothing_drew():
    """**右键没开菜单 -> 不许点** ✗（这一下会变成"双击总览行" ✗ 弹「信息」窗 ✗✗）"""
    bot = _Snap(_scene(), _scene())
    assert BotClient._menu_present(bot, 120, 120, wait=0.05) is False


def test_menu_present_false_without_the_before_frame():
    """没有"右键前那一帧"就判不了 ✓ -> 当没菜单 ✓（宁慢勿错 ✓ 绝不盲点 ✗）"""
    bot = _Snap(None, _with_menu(_scene()))
    assert BotClient._menu_present(bot, 120, 120, wait=0.05) is False


# ---------------------------------------------------------------- 闸二：认出来、关掉 ✓

def test_stray_window_boxes_finds_extra_window():
    """**多出来的那扇大窗** = 可疑（再 OCR 标题确认是「信息」✓ 才敢点 ✓）"""
    known = [(1587, 537, 1906, 766), (227, 23, 708, 504)]
    boxes = [
        (1587, 537, 1906, 766),     # 刷怪窗 ✓ 已知
        (227, 23, 708, 504),        # 扫描器 ✓ 已知
        (600, 100, 900, 400),       # **多出来的** ✓（信息窗）
        (10, 10, 60, 40),           # 太小 = 按钮/角标 ✓ 不当窗
    ]
    strays = stray_window_boxes(boxes, known)
    assert strays == [(600, 100, 900, 400)]


def test_stray_window_boxes_empty_when_all_known():
    known = [(0, 0, 300, 300)]
    assert stray_window_boxes([(0, 0, 300, 300)], known) == []
    assert stray_window_boxes([], known) == []


def test_stray_ignores_boxes_that_merely_overlap_known_ones():
    """框移了几像素（同一扇窗 ✓）不能被当成"多出来的" ✗ —— 判中心点 ✓"""
    known = [(227, 23, 708, 504)]
    assert stray_window_boxes([(228, 24, 707, 503)], known) == []


# ---------------------------------------------------------------- 先认窗，再找多余的 ✓

def test_stray_info_box_recognizes_windows_first():
    """还没认过窗 -> **先认一遍** ✓

    不认的话 `_windows` 是空的 ✗ -> 屏幕上**每一扇**窗都算"多出来的" ✗ ->
    每扇都去 OCR 标题（8 × 0.9 s ✗）。用户 2026-10-22 02:3x 说落地也要关这扇窗 ✓，
    那就会在每轮落地多烧好几秒 ✗ —— 所以这里必须先补一次 `windows()` ✓（有指纹缓存 ✓）。
    """
    calls = []

    class Bot:
        _windows = None

        def windows(self):
            calls.append("windows")
            self._windows = {}
            return {}

        def grab(self):
            return np.zeros((10, 10, 3), np.uint8)

    assert BotClient.stray_info_box(Bot()) is None
    assert calls == ["windows"]


# ---------------------------------------------------------------- 点底部蓝色「关闭」✓

# 用户 2026-10-22 02:4x 的截图里那扇窗（1920x1032 画面 ✓）：
#   窗框 (750,285)-(1130,675) = 380x390 ✓
#   蓝色「关闭」按钮 ≈ (778,620)-(1048,655) ✓
INFO_BOX = (750, 285, 1130, 675)
CLOSE_BTN = (778, 620, 1048, 655)


def test_close_point_lands_on_the_blue_button():
    """**点底部那个蓝色的「关闭」** ✓（用户 02:4x ✓）—— 比标题栏的小 × 好点 ✓"""
    from autobot.client import info_close_point

    px, py = info_close_point(INFO_BOX)
    assert CLOSE_BTN[0] <= px <= CLOSE_BTN[2], f"x={px} 掉出按钮了 ✗"
    assert CLOSE_BTN[1] <= py <= CLOSE_BTN[3], f"y={py} 掉出按钮了 ✗"
    # 按钮中线附近 ✓（别贴着边 ✓）
    assert abs(py - (CLOSE_BTN[1] + CLOSE_BTN[3]) // 2) <= 8


def test_close_point_scales_with_the_window():
    """窗口大小变了也照样落在按钮上 ✓（按比例算 ✓ 不写死像素 ✓）"""
    from autobot.client import info_close_point

    for k in (0.8, 1.0, 1.25):
        w, h = int(380 * k), int(390 * k)
        x1, y1 = 400, 200
        box = (x1, y1, x1 + w, y1 + h)
        px, py = info_close_point(box)
        # 按钮跟着窗口缩放 ✓ 中心 = 窗中心 x / 0.905h
        assert abs(px - (x1 + w // 2)) <= 2
        assert abs(py - (y1 + int(h * 0.905))) <= 2
        # 仍在窗内 ✓（别点到窗外 ✗）
        assert x1 < px < x1 + w and y1 < py < y1 + h


def test_x_point_is_the_title_bar_corner():
    """兜底那个 ×：标题栏右上角 ✓（离右边 16px / 离上边 12px ✓）"""
    from autobot.client import info_x_point

    px, py = info_x_point(INFO_BOX)
    assert px == INFO_BOX[2] - 16
    assert py == INFO_BOX[1] + 12
    assert INFO_BOX[1] < py < INFO_BOX[3]
