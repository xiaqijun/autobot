"""游戏内 UI 窗口的定位与识别。

为什么需要它
============
EVE 的游戏内窗口（探针扫描器、总览、本地聊天……）**可以随便拖动**，
所以它们的画面位置不是常量，必须在运行时找。

怎么找：锚点
============
每个 EVE 窗口的标题栏右上角都有一组窗口按钮（``⋮ ▢ — ✕``）。
它**与客户端语言无关**，而且紧贴窗口右边界 —— 找到它就等于定位了窗口。

    窗口右上角 ─┐
              ┌─┴──────────────┐
              │  探针扫描器   ⋮ ▢ — ✕ │   ← 锚点在这一带
              ├────────────────┤
              │  扫描结果       │
              │  ...            │
              └────────────────┘

锚点**不需要手工裁**：只要给一次窗口矩形，:func:`derive_anchor` 会从右上角
自动裁出来。窗口挪了位置也能找到，因为它记的是"锚点相对窗口的偏移"。

踩过的坑
========
第一版把锚点裁成了"标题栏亮条 + 按钮"，结果匹配出 12 个假阳性、分数全在 0.85+、
y 坐标全是 26。原因是**模板里含有一条长直边** —— 均匀亮条在横向滑动时处处高相关，
匹配到的是那条边本身。

> **模板里绝不能包含长直边。** 要裁得紧、只保留有结构的部分。
> 现在这个锚点（94x26）灰度标准差 50.1，自身匹配 1.000、次佳 0.44，区分度足够。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .vision import FrameView, Matcher, Match

__all__ = [
    "UiWindow",
    "WindowFinder",
    "ButtonCluster",
    "derive_anchor",
    "find_window_buttons",
    "anchor_from_cluster",
    "DEFAULT_ANCHOR_INSET",
    "DEFAULT_CLUSTER_MARGIN",
    "DEFAULT_CLUSTER_TO_WINDOW",
]

DEFAULT_ANCHOR_INSET: tuple[int, int, int, int] = (97, 5, 3, 31)
"""默认锚点相对窗口**右上角**的内缩量 ``(左, 上, 右, 下)``。

含义：锚点左边界在窗口右边界往左 97px 处、上边界在窗口上边界往下 5px 处，
锚点右边界在窗口右边界往左 3px 处、下边界在窗口上边界往下 31px 处。

用"相对右上角的内缩"而不是"相对左上角的偏移"，是因为按钮组**贴在右边界上**，
窗口改宽度时内缩量不变 —— 这样换分辨率/改窗口大小都不用重新标定。

取值来自实测：窗口 (239,29)-(793,430) 时锚点落在 (696,36)-(790,62)。
"""


@dataclass(frozen=True)
class UiWindow:
    """一个定位到的游戏内窗口。坐标是**画面坐标**。

    换算成屏幕坐标（喂给硬件鼠标前必须做）::

        sx, sy = client.to_screen(win.x, win.y)
    """

    name: str
    x: int
    y: int
    w: int
    h: int
    score: float
    anchor_x: int
    anchor_y: int

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.w, self.h

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def region(self) -> tuple[int, int, int, int]:
        """窗口的矩形，可直接当 :meth:`autobot.vision.Matcher.find` 的 ``region``。

        ``region`` 是 ``(x1, y1, x2, y2)``，而 :attr:`rect` 是 ``(x, y, w, h)`` ——
        两者容易搞混，所以单独给一个方法。
        """
        return self.x, self.y, self.right, self.bottom

    def inner(self, inset: int) -> tuple[int, int, int, int]:
        """内缩一圈的区域，用来避开窗口边框。"""
        return self.x + inset, self.y + inset, self.right - inset, self.bottom - inset

    def __repr__(self) -> str:
        return (f"UiWindow({self.name!r}, ({self.x},{self.y}) {self.w}x{self.h}, "
                f"score={self.score:.3f})")


@dataclass
class _Profile:
    """一个窗口的识别档案：锚点图 + 它相对窗口**右上角**的位置。

    为什么相对右上角而不是左上角：锚点（窗口按钮组）贴在**右边界**上，
    这样记的话窗口改宽度时**右边界仍然是准的**；
    相对左上角记的话，改宽度会让左边界和右边界一起错。

    （只靠一个锚点无法感知宽度变化 —— 它只定位右上角。
    想要改宽度也不用重标，得在左下角再加一个锚点；实际使用中
    EVE 窗口尺寸基本固定，所以没做。）
    """

    name: str
    anchor: np.ndarray
    right_inset: int               # 窗口右边界 − 锚点右边界
    top_inset: int                 # 锚点上边界 − 窗口上边界
    size: tuple[int, int]          # 窗口宽高（取自标定）
    threshold: float = 0.75

    def to_window(self, hit: Match) -> UiWindow:
        right = hit.x + hit.w + self.right_inset
        top = hit.y - self.top_inset
        return UiWindow(
            name=self.name,
            x=right - self.size[0],
            y=top,
            w=self.size[0],
            h=self.size[1],
            score=hit.score,
            anchor_x=hit.x,
            anchor_y=hit.y,
        )


def derive_anchor(
    frame: FrameView | np.ndarray,
    window_rect: tuple[int, int, int, int],
    *,
    inset: tuple[int, int, int, int] = DEFAULT_ANCHOR_INSET,
) -> np.ndarray:
    """从窗口矩形自动裁出锚点（默认取右上角的窗口按钮组）。

    :param window_rect: ``(x, y, w, h)``，画面坐标。
    :param inset: 相对**右上角**的内缩量 ``(左, 上, 右, 下)``，
        默认 :data:`DEFAULT_ANCHOR_INSET`。

    .. note::
       裁出来的锚点**不含窗口边框**（右边界只往里缩 3px），
       也不含标题栏上方那条亮边 —— 长直边会让模板失去区分度。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    wx, wy, ww, _wh = window_rect
    left_off, top_off, right_off, bottom_off = inset
    x1 = wx + ww - left_off
    y1 = wy + top_off
    x2 = wx + ww - right_off
    y2 = wy + bottom_off
    h, w = image.shape[:2]
    if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
        raise ValueError(
            f"由窗口 {window_rect} 和内缩量 {inset} 推出的锚点区域 "
            f"({x1},{y1})-({x2},{y2}) 超出画面 {w}x{h}"
        )
    return np.array(image[y1:y2, x1:x2], copy=True)


# ---------------------------------------------------------------- 按钮组

BTN_BRIGHT = 140
"""判定"按钮像素"的灰度阈值。实测按钮在 140~255，标题栏底色在 18~25。"""

BTN_GAP_RANGE = (19, 32)
"""相邻按钮的**中心距**范围（像素）。

实测恒为 24~25px。下界放到 19 是为了容忍 UI 缩放（80% 时约 19.2），
上界 32 容忍 125%（30）。收这么紧是必要的：放到 16 会放进间距 17.3 的假阳性
（列表文字凑出来的"等距"图案）。
"""


@dataclass(frozen=True)
class ButtonCluster:
    """一组窗口按钮（``⋮ ▢ — ✕``）的位置。坐标是**画面坐标**。"""

    x: int
    y: int
    w: int
    h: int
    buttons: int
    spacing: float

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.w, self.h

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def __repr__(self) -> str:
        return (f"ButtonCluster(({self.x},{self.y}) {self.w}x{self.h}, "
                f"{self.buttons} 个按钮, 间距 {self.spacing:.1f})")


def find_window_buttons(
    frame: FrameView | np.ndarray,
    *,
    threshold: int = BTN_BRIGHT,
    min_buttons: int = 4,
    max_spacing_dev: float = 2.0,
    region: tuple[int, int, int, int] | None = None,
) -> list[ButtonCluster]:
    """自动找出画面里所有 EVE 窗口的标题栏按钮组。

    这个检测器**与客户端语言无关**，也不需要事先知道窗口在哪 ——
    它找的是"一排间距规则的小亮块"这个结构特征。

    实测要过三道关才准：

    · ``min_buttons=4`` —— EVE 窗口恒定是 ``⋮ ▢ — ✕`` 四个。
      放到 3 的话，列表里的文字会大量命中（实测有 26 个假阳性）。
    · **中心距**而不是边缘间隙 —— 四个按钮宽度不同（3/12/12/10），
      边缘间隙是 16/12/13 看着毫无规律，中心距才是恒定的 24。
    · **间距一致性** ``max_spacing_dev`` —— 真按钮的间距偏差在 0.5px 以内，
      文字凑出来的"等距"偏差大得多。

    ``⋮`` 是三个竖排的小点，会先合并成一个按钮再参与判断
    （不合并的话那 3 个点 x 相同，会把整串打断）。

    :param region: 只在这一块里找（``(x1, y1, x2, y2)``）。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    ox = oy = 0
    if region is not None:
        x1, y1, x2, y2 = region
        gray = gray[y1:y2, x1:x2]
        ox, oy = x1, y1
    if gray.size == 0:
        return []

    mask = (gray > threshold).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)

    # 先筛掉太大/太小的块：文字笔画和噪点都不要
    blobs: list[tuple[int, int, int, int]] = []
    for i in range(1, count):
        bx, by, bw, bh, area = (int(stats[i, k]) for k in range(5))
        if bw > 30 or bh > 30 or area < 2 or area > 400:
            continue
        blobs.append((bx, by, bw, bh))
    if not blobs:
        return []

    # 按 y 分行。**参照必须是每行的第一个块**，不能用"这一行当前的范围" ——
    # 用范围当参照会链式扩散：43 的块能一路把 757 的块也串进来
    # （实测这么写会产出高度 714 的"按钮行"）。
    blobs.sort(key=lambda b: (b[1] + b[3] / 2, b[0]))
    rows: list[list[tuple[int, int, int, int]]] = []
    for blob in blobs:
        cy = blob[1] + blob[3] / 2
        for row in rows:
            ref_cy = row[0][1] + row[0][3] / 2
            if abs(cy - ref_cy) <= 8:
                row.append(blob)
                break
        else:
            rows.append([blob])

    out: list[ButtonCluster] = []
    for row in rows:
        # 合并 x 范围重叠的块 —— ⋮ 是三个竖排的点，得当成一个按钮
        row.sort(key=lambda b: b[0])
        merged: list[list[int]] = []
        for bx, by, bw, bh in row:
            if merged and bx <= merged[-1][0] + merged[-1][2] + 4:
                m = merged[-1]
                m[2] = max(m[0] + m[2], bx + bw) - m[0]
                m[3] = max(m[1] + m[3], by + bh) - m[1]
                m[1] = min(m[1], by)
            else:
                merged.append([bx, by, bw, bh])
        if len(merged) < min_buttons:
            continue

        # 在合并后的按钮里找"间距规则"的最长连续段。
        # **用中心距而不是边缘间隙** —— 四个按钮宽度不同（3/12/12/10），
        # 边缘间隙会变成 16/12/13，看着毫无规律；而中心距恒为 24。
        def centre(i: int) -> float:
            return merged[i][0] + merged[i][2] / 2

        best: list[int] = [0]
        run: list[int] = [0]
        for i in range(1, len(merged)):
            gap = centre(i) - centre(i - 1)
            if BTN_GAP_RANGE[0] <= gap <= BTN_GAP_RANGE[1]:
                run.append(i)
            else:
                if len(run) > len(best):
                    best = run
                run = [i]
        if len(run) > len(best):
            best = run
        if len(best) < min_buttons:
            continue

        gaps = [centre(best[i]) - centre(best[i - 1]) for i in range(1, len(best))]
        mean_gap = sum(gaps) / len(gaps)
        dev = max(abs(g - mean_gap) for g in gaps)
        if dev > max_spacing_dev:
            continue  # 间距不规整，是文字凑出来的

        picked = [merged[i] for i in best]
        x0 = min(b[0] for b in picked)
        y0 = min(b[1] for b in picked)
        x1 = max(b[0] + b[2] for b in picked)
        y1 = max(b[1] + b[3] for b in picked)
        out.append(ButtonCluster(
            x=x0 + ox, y=y0 + oy, w=x1 - x0, h=y1 - y0,
            buttons=len(picked), spacing=mean_gap,
        ))
    out.sort(key=lambda c: (-c.buttons, c.spacing))
    return out


DEFAULT_CLUSTER_MARGIN: tuple[int, int, int, int] = (6, 7, 8, 6)
"""锚点相对按钮组的外扩量 ``(左, 上, 右, 下)``。

不能只框住按钮本身 —— 要留一点余量，否则窗口位置差一两个像素就会切掉按钮的边缘。
"""

DEFAULT_CLUSTER_TO_WINDOW: tuple[int, int] = (11, 12)
"""按钮组到窗口边界的距离 ``(右间距, 上间距)``。

实测：按钮组最右 782 时窗口右边界 793（差 11）；按钮组最上 43 时窗口上边界 31（差 12）。
"""


def anchor_from_cluster(
    frame: FrameView | np.ndarray,
    cluster: ButtonCluster,
    *,
    margin: tuple[int, int, int, int] = DEFAULT_CLUSTER_MARGIN,
) -> np.ndarray:
    """从检测到的按钮组裁出锚点。"""
    image = frame.image if isinstance(frame, FrameView) else frame
    h, w = image.shape[:2]
    ml, mt, mr, mb = margin
    x1, y1 = cluster.x - ml, cluster.y - mt
    x2, y2 = cluster.right + mr, cluster.bottom + mb
    if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
        raise ValueError(
            f"由按钮组 {cluster.rect} 和余量 {margin} 推出的锚点 "
            f"({x1},{y1})-({x2},{y2}) 超出画面 {w}x{h}"
        )
    return np.array(image[y1:y2, x1:x2], copy=True)


class WindowFinder:
    """按锚点模板在画面里定位游戏内窗口。

    用法::

        finder = WindowFinder()
        finder.add_from_rect("scanner", frame, (239, 29, 554, 401))
        finder.save("ui_profiles")

        # 之后
        finder = WindowFinder.load("ui_profiles")
        for win in finder.find(frame, "scanner", coarse=4):
            print(win.rect, win.score)
    """

    def __init__(
        self,
        *,
        scales: tuple[float, ...] = (1.0,),
        canny: tuple[int, int] = (60, 160),
        mode: str = "gray",
    ) -> None:
        self._profiles: dict[str, _Profile] = {}
        # 锚点很小（94x26），多尺度没意义；而且窗口一挪动，多尺度只会带来假阳性
        self._matcher = Matcher(scales=scales, canny=canny, mode=mode)

    # ---- 建档 ----

    def add(
        self,
        name: str,
        anchor: np.ndarray,
        *,
        right_inset: int,
        top_inset: int,
        size: tuple[int, int],
        threshold: float = 0.75,
    ) -> None:
        """直接登记锚点。

        :param right_inset: 窗口右边界 − 锚点右边界。
        :param top_inset: 锚点上边界 − 窗口上边界。
        :param size: 窗口宽高（标定值）。
        """
        self._profiles[name] = _Profile(
            name=name,
            anchor=np.array(anchor, copy=True),
            right_inset=int(right_inset),
            top_inset=int(top_inset),
            size=(int(size[0]), int(size[1])),
            threshold=float(threshold),
        )
        self._matcher.add(name, self._profiles[name].anchor)

    def add_from_rect(
        self,
        name: str,
        frame: FrameView | np.ndarray,
        window_rect: tuple[int, int, int, int],
        *,
        inset: tuple[int, int, int, int] = DEFAULT_ANCHOR_INSET,
        threshold: float = 0.75,
    ) -> np.ndarray:
        """给一次窗口矩形就能建档 —— 锚点自动裁、内外缩量自动算。

        **通常只需要调这一个方法。**
        """
        anchor = derive_anchor(frame, window_rect, inset=inset)
        wx, wy, ww, wh = window_rect
        left_off, top_off, right_off, _bottom_off = inset
        # 锚点左边界在"窗口右边界往左 left_off"，所以锚点右边界在窗口右边界往左 right_off
        self.add(
            name, anchor,
            right_inset=right_off,
            top_inset=top_off,
            size=(ww, wh),
            threshold=threshold,
        )
        return anchor

    def add_from_cluster(
        self,
        name: str,
        frame: FrameView | np.ndarray,
        cluster: ButtonCluster,
        *,
        size: tuple[int, int],
        margin: tuple[int, int, int, int] = DEFAULT_CLUSTER_MARGIN,
        gap: tuple[int, int] = DEFAULT_CLUSTER_TO_WINDOW,
        threshold: float = 0.75,
    ) -> np.ndarray:
        """用一个**自动检测到的按钮组**建档 —— **不需要事先知道窗口在哪**。

        这是最省事的标定方式：``find_window_buttons`` 找到按钮组，
        锚点和窗口位置都从它推出来。窗口被拖到哪都行。

        :param size: 窗口宽高。一个锚点只能定位右上角，**感知不到窗口尺寸**，
            所以尺寸必须由调用方给（实测探针扫描器约 446x424，
            随列表行数变化）。
        """
        image = frame.image if isinstance(frame, FrameView) else frame
        ml, mt, mr, mb = margin
        anchor = anchor_from_cluster(image, cluster, margin=margin)
        # 窗口右边界 = 按钮组右侧 + gap[0]；锚点右边界 = 按钮组右侧 + mr
        self.add(
            name, anchor,
            right_inset=gap[0] - mr,
            top_inset=gap[1] - mt,
            size=size,
            threshold=threshold,
        )
        return anchor

    # ---- 查找 ----

    def names(self) -> list[str]:
        return sorted(self._profiles)

    def find(
        self,
        frame: FrameView | np.ndarray,
        name: str | None = None,
        *,
        region: tuple[int, int, int, int] | None = None,
        threshold: float | None = None,
        coarse: int = 4,
        max_results: int = 8,
    ) -> list[UiWindow]:
        """在画面里找窗口。``name`` 为 ``None`` 时按名字顺序找全部。

        返回**按分数降序**。``coarse`` 默认 4（实测 12 倍加速、0 精度损失）。
        """
        view = frame if isinstance(frame, FrameView) else FrameView(frame)
        targets = [name] if name is not None else self.names()
        out: list[UiWindow] = []
        for key in targets:
            prof = self._profiles.get(key)
            if prof is None:
                raise KeyError(f"没有名为 {key!r} 的档案，已有: {self.names()}")
            hits = self._matcher.find(
                view, key,
                threshold=threshold if threshold is not None else prof.threshold,
                region=region, coarse=coarse, max_results=max_results,
            )
            out.extend(prof.to_window(h) for h in hits)
        out.sort(key=lambda w: -w.score)
        return out

    def find_best(
        self,
        frame: FrameView | np.ndarray,
        name: str | None = None,
        **kw,
    ) -> UiWindow | None:
        hits = self.find(frame, name, max_results=1, **kw)
        return hits[0] if hits else None

    # ---- 存取 ----

    def save(self, directory: str | Path) -> Path:
        """把档案存盘（锚点存 PNG，几何存 JSON）。

        .. note::
           用 ``imencode`` + ``tofile`` 写图，避开 ``cv2.imwrite``
           在**中文路径**下静默失败。
        """
        out = Path(directory)
        out.mkdir(parents=True, exist_ok=True)
        meta: dict[str, dict] = {}
        for key, prof in self._profiles.items():
            img_name = f"{key}_anchor.png"
            ok, buf = cv2.imencode(".png", prof.anchor)
            if not ok:
                raise ValueError(f"锚点编码失败: {key}")
            buf.tofile(str(out / img_name))
            meta[key] = {
                "anchor": img_name,
                "right_inset": prof.right_inset,
                "top_inset": prof.top_inset,
                "size": list(prof.size),
                "threshold": prof.threshold,
            }
        (out / "ui_profiles.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return out

    @classmethod
    def load(cls, directory: str | Path, **kw) -> "WindowFinder":
        """从目录读回档案。"""
        src = Path(directory)
        meta_path = src / "ui_profiles.json"
        if not meta_path.is_file():
            raise FileNotFoundError(f"{meta_path} 不存在")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        finder = cls(**kw)
        for key, item in meta.items():
            raw = np.fromfile(str(src / item["anchor"]), dtype=np.uint8)
            anchor = cv2.imdecode(raw, cv2.IMREAD_COLOR)
            if anchor is None:
                raise ValueError(f"读不出锚点图: {src / item['anchor']}")
            finder.add(
                key, anchor,
                right_inset=item["right_inset"],
                top_inset=item["top_inset"],
                size=tuple(item["size"]),
                threshold=item.get("threshold", 0.75),
            )
        return finder

    def describe(self) -> str:
        lines = []
        for key in self.names():
            p = self._profiles[key]
            lines.append(f"  {key:<14} 锚点 {p.anchor.shape[1]}x{p.anchor.shape[0]}  "
                         f"右内缩 {p.right_inset} 上内缩 {p.top_inset}  "
                         f"窗口 {p.size[0]}x{p.size[1]}  阈值 {p.threshold}")
        return "\n".join(lines) if lines else "  （空）"
