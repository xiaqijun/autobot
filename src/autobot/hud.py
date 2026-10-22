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

import threading
import time

__all__ = ["HUD_REGION", "green_mask", "sample_status", "sample_status_async",
           "AsyncSample"]

HUD_REGION = (900, 850, 1420, 1032)
"""HUD 底部中间一带（电容环 + 装备托盘 ✓）—— 只在这儿找绿光晕，免得扫满屏 ✓"""


def green_mask(img):
    """亮绿色（绿明显压过红蓝 ✓）—— 装备"在转"的光晕就是这个色 ✓"""
    import numpy as np

    b = img[:, :, 0].astype(int)
    g = img[:, :, 1].astype(int)
    r = img[:, :, 2].astype(int)
    return ((g - np.maximum(r, b) > 25) & (g > 70)).astype("uint8")


class AsyncSample:
    """后台采样的句柄 ✓ —— ``sample_status_async`` 的返回值 ✓

    ``result()`` 才等 ✓（在那之前采样在别的线程里跑 ✓）——
    预检就这么用：**采样和读扫描器并行** ✓（以前是串的：先 5 秒 OCR、再干等 4 秒 ✗）。
    """

    def __init__(self, fn, *args, **kwargs):
        self._box: dict = {}
        self._t = threading.Thread(target=self._run, args=(fn, args, kwargs),
                                   daemon=True, name="hud-sample")
        self._t.start()

    def _run(self, fn, args, kwargs) -> None:
        try:
            self._box["v"] = fn(*args, **kwargs)
        except BaseException as exc:          # noqa: BLE001 —— 拿出来给主线程抛 ✓
            self._box["e"] = exc

    @property
    def done(self) -> bool:
        return not self._t.is_alive()

    def result(self, timeout: float | None = None):
        """等采样结束 ✓（超时返回 ``None`` ✓ —— 采样卡住也不许把主线程拖死 ✗）"""
        self._t.join(timeout)
        if self._t.is_alive():
            return None
        if "e" in self._box:
            raise self._box["e"]
        return self._box.get("v")


def sample_status_async(grab, **kwargs) -> AsyncSample:
    """:func:`sample_status` 的后台版 ✓（参数一模一样 ✓）"""
    return AsyncSample(sample_status, grab, **kwargs)


def sample_status(grab, *, boxes, seconds: float = 4.0, peak_threshold: float = 150.0,
                  spread_threshold: float = 30.0, motion_threshold: float = 25.0,
                  keys=(), frame_interval: float = 0.25,
                  max_frames: int | None = None) -> list:
    """采一会儿 -> 每件装备的**峰值 / 波动 / 转动** + 开关状态 ✓

    **装备"开着"到底长什么样**（用户 2026-10-20 的说法 ✓）："有一条**白线绕着装备转圈**" ✓
    —— 图标外面那圈环上有一段绿弧 ✓，开起来时那圈**在转** ✓（转的是线，颜色不一定是绿的 ✓）。

    判据（2026-10-16 看着时间线重定 ✓ 2026-10-20 补了"转动"这一路 ✓）::

        关着   图标一动不动 ✓ 绿弧是**静态**的 ✓
                实测：整整 100 秒 min = max = 96（平得像地板 ✓）；帧间变化 ~0~5 ✓
        开着   **在转** + 绿弧一亮一暗（约 2 秒一个来回 ✓）
                实测：绿 145 → 91 → 4 → 90 → 145（亮时 300~500 ✓）；帧间变化 40~160 ✓

    => ``on = (绿波动 >= spread) 或 (绿峰值 >= peak) 或 (帧间变化 >= motion)`` ✓

    .. important::
       三个坑都踩过 ✗：

       * **只采一帧** —— 撞上脉动谷底（4 px）就把"开着"读成"关着" ✓
       * **只比峰值** —— 关着时的静态绿弧本来就有 ~96 px ✓，
         老阈值 60 于是把"关着"读成"开着" ✗（今天就是它报的错 ✓）
       * **只数绿色** —— 真正转的是**白线** ✓，绿只是环上那一段 ✓；
         不同模块/不同颜色下"绿"未必都在 ✓，所以再补一路**运动**判据 ✓（颜色无关 ✓）

    :param grab: 抓一帧的回调（``() -> ndarray`` ✓）
    :param boxes: 装备图标的屏幕矩形列表（``settings.装备图标位置`` ✓）
    :param motion_threshold: **环在转**的判据 ✓（帧间最大像素变化，见下 ✓）
    :return: ``[{"box","peak","low","spread","motion","on","key"}, ...]``（顺序和 boxes 一致 ✓）
    """
    import cv2

    boxes = list(boxes)
    keys = list(keys)
    peak = [0] * len(boxes)
    low = [1 << 30] * len(boxes)
    motion = [0] * len(boxes)
    """**帧间最大像素变化** ✓ —— 用户（2026-10-20）："装备开启实际有一条**白线绕着装备转圈**" ✓

    数绿像素是在数**环上那段绿弧**（能分开关 ✓，但只在"绿"上成立 ✗）。
    "环在转"是**时间上的运动** ✓ —— 颜色不看了，直接比相邻两帧同一块像素变了多少 ✓：
        开着：转动的那条线每帧都在换位置 ✓ 实测最大变化 40~160 ✓
        关着：图标一动不动 ✓ 实测 ~0~5 ✓
    两路**或**起来（绿弧亮/暗 **或** 环在动 = 开着 ✓）——
    多一路只会让"判开着"更容易 ✓（少按一次 = 少一次把开着的关掉 ✗）。
    """
    prev: list | None = None
    t0 = time.time()
    got = 0
    while got == 0 or (time.time() - t0) < seconds:
        if max_frames is not None and got >= max_frames:
            break
        frame = grab()
        m = green_mask(frame)
        for i, (x1, y1, x2, y2) in enumerate(boxes):
            patch = frame[y1:y2, x1:x2]
            n = int(m[y1:y2, x1:x2].sum())
            peak[i] = max(peak[i], n)
            low[i] = min(low[i], n)
            if prev is not None and prev[i] is not None and prev[i].shape == patch.shape:
                motion[i] = max(motion[i], int(cv2.absdiff(patch, prev[i]).max()))
        prev = [frame[y1:y2, x1:x2].copy() for (x1, y1, x2, y2) in boxes]
        got += 1
        # **提前收工** ✓（2026-10-20）：每一件都已经"亮过又暗过"（spread 够大）
        # 或者都在转（motion 够大）—— 结论已经不会变了 ✓ 就不用采满 4 秒 ✓。
        # 有**任何一件**既没脉动又没转动（多半是关着）就老实采满 ✓。
        if boxes and all(peak[i] - low[i] >= spread_threshold
                         or motion[i] >= motion_threshold
                         for i in range(len(boxes))):
            break
        time.sleep(frame_interval)
    out = []
    for i, b in enumerate(boxes):
        spread = peak[i] - low[i]
        on = (spread >= spread_threshold or peak[i] >= peak_threshold
              or motion[i] >= motion_threshold)
        out.append({"box": b, "peak": peak[i], "low": low[i], "spread": spread,
                    "motion": motion[i], "on": on,
                    "key": keys[i] if i < len(keys) else "?"})
    return out
