"""探针扫描器：把列表切成一行一行。

⚠️ 这里**不解析文字**（不 OCR）。为什么
======================================
"该刷哪些"完全可以交给**游戏自己的过滤器** —— 扫描器右上角那个
「已过滤 N 个」。不想刷矿石地点，就在游戏里过滤掉，列表里剩下的就都是要刷的。
在 Python 里重做一遍过滤既麻烦又容易和游戏不一致。

所以这个模块只回答一个问题：**列表里第几行在画面的哪个位置**。
行了之后，右键点它、弹菜单、选「跃迁至」，就够了。

行怎么切（实测）
================
用**左侧图标列**：每行左边有一个图标，图标之间的间距就是行距。实测数据：

    图标块    y 85~97, 105~117, 125~137, ...   高 13px，中心间距恒为 20
    分隔线    y 100~101, 120~121, 140~141, ... 高 2px，夹在两行图标之间
    列表底部的「未装配发射器」栏间隔 26px（明显大于 20）—— 靠这个把它排除掉

所以做法是：

  1. 取窗口左侧一条窄带，逐行算"与背景的差异" = 内容量
  2. 内容量超阈值且**足够高**（≥8px）的连续块 = 图标（把 2px 的分隔线滤掉）
  3. 从第一个图标起，按行距往下走，**间隔偏离超过 20% 就停** —— 挡住底部那一栏
"""

from __future__ import annotations

import random
from dataclasses import dataclass

import cv2
import numpy as np

from .ui import UiWindow
from .vision import FrameView

__all__ = [
    "ScanRow",
    "ScrollState",
    "find_scan_rows",
    "read_scrollbar",
    "annotate_rows",
    "pick_rows",
    "DEFAULT_ICON_STRIP",
    "DEFAULT_FIRST_ROW_HINT",
    "SCROLLBAR_INSET",
]

SCROLLBAR_INSET: tuple[int, int] = (13, 11)
"""滚动条相对窗口**右边界**的横向位置 ``(左内缩, 右内缩)``。

实测：窗口 446 宽时滚动条落在 x 433~434，也就是右边界往左 13 到 11 像素之间。
滑块是亮的（灰度约 92）、轨道是暗的（约 23），对比很明显。
"""

DEFAULT_ICON_STRIP: tuple[int, int] = (6, 36)
"""图标列在窗口内的横向范围 ``(左, 右)``（相对窗口左边）。

实测：窗口左边 6~36 像素这一条足够盖住所有行的图标，
又不会碰到右边的文字（文字列从 60 往后开始）。
"""

DEFAULT_FIRST_ROW_HINT = 60
"""从窗口顶部往下多少像素开始找图标。用来跳过标题栏和列头。"""

_ICON_MIN_HEIGHT = 8
_LINE_THRESHOLD = 0.6
_GREEN_LEAD = 40
"""行分隔线在**颜色**上的特征：绿通道明显高于红蓝。

实测那条线是纯绿 ``(B,G,R) = (1,115,1)``，绿色占比 0.78，
而行体（含选中高亮）是蓝紫色 ``(39,59,94)``。**所以按颜色认比按亮度认稳**
—— 选中时整行变亮，亮度信息全糊在一起，但绿线依然是绿的。
"""
_GREEN_MARGIN = 40

_ICON_CONTENT_THRESHOLD = 0.05
_ICON_CONTRAST = 25
_PITCH_TOLERANCE = 0.2


@dataclass(frozen=True)
class ScanRow:
    """扫描器列表里的一行。坐标是**画面坐标**。"""

    index: int
    top: int
    bottom: int
    x1: int
    x2: int

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[int, int]:
        """行中心 —— **右键点击用这个**。"""
        return (self.x1 + self.x2) // 2, (self.top + self.bottom) // 2

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self.x1, self.top, self.x2 - self.x1, self.height

    def __repr__(self) -> str:
        return (f"ScanRow(#{self.index}, y {self.top}~{self.bottom}, "
                f"x {self.x1}~{self.x2}, 中心 {self.center})")


@dataclass(frozen=True)
class ScrollState:
    """列表右侧滚动条的状态 —— 用来判断"还有多少没看到"。"""

    thumb_top: int
    thumb_bottom: int
    track_top: int
    track_bottom: int

    @property
    def thumb_len(self) -> int:
        return self.thumb_bottom - self.thumb_top

    @property
    def track_len(self) -> int:
        return self.track_bottom - self.track_top

    @property
    def visible_ratio(self) -> float:
        """滑块占轨道的比例 ≈ 可见行数 / 总行数。列不可滚动时是 1.0。"""
        if self.track_len <= 0:
            return 1.0
        return min(1.0, self.thumb_len / self.track_len)

    @property
    def estimated_total(self) -> float:
        """按可见比例估算总行数。**是估算** —— 滑块长度有最小值和取整误差。"""
        r = self.visible_ratio
        return float("inf") if r <= 0 else 1.0 / r

    @property
    def at_top(self) -> bool:
        return self.thumb_top - self.track_top <= 3

    @property
    def at_bottom(self) -> bool:
        return self.track_bottom - self.thumb_bottom <= 3

    @property
    def scrollable(self) -> bool:
        """滑块明显短于轨道 = 有内容超出视野。"""
        return self.visible_ratio < 0.92

    def __repr__(self) -> str:
        return (f"ScrollState(滑块 {self.thumb_len}/{self.track_len}px = "
                f"{self.visible_ratio * 100:.0f}%, "
                f"{'顶部' if self.at_top else ''}{'底部' if self.at_bottom else ''}"
                f"{' 可滚动' if self.scrollable else ' 一屏装得下'})")


def _content_profile(strip: np.ndarray) -> np.ndarray:
    """图标列每一行的"内容量"：这一行里有多少比例的像素跟背景明显不同。"""
    gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    if gray.size == 0:
        return np.zeros(0)
    bg = float(np.median(gray))
    return (np.abs(gray.astype(np.int16) - bg) > _ICON_CONTRAST).mean(axis=1)


def _group_runs(hit: list[int]) -> list[tuple[int, int]]:
    """把一串 y 归成连续的小段（间隔 ≤ 2 的算同一段）。"""
    blocks: list[tuple[int, int]] = []
    for y in hit:
        if blocks and y - blocks[-1][1] <= 2:
            blocks[-1] = (blocks[-1][0], y)
        else:
            blocks.append((y, y))
    return blocks


def _separator_bands(content: np.ndarray, *, start: int) -> list[tuple[int, int]]:
    """找**行分隔线**：那种横贯整列的长横线。

    为什么不用"图标块"来切行
    ------------------------
    图标块会跟**分隔线、表头文字、面板边缘粘成一整块**。实测抓到过
    顶部 ``60~192`` 连成一片（132 行高），于是"第一个图标块"的中心是 126，
    跟真正的第一个图标（206）差 80 —— 行距检查一看不对就 ``break``，
    整个 14 行的列表只切出 **1 行**。

    而分隔线是**整条都亮**（实测内容量 0.9），跟图标块（0.2~0.5）分得很开，
    所以按"内容量 > :data:`_LINE_THRESHOLD`"就能干净地挑出来。
    """
    hit = [y for y in range(start, len(content)) if content[y] > _LINE_THRESHOLD]
    return _group_runs(hit)


def _icon_blocks(strip: np.ndarray, *, start: int) -> list[tuple[int, int]]:
    """在图标列里找"内容块"，返回 ``[(y1, y2), ...]``（相对窗口顶）。"""
    content = _content_profile(strip)
    if content.size == 0:
        return []
    hit = [y for y in range(start, content.shape[0]) if content[y] > _ICON_CONTENT_THRESHOLD]
    # 太矮的是行间的分隔线，不是图标
    return [(a, b) for a, b in _group_runs(hit) if b - a + 1 >= _ICON_MIN_HEIGHT]



def _even_bands(
    bands: list[tuple[int, int]], *, tolerance_ratio: float = 0.25,
) -> list[tuple[int, int]]:
    """从一堆"横线"里挑出**等距的那一串**（行分隔线），噪声段直接跳过。

    实测分隔线会混进噪声：表头文字的笔画（12px 那种）、底栏的上边缘
    （17px 高的块）都会被当成"横线"。所以不能要求"所有间隔都一样"
    （那样一条噪声就整体作废，退回老路又是 1 行），
    而是**每段都试做起点，贪心往后接**，最后取最长的那一串。
    """
    tops = [a for a, _ in bands]
    if len(tops) < 2:
        return []
    gaps = [tops[i] - tops[i - 1] for i in range(1, len(tops))]
    plausible = [g for g in gaps if 8 <= g <= 60]
    if len(plausible) < 2:
        return []
    pitch = int(np.median(plausible))
    if pitch < 8:
        return []
    tol = max(2.0, pitch * tolerance_ratio)

    best: list[tuple[int, int]] = []
    for start in range(len(bands)):
        kept = [bands[start]]
        expected = tops[start] + pitch
        for band in bands[start + 1:]:
            if band[0] < expected - tol:
                continue                     # 太近 —— 是噪声，跳过
            if abs(band[0] - expected) > tol:
                break                        # 太远 —— 这一串断了
            kept.append(band)
            expected = band[0] + pitch
        if len(kept) > len(best):
            best = kept
    return best


def _rows_from_separators(
    strip: np.ndarray,
    window: UiWindow,
    *,
    start_hint: int,
    pitch_tolerance: float,
) -> list[ScanRow]:
    """按**行分隔线**切行。认不出规律就返回空列表，让调用方走图标块那条老路。"""
    content = _content_profile(strip)
    if content.size == 0:
        return []
    bands = _even_bands(
        _separator_bands(content, start=max(0, start_hint)),
        tolerance_ratio=pitch_tolerance,
    )
    if len(bands) < 3:
        return []
    tops = [a for a, _ in bands]
    pitch = tops[1] - tops[0]

    spans: list[tuple[int, int]] = []
    # 首行的**上边界**常常被表头文字盖住、认不出来（实测第一行只找到下边界）。
    # 上面还有一行距的空间、而且那块里确实有东西，就把它补上。
    if tops[0] - pitch >= start_hint:
        above = content[tops[0] - pitch:tops[0]]
        if above.size and float(above.max()) > _ICON_CONTENT_THRESHOLD:
            spans.append((tops[0] - pitch, tops[0]))
    spans.extend((tops[i], tops[i + 1]) for i in range(len(tops) - 1))
    return [
        ScanRow(index=i, top=window.y + top, bottom=window.y + bottom,
                x1=window.x + 2, x2=window.right - 2)
        for i, (top, bottom) in enumerate(spans)
    ]


def _green_line_tops(crop: np.ndarray) -> list[int]:
    """找**行分隔线**：左侧那条绿线。返回每条线的起始 y（窗口内坐标）。"""
    b = crop[:, :, 0].astype(np.int16)
    g = crop[:, :, 1].astype(np.int16)
    r = crop[:, :, 2].astype(np.int16)
    green = (g - np.maximum(b, r)) > _GREEN_MARGIN
    lead = green[:, :min(_GREEN_LEAD, crop.shape[1])].mean(axis=1)
    hit = [y for y in range(crop.shape[0]) if lead[y] > 0.5]
    return [a for a, _ in _group_runs(hit)]


def _rows_from_green(
    crop: np.ndarray, window: UiWindow, *, tolerance_ratio: float = 0.25
) -> list[ScanRow]:
    """按**绿色行分隔线**切行。认不出规律就返回空列表。

    这条线是绿色的（实测 ``(1,115,1)``），而行体哪怕是选中高亮也只是蓝紫色 ——
    所以**选中状态下照样认得出来**。而按亮度认的那套会被高亮糊住
    （实测 14 行的列表只切出 1 行）。

    绿线的位置是每行的**上边界**，所以 ``[线 i, 线 i+1)`` 就是第 i 行；
    最后一条线下面还有一个行（它没有下边界），窗口里放得下就补上。
    """
    tops = _green_line_tops(crop)
    if len(tops) < 3:
        return []
    gaps = [tops[i] - tops[i - 1] for i in range(1, len(tops))]
    pitch = int(np.median(gaps))
    if pitch < 8 or pitch > 120:
        return []
    limit = max(2.0, pitch * tolerance_ratio)
    if any(abs(gap - pitch) > limit for gap in gaps):
        return []                      # 间距不规律 —— 大概是别的东西
    spans = [(tops[i], tops[i + 1]) for i in range(len(tops) - 1)]
    if tops[-1] + pitch <= crop.shape[0]:
        spans.append((tops[-1], tops[-1] + pitch))
    return [
        ScanRow(index=i, top=window.y + top, bottom=window.y + bottom,
                x1=window.x + 2, x2=window.right - 2)
        for i, (top, bottom) in enumerate(spans)
    ]


def find_scan_rows(
    frame: FrameView | np.ndarray,
    window: UiWindow,
    *,
    icon_strip: tuple[int, int] = DEFAULT_ICON_STRIP,
    start_hint: int = DEFAULT_FIRST_ROW_HINT,
    pitch_tolerance: float = _PITCH_TOLERANCE,
) -> list[ScanRow]:
    """把扫描器列表切成一行一行，**从上往下**编号。

    返回空列表表示没找到任何行（窗口关掉了、或者被别的东西盖在这个位置）。

    :param window: :class:`autobot.ui.UiWindow`（由 :class:`~autobot.ui.WindowFinder` 定位）。
    :param icon_strip: 图标列在窗口内的横向范围 ``(左, 右)``。
    :param start_hint: 从窗口顶部往下多少像素开始找 —— 跳过标题栏和列头。
    :param pitch_tolerance: 行距容差。间隔偏离超过这个比例就认为列表到头了。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    crop = image[window.y:window.bottom, window.x:window.right]
    if crop.size == 0:
        return []

    left, right = icon_strip
    strip = crop[:, max(0, left):min(crop.shape[1], right)]

    # 认行的顺序（从最稳到最不稳）：
    #   ① **绿色行分隔线** —— 颜色特征，选中高亮糊不掉它
    #   ② 亮度上的行分隔线 —— 没选中时很好用，选中就糊了
    #   ③ 图标块 —— 最老的办法，表头/面板边缘容易跟图标粘成一块
    by_color = _rows_from_green(crop, window, tolerance_ratio=pitch_tolerance)
    if by_color:
        return by_color

    by_line = _rows_from_separators(
        strip, window, start_hint=start_hint, pitch_tolerance=pitch_tolerance
    )
    if by_line:
        return by_line

    blocks = _icon_blocks(strip, start=max(0, start_hint))
    if not blocks:
        return []

    centers = [(a + b) // 2 for a, b in blocks]
    if len(centers) < 2:
        # 只有一行：没法推行距，按块高给一个
        a, b = blocks[0]
        return [ScanRow(0, window.y + a - 3, window.y + b + 4,
                        window.x + 2, window.right - 2)]

    gaps = [centers[i] - centers[i - 1] for i in range(1, len(centers))]
    pitch = int(np.median(gaps))
    if pitch <= 0:
        return []

    # 从第一个图标起按行距往下走，间隔一不对就停（挡住底部那栏）
    kept: list[tuple[int, int]] = [blocks[0]]
    expected = centers[0]
    limit = max(1.0, pitch * pitch_tolerance)
    for (a, b), c in zip(blocks[1:], centers[1:]):
        expected += pitch
        if abs(c - expected) > limit:
            break
        kept.append((a, b))

    # 行的几何：首行顶 = 第一个图标块的顶，之后每行**恰好一个行距高**。
    # 不用各块的实测高度 —— 块高会随图标形状变（菱形 13px、圆点可能 11px），
    # 按块高算会让行框大小不一、还会互相重叠 1px。
    first_top = window.y + kept[0][0]
    rows: list[ScanRow] = []
    for i in range(len(kept)):
        top = first_top + i * pitch
        if top + pitch > window.bottom:
            break
        rows.append(ScanRow(
            index=i,
            top=top,
            bottom=top + pitch,
            x1=window.x + 2,
            x2=window.right - 2,
        ))
    return rows


def annotate_rows(frame: FrameView | np.ndarray, rows: list[ScanRow]) -> np.ndarray:
    """把行框画到画面上，用于核对。返回新数组（不改原图）。"""
    image = frame.image if isinstance(frame, FrameView) else frame
    out = np.array(image, copy=True)
    for row in rows:
        cv2.rectangle(out, (row.x1, row.top), (row.x2, row.bottom), (0, 220, 0), 1)
        cv2.putText(out, str(row.index), (row.x2 + 4, row.top + 14),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 255), 1, cv2.LINE_AA)
    return out


def read_scrollbar(
    frame: FrameView | np.ndarray,
    window: UiWindow,
    rows: list[ScanRow],
    *,
    column_inset: tuple[int, int] = SCROLLBAR_INSET,
) -> ScrollState | None:
    """读列表右侧的滚动条，判断"还有多少没看到"。

    :param rows: 已切出的行 —— 用它们的上下界当**轨道**的范围。
    :param column_inset: 滚动条相对窗口右边界的横向位置 ``(左, 右)``。

    .. important::
       这是判断"列表到底见底没有"的**唯一可靠依据**。

       光靠"滚动后行有没有变"不可靠：滚一格可能只移动几行，
       内容看着像没变；而滚动条滑块的位置和长度是**几何量**，一目了然。

       滑块长度 / 轨道长度 ≈ 可见行数 / 总行数 ——
       实测探针扫描器一屏 14 行、滑块只占轨道 36%，也就是**总共约 39 行**。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    if not rows:
        return None
    x0 = window.right - column_inset[0]
    x1 = window.right - column_inset[1]
    if not (0 <= x0 < x1 <= image.shape[1]):
        return None
    col = cv2.cvtColor(image[:, x0:x1], cv2.COLOR_BGR2GRAY).max(axis=1)

    track_top = rows[0].top
    track_bottom = rows[-1].bottom
    if track_bottom <= track_top:
        return None
    seg = col[track_top:track_bottom].astype(np.int16)
    if seg.size == 0:
        return None

    # 轨道底色是暗的、滑块是亮的，是**两级信号**，取中点当阈值就够了。
    # 别用 cv2.threshold 的 OTSU —— 它要求二维图像，喂一维数组会算错阈值
    # （实测阈值算成 27，本该 ~56，于是只认出 1 个像素）。
    lo, hi = int(seg.min()), int(seg.max())
    if hi - lo < 15:
        return None            # 整列几乎没变化，没有滚动条
    mid = lo + (hi - lo) / 2
    ys = np.where(seg > mid)[0]
    if ys.size == 0:
        return None
    thumb_top = track_top + int(ys.min())
    thumb_bottom = track_top + int(ys.max()) + 1
    return ScrollState(
        thumb_top=thumb_top,
        thumb_bottom=thumb_bottom,
        track_top=track_top,
        track_bottom=track_bottom,
    )


def pick_rows(
    rows: list[ScanRow],
    *,
    which: str = "top",
    count: int = 1,
    top_n: int = 5,
    rng: random.Random | None = None,
) -> list[ScanRow]:
    """从行列表里挑出要刷的那些。

    :param which:

       ``"top"``         最上面 count 行
       ``"bottom"``      最下面 count 行
       ``"random"``      全列表随机 count 行
       ``"random_top_n"`` 前 top_n 行里随机 count 行
       ``"all"``         全部（按原顺序）—— 想自己再筛的话用这个

    :param top_n: 只对 ``"random_top_n"`` 有意义。
    :param rng: 随机源，传一个固定种子的可复现。

    .. warning::
       **别假设行的顺序有意义。** 实测（本机 S-KSWL，14 行）距离依次是
       ``72, 51, 82, 90, 18, 57, 96, 92, 33, 20, 33, 38, 78, 47`` ——
       完全没排序，看着更像"扫描完成的先后"。

       想要"最近的优先"，得**先在游戏里点一下「距离」列头排序**，
       或者按 :attr:`ScanRow` 自己实现排序（但那需要先把距离读出来）。

       ``"random_top_n"`` 是给**拟人化**用的：总挑第一行最容易被看出是脚本。
    """
    if not rows:
        return []
    if which == "all":
        return list(rows)
    n = max(1, min(count, len(rows)))
    if which == "top":
        return rows[:n]
    if which == "bottom":
        return rows[-n:]
    if which == "random":
        return (rng or random).sample(rows, n)
    if which == "random_top_n":
        pool = rows[: max(n, min(top_n, len(rows)))]
        return (rng or random).sample(pool, min(n, len(pool)))
    raise ValueError(
        f"未知的挑选方式 {which!r}，可选 top / bottom / random / random_top_n"
    )
