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


def sample_status(grab, *, boxes, seconds: float = 4.0, peak_threshold: float = 150.0,
                  spread_threshold: float = 30.0, keys=(),
                  frame_interval: float = 0.25) -> list:
    """采一会儿 -> 每件装备的**峰值 / 波动** + 开关状态 ✓

    判据（2026-10-16 看着时间线重定 ✓ —— 别再猜 ✗）::

        关着   平的一条线 —— 只有图标顶上那道**静态绿弧**，不动 ✓
                实测：整整 100 秒 min = max = 96（平得像地板 ✓）
        开着   **在脉动** —— 绿光晕一亮一暗，约 2 秒一个来回 ✓
                实测：145 → 91 → 4 → 90 → 145 …（亮的时候能到 300~500 ✓）

    => ``on = (波动 >= spread_threshold) 或 (峰值 >= peak_threshold)`` ✓

    .. important::
       两个坑都踩过 ✗：

       * **只采一帧** —— 撞上脉动谷底（4 px）就把"开着"读成"关着" ✓
       * **只比峰值** —— 关着时的静态绿弧本来就有 ~96 px ✓，
         老阈值 60 于是把"关着"读成"开着" ✗（今天就是它报的错 ✓）

    :param grab: 抓一帧的回调（``() -> ndarray`` ✓）
    :param boxes: 装备图标的屏幕矩形列表（``settings.装备图标位置`` ✓）
    :return: ``[{"box","peak","low","spread","on","key"}, ...]``（顺序和 boxes 一致 ✓）
    """
    boxes = list(boxes)
    keys = list(keys)
    peak = [0] * len(boxes)
    low = [1 << 30] * len(boxes)
    t0 = time.time()
    got = 0
    while got == 0 or (time.time() - t0) < seconds:
        m = green_mask(grab())
        for i, (x1, y1, x2, y2) in enumerate(boxes):
            n = int(m[y1:y2, x1:x2].sum())
            peak[i] = max(peak[i], n)
            low[i] = min(low[i], n)
        got += 1
        time.sleep(frame_interval)
    out = []
    for i, b in enumerate(boxes):
        spread = peak[i] - low[i]
        out.append({"box": b, "peak": peak[i], "low": low[i], "spread": spread,
                    "on": spread >= spread_threshold or peak[i] >= peak_threshold,
                    "key": keys[i] if i < len(keys) else "?"})
    return out
