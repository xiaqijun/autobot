"""看颜色 —— 总览的**友军蓝** / 本地名单的**红名**（按颜色认，不认字 ✓）。

从 ``scripts/friendly_check.py`` 搬进来的 ✓（那边现在只剩 CLI 壳子 ✓）。

为什么按颜色认
--------------
用户："识别颜色就行了都是蓝色的" / "是前面图标是红色的"。
比认字稳得多：不用 OCR、不用模板、不依赖字体 —— 只数"有多少个偏色像素" ✓。

**两个判据不一样，别互相套用** ✗（实测撞出来的）::

    总览友军 = 整行蓝色底纹     -> 用"整行占比 >= 45%"
    本地红名 = 一个红色小图标   -> 用"这一带上红像素够多"（整行占比永远认不出 ✗）
"""

from __future__ import annotations

import argparse

import numpy as np

__all__ = [
    "DEFAULT_REGION", "LOCAL_REGION", "MIN_ROW_FRAC", "MIN_ENEMY_PIXELS",
    "MIN_ROW_LINES", "BLUE_MIN_B", "RED_MIN_R",
    "tint_of", "blue_tint", "blue_rows", "enemy_rows", "has_friendly",
    "parse_region", "_fmt",
]

DEFAULT_REGION = (1400, 170, 1910, 700)
"""总览列表区域 ``(x1, y1, x2, y2)``（屏幕坐标 ✓）。

.. important::
   上边界原来写的 **235，把前两行整个切掉了** ✗ —— 实测：

        y≈148  标签栏（跃迁/作战/…）
        y≈181  **列标题**（距离 | 名字 | 类型 | 速度 | 联盟）
        y≈200  **第一行数据**（0m | 空堡 | [FRT]）  ← 被切掉的就是它

   后果是**假阴性**：最上面那一行读不到，"最近的物体"就变成了第二行 ✗。

   也别框进 y 163~174（标题）和 y 200~214（标签栏图标都是 UI 自己的蓝 ✗）。
"""

MIN_ROW_FRAC = 0.45
"""一条扫描线上，偏蓝像素占比超过它就认为**这一行是友军底纹**（总览用）。"""

MIN_ENEMY_PIXELS = 20
"""本地名单里，一条横带上至少这么多**红像素**才算一个红名。

实测两组数据分得很开：

    有红名：337 个红像素集中在 y 436~447（约 12 条线，每线约 28 个）
    没红名：全区只有 44 个，散在各处，单线最多 8 个
"""

MIN_ROW_LINES = 4
"""连续这么多条扫描线都偏蓝，才算**一条友军行**。

实测：友军那条蓝色底纹**只有 4~5 条扫描线高**，但宽度占比 92.5% ——
**别拿行高当依据，拿宽度占比当依据** ✗。
"""

BLUE_MIN_B = 24
"""偏蓝像素的蓝通道下限 —— 总览背景是 ``RGB(12,12,12)``，比它亮一点才算底纹。"""

LOCAL_REGION = (50, 330, 250, 700)
"""本地(Local)名单的区域 —— 屏幕**左侧**那一栏，标题「本地 (N)」下面 ✓。"""

RED_MIN_R = 24
"""偏红像素的红通道下限（和 :data:`BLUE_MIN_B` 对称）。"""


def tint_of(img, region, kind: str = "blue"):
    """``region`` 里"偏蓝"或"偏红"的像素（布尔矩阵）+ 实际用的区域 ✓

    判据刻意做得很宽：这些标记是**整行底纹/图标**（不是文字），可能很暗；
    而背景是纯灰 ``RGB(12,12,12)``（三通道相等）—— "略偏色"就已经是信号 ✓
    """
    x1, y1, x2, y2 = region
    h, w = img.shape[:2]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    roi = img[y1:y2, x1:x2].astype(int)
    if roi.size == 0:
        return np.zeros((0, 0), dtype=bool), (x1, y1, x2, y2)
    b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
    if kind == "red":
        tint = (r - b > 8) & (r - g > 4) & (r > RED_MIN_R)
    else:
        tint = (b - r > 8) & (b - g > 4) & (b > BLUE_MIN_B)
    return tint, (x1, y1, x2, y2)


def blue_tint(img, region):
    """``region`` 里"偏蓝底纹"的像素（友军）✓"""
    return tint_of(img, region, "blue")


def blue_rows(tint, offset_y: int, region_w: int, *, gap: int = 2):
    """把"整行偏蓝"的扫描线归拢成行 -> ``[(y1, y2, 占比), ...]`` ✓"""
    frac = tint.mean(axis=1) if tint.size else np.zeros(0)
    ys = [i for i, f in enumerate(frac) if f >= MIN_ROW_FRAC]
    if not ys:
        return []
    out: list[tuple[int, int, float]] = []
    start = prev = ys[0]
    for y in ys[1:]:
        if y - prev > gap:
            seg = frac[start:prev + 1]
            out.append((offset_y + start, offset_y + prev, float(seg.max())))
            start = y
        prev = y
    seg = frac[start:prev + 1]
    out.append((offset_y + start, offset_y + prev, float(seg.max())))
    return [r for r in out if r[1] - r[0] + 1 >= MIN_ROW_LINES]


def enemy_rows(tint, offset_y: int, *, gap: int = 3,
               minimum: int = MIN_ENEMY_PIXELS) -> list[tuple[int, int, int]]:
    """本地名单里"红名"的行 -> ``[(y1, y2, 红像素数), ...]`` ✓

    **判据和总览那边不一样，而且差别是实测撞出来的** ✗：
    红名是**名字前面那个小图标**（约 20x16），不是字、也不是整行底纹 ——
    拿总览那套"整行占比"来验，有红名时最高一条线才 7.0%（阈值 45%）✗。
    """
    counts = tint.sum(axis=1)
    ys = [i for i, c in enumerate(counts) if c > 0]
    if not ys:
        return []
    out: list[tuple[int, int, int]] = []
    start = prev = ys[0]
    for y in ys[1:]:
        if y - prev > gap:
            n = int(counts[start:prev + 1].sum())
            if n >= minimum:
                out.append((offset_y + start, offset_y + prev, n))
            start = y
        prev = y
    n = int(counts[start:prev + 1].sum())
    if n >= minimum:
        out.append((offset_y + start, offset_y + prev, n))
    return out


def _fmt(f: float) -> str:
    """两个判据返回的第三个数含义不同（占比 0~1 / 像素数 >= 20），格式分开 ✓"""
    return f"占比 {f:.0%}" if f <= 1 else f"{f:.0f} 像素"


def has_friendly(client, region=DEFAULT_REGION):
    """抓一帧看总览里有没有**蓝色底纹的整行** -> ``([行...], 帧)`` ✓"""
    from .actions import grab_frame

    img = grab_frame(client).image
    tint, (x1, y1, x2, y2) = blue_tint(img, region)
    rows = blue_rows(tint, y1, x2 - x1)
    return rows, img


def parse_region(s: str) -> tuple[int, int, int, int]:
    """``"x1,y1,x2,y2"`` -> 四元组（给 argparse 用 ✓）"""
    parts = [p.strip() for p in s.replace("，", ",").split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("区域要写成 x1,y1,x2,y2 四个整数")
    return tuple(int(p) for p in parts)  # type: ignore[return-value]
