"""HUD 上的**装备状态** —— 靠绿光晕认"开着/关着" ✓。

从 ``scripts/modules.py`` 搬进来的 ✓。

判据（实测 ✓，别再猜 ✗）
------------------------
    关着    峰值绿 7 ~ 26 像素     （只有图标顶上那一小段静态弧 ✓ 稳定）
    开着    4 ~ 173 像素之间**脉动** （约 2 秒一个来回 ✓）

.. important::
   **只采一帧必翻车** ✗：撞上脉动谷底（4 px）就会把"开着"误判成"关着" ——
   要**连续采一会儿取峰值** ✓（实测：第一次测试就是这么翻的 ✓）。

   所以 :func:`sample_status` 采 ``seconds`` 秒（默认 2.0），拿每件装备的**最大**绿像素数
   跟 ``threshold`` 比：> 它 = 开着 ✓
"""

from __future__ import annotations

import time

__all__ = ["HUD_REGION", "green_mask", "sample_status"]

HUD_REGION = (900, 850, 1420, 1032)
"""HUD 底部中间一带（电容环 + 装备托盘 ✓）—— 只在这儿找绿光晕，免得扫满屏 ✓"""


def green_mask(img):
    """亮绿色（绿明显压过红蓝 ✓）—— 装备"在转"的光晕就是这个色 ✓"""
    import numpy as np

    b = img[:, :, 0].astype(int)
    g = img[:, :, 1].astype(int)
    r = img[:, :, 2].astype(int)
    return ((g - np.maximum(r, b) > 25) & (g > 70)).astype("uint8")


def sample_status(grab, *, boxes, seconds: float = 2.0, threshold: float = 60.0,
                  keys=(), frame_interval: float = 0.25) -> list:
    """采一会儿 -> 每个装备的**峰值绿像素数** + 开关状态 ✓

    :param grab: 抓一帧的回调（``() -> ndarray`` ✓ —— 客户端传 ``bot.grab`` ✓）
    :param boxes: 装备图标的屏幕矩形列表（``settings.装备图标位置`` ✓）
    :param threshold: 峰值 > 它就判"开着" ✓（实测取 60 ✓）

    返回 ``[{"box","peak","on","key"}, ...]``，顺序和 ``boxes`` 一一对应 ✓
    """
    boxes = list(boxes)
    keys = list(keys)
    peak = [0] * len(boxes)
    t0 = time.time()
    got = 0
    while got == 0 or (time.time() - t0) < seconds:
        m = green_mask(grab())
        for i, (x1, y1, x2, y2) in enumerate(boxes):
            peak[i] = max(peak[i], int(m[y1:y2, x1:x2].sum()))
        got += 1
        time.sleep(frame_interval)
    return [{"box": b, "peak": peak[i], "on": peak[i] > threshold,
             "key": keys[i] if i < len(keys) else "?"}
            for i, b in enumerate(boxes)]
