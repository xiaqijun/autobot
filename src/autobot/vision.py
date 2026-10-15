"""模板匹配与图像识别。

**色序约定：本模块所有的画面输入一律是 BGR。**
WGC 和 dxcam 都交付 BGR，一路上不要把它当 RGB —— 灰度公式和 HSV 阈值都依赖色序，
搞反了不会报错，只会"识别率莫名很低"。

三种匹配模式 —— **默认是 gray，不是 edge**
==========================================
========  ============  ================================
mode      比较什么       特点
========  ============  ================================
**gray**  **灰度**      **默认。实测最稳，也是最快的档位之一**
edge      Canny 边缘    丢信息多，反而更脆（见下）
color     原始 BGR      要求像素级一致，色偏下会崩，且慢一倍
========  ============  ================================

为什么不用 edge（这条与直觉相反，是被**实测推翻**的）
------------------------------------------------------
``EVE Toools`` 用的是 Canny 边缘匹配，思路是"比结构而不是比像素，
所以对颜色/亮度变化免疫"。听起来对，但实测在 6 个模板上并不成立：

=================  =======  =======  =======
干扰                edge     gray     color
=================  =======  =======  =======
原样                0.994    1.000    1.000
亮度 +40            0.989    1.000    1.000
**亮度 −40**        **漏 1/3**  0.970    0.945
对比度 ×1.5          0.906    0.991    0.991
色相 +15°           0.950    0.998    0.987
**色相 +40°**        0.925    **0.998**  0.942
饱和度 ×1.6          0.956    0.999    0.998
高斯噪声 σ=12        0.840    0.990    0.980
-----------------  -------  -------  -------
**平均（8 项全中者）**  **0.937**  **0.993**  0.980
=================  =======  =======  =======

原因有三条：

1. **``TM_CCOEFF_NORMED`` 本身就减均值、除标准差** —— 整体亮度偏移和
   线性对比度变化在数学上就被消掉了（看表里"亮度 +40"三项都是满分）。
   所以 edge 宣称的"抗亮度变化"优势，gray 天然就有。
2. **灰度化已经丢掉了色相** —— ``BGR2GRAY`` 是加权和，色相旋转对它的影响很小。
   所以 edge 宣称的"抗色偏"优势同样不成立（实测色相 +40° 时 gray 0.998、edge 0.925）。
3. **Canny 只保留梯度峰值，丢掉大量信息**，而它的阈值是**固定的**
   （默认 60/160）—— 画面一变化，通过阈值的像素集合就变了，
   分数随之大幅波动（噪声下 0.840 vs gray 0.990）。

edge 唯一还占优的地方是**假阳性余量**（+0.928 vs +0.885），
但两者的真目标分数都在 0.99 以上、假阳性地板都在 0.12 以下，
这点差距在实际使用中无关紧要。

**结论：edge 模式仍然保留（某些特殊场景可能有用），但不作为默认。**

阈值参考（实测）
----------------
把真目标排除在搜索区外测"假阳性地板"：

========  ==========  ==========  ========
模式      假阳性地板   真目标       余量
========  ==========  ==========  ========
edge      0.046~0.095  0.994~0.996  +0.898
gray      0.100~0.124  **1.000**    +0.876
color     0.084~0.119  1.000        +0.881
========  ==========  ==========  ========

地板只有 0.12，真目标在 0.99 —— **默认阈值 0.72 有约 6 倍余量**，很安全。
如果遇到漏检，可以放心下调到 0.6；要误匹配得先掉到 0.12 附近。

比它强在哪
==========
``EVE Toools`` 每次匹配都重新对模板做一遍 Canny（每个尺度一次），
而模板是不变的 —— 边缘图也不会变。本模块：

  · **模板预计算**：各尺度的灰度/边缘图在加载时算好，之后零开销
  · **帧缓存**：同一帧往往要拿好几个模板去比，灰度和边缘只算一次
  · **粗到细检索**：先在 1/N 尺度上粗筛出候选，再回全分辨率精修
    （实测把感知链路从 34ms 压到 0.5ms，主要靠降采样 + 缓存）
  · **区域限定**：只在关心的矩形里搜，成本按面积平方下降

坐标说明
========
:class:`Match` 的坐标是**画面坐标**（相对抓到的图）。
喂给硬件鼠标前必须经过 :meth:`autobot.window.EveClient.to_screen` 换算成屏幕坐标::

    hit = matcher.find_best(frame, "overview_item.png", region=(800, 300, 1400, 900))
    if hit:
        sx, sy = client.to_screen(*hit.center)
"""

from __future__ import annotations

import cv2
import numpy as np

__all__ = [
    "Match",
    "MatchMode",
    "FrameView",
    "Template",
    "Matcher",
    "COLOR_PRESETS",
    "non_max_suppress",
    "find_blobs_by_hsv",
    "find_blobs_by_bgr",
    "count_color_ratio",
]

MatchMode = str  # "edge" | "gray" | "color"

DEFAULT_SCALES: tuple[float, ...] = (0.98, 1.0, 1.02)
"""多尺度搜索的比例。

EVE 的 UI 在同一台机器上通常是固定缩放，单一尺度就够。留 ±2% 是为了容忍
窗口尺寸/DPI 的细微差异。代价是匹配耗时乘上尺度个数 ——
**如果不需要就直接传 ``scales=(1.0,)``。**
"""

DEFAULT_CANNY: tuple[int, int] = (60, 160)

DEFAULT_MODE: MatchMode = "gray"
"""默认匹配模式。

**是 ``gray`` 而不是 ``edge``** —— 这是实测推翻直觉的结果，完整数据见模块文档。
一句话：``TM_CCOEFF_NORMED`` 本身就消掉了整体亮度和对比度变化，灰度化又丢掉了色相，
所以 edge 宣称的"抗亮度/抗色偏"两个优势都不成立，而它**固定 Canny 阈值**
带来的信息损失是真的（噪声下 0.840 vs 0.990）。
"""

DEFAULT_THRESHOLD = 0.72
"""默认置信度阈值。低于它的结果一律丢掉。

实测（把真目标排除在搜索区外）**假阳性地板只有 0.12**，而真目标在 0.99 ——
0.72 有约 6 倍余量。调低会引入误匹配，调高会漏检；
**漏检比误匹配安全**（误点一下的代价远大于多点一下），所以宁可偏高。
真遇到漏检，可以放心下调到 0.6。
"""

_VALID_MODES = ("edge", "gray", "color")

_MIN_TEMPLATE = 3
"""模板的最小边长。再小就不构成有意义的图案，匹配结果纯属噪声。"""


# ---------------------------------------------------------------- 结果


class Match:
    """一次匹配的命中。坐标是**画面坐标**。"""

    __slots__ = ("name", "x", "y", "w", "h", "score")

    def __init__(self, name: str, x: int, y: int, w: int, h: int, score: float) -> None:
        self.name = name
        self.x = int(x)
        self.y = int(y)
        self.w = int(w)
        self.h = int(h)
        self.score = float(score)

    @property
    def center(self) -> tuple[int, int]:
        """中心点 —— **点击时用这个**，不要用左上角。"""
        return self.x + self.w // 2, self.y + self.h // 2

    @property
    def rect(self) -> tuple[int, int, int, int]:
        """``(x, y, w, h)``。"""
        return self.x, self.y, self.w, self.h

    def shifted(self, dx: int, dy: int) -> "Match":
        """平移坐标（用于把子区域的命中换算回整幅画面）。"""
        return Match(self.name, self.x + dx, self.y + dy, self.w, self.h, self.score)

    def __repr__(self) -> str:
        return (f"Match({self.name!r}, {self.x},{self.y} {self.w}x{self.h}, "
                f"score={self.score:.3f})")

    def __lt__(self, other: "Match") -> bool:
        """按分数降序排序（配合 sorted 用）。"""
        return self.score > other.score


def non_max_suppress(hits: list[Match], *, min_gap_ratio: float = 0.5) -> list[Match]:
    """抑制重叠的命中，保留分数最高的那些。

    模板匹配在真目标周围会连成一片高分，不做抑制就会把同一个按钮报成十几个命中。

    :param min_gap_ratio: 两个命中的中心相距小于 ``min(w,h) * 这个比例``
        就认为是同一个目标。默认 0.5。
    """
    kept: list[Match] = []
    for hit in sorted(hits, key=lambda m: -m.score):
        gap = max(1, int(min(hit.w, hit.h) * min_gap_ratio))
        far_enough = all(
            abs(hit.x - k.x) > gap or abs(hit.y - k.y) > gap for k in kept
        )
        if far_enough:
            kept.append(hit)
    return kept


# ---------------------------------------------------------------- 画面


class FrameView:
    """一帧画面 + **惰性计算并缓存**的灰度图 / 边缘图 / 各降采样级别。

    :param image: **BGR** 画面，``(H, W, 3)``。也接受 ``(H, W, 4)``（取前 3 通道）
        或单通道（当作灰度复制成 3 通道）。

    为什么要缓存：同一帧通常要拿好几个模板去比。灰度化和 Canny 都是全图操作，
    重算一次几十毫秒。实测把感知链路从 34ms 压到 0.5ms，主要就靠缓存 + 降采样。
    """

    __slots__ = ("image", "_canny", "_cache")

    def __init__(self, image: np.ndarray, *, canny: tuple[int, int] = DEFAULT_CANNY) -> None:
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        elif image.ndim != 3:
            raise ValueError(f"画面维度不对: {image.shape}")
        elif image.shape[2] == 4:
            image = image[:, :, :3]
        elif image.shape[2] != 3:
            raise ValueError(f"不支持 {image.shape[2]} 个通道")
        self.image = image
        self._canny = canny
        self._cache: dict[tuple[str, int], np.ndarray] = {}

    @classmethod
    def from_screengrab(cls, grabber, **kw) -> "FrameView | None":
        """从 :class:`autobot.screengrab.WindowGrabber` 取最新一帧。

        拿不到帧（窗口最小化等）时返回 ``None``。
        """
        frame = grabber.latest()
        return None if frame is None else cls(frame, **kw)

    @property
    def size(self) -> tuple[int, int]:
        """``(宽, 高)``。"""
        h, w = self.image.shape[:2]
        return w, h

    @property
    def gray(self) -> np.ndarray:
        got = self._cache.get(("gray", 1))
        if got is None:
            got = cv2.cvtColor(self.image, cv2.COLOR_BGR2GRAY)
            self._cache[("gray", 1)] = got
        return got

    @property
    def edges(self) -> np.ndarray:
        got = self._cache.get(("edge", 1))
        if got is None:
            got = cv2.Canny(self.gray, *self._canny)
            self._cache[("edge", 1)] = got
        return got

    def level(self, mode: MatchMode, coarse: int = 1) -> np.ndarray:
        """取"某种模式 + 某个降采样级别"的图，带缓存。

        ``edge`` 模式下降采样时是**先缩灰度再算 Canny**，而不是把 Canny 结果缩小 ——
        后者会把细边缘整条抹掉。
        """
        if mode not in _VALID_MODES:
            raise ValueError(f"未知模式 {mode!r}，可选 {_VALID_MODES}")
        key = (mode, coarse)
        got = self._cache.get(key)
        if got is not None:
            return got
        if coarse <= 1:
            got = self.image if mode == "color" else (self.gray if mode == "gray" else self.edges)
        else:
            base = self.gray if mode in ("gray", "edge") else self.image
            small = _downscale(base, coarse)
            if mode == "edge":
                # 分辨率降了，梯度幅值也同比变小，阈值要跟着降，否则边缘全被滤掉
                low, high = (max(1, v // coarse) for v in self._canny)
                small = cv2.Canny(small, low, high)
            got = small
        self._cache[key] = got
        return got

    def crop(self, region: tuple[int, int, int, int] | None) -> "FrameView":
        """取子区域，返回新的 :class:`FrameView`（区域外的缓存不共享）。

        :param region: ``(x1, y1, x2, y2)``，画面坐标。

        .. warning::
           **区域必须完整落在画面内，否则直接报错 —— 不做静默裁剪。**
           Python 切片会把越界部分悄悄吃掉，那会让后续所有坐标在一个
           无声无息的前提下偏移。这类"静默错位"本模块已经踩过一次
           （见 ``docs/tech-stack.md`` §3 的画面原点，7 像素偏移不报错）。
           需要"尽量取"的调用方请自己先 clamp。
        """
        if region is None:
            return self
        x1, y1, x2, y2 = region
        w, h = self.size
        if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
            raise ValueError(
                f"区域 {tuple(region)} 不在画面 {w}x{h} 内 —— "
                f"要求 0 <= x1 < x2 <= {w} 且 0 <= y1 < y2 <= {h}"
            )
        return FrameView(self.image[y1:y2, x1:x2], canny=self._canny)


def _downscale(img: np.ndarray, factor: int) -> np.ndarray:
    h, w = img.shape[:2]
    return cv2.resize(
        img,
        (max(1, w // factor), max(1, h // factor)),
        interpolation=cv2.INTER_AREA,
    )


# ---------------------------------------------------------------- 模板


class Template:
    """一个模板图 + **预计算**好的各尺度图像。

    预计算是关键：模板不变，缩放后的图和边缘图也不会变。
    参考实现每次匹配都重算一遍，白白浪费掉大部分时间。
    """

    __slots__ = ("name", "original", "scales", "_canny", "_variants", "_coarse")

    def __init__(
        self,
        name: str,
        image: np.ndarray,
        *,
        scales: tuple[float, ...] = DEFAULT_SCALES,
        canny: tuple[int, int] = DEFAULT_CANNY,
    ) -> None:
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        elif image.ndim == 3 and image.shape[2] == 4:
            image = image[:, :, :3]
        if image.ndim != 3 or image.shape[2] != 3:
            raise ValueError(f"模板图必须是 BGR 或灰度: {image.shape}")
        if image.shape[0] < _MIN_TEMPLATE or image.shape[1] < _MIN_TEMPLATE:
            raise ValueError(
                f"模板 {name!r} 只有 {image.shape[1]}x{image.shape[0]}，太小了 —— "
                f"至少 {_MIN_TEMPLATE}x{_MIN_TEMPLATE} 才有意义"
            )
        self.name = name
        self.original = image
        self.scales = tuple(scales)
        self._canny = canny
        self._variants: list[tuple[float, np.ndarray, np.ndarray, np.ndarray]] = []
        for scale in self.scales:
            if abs(scale - 1.0) < 1e-6:
                bgr, gray = image, cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                bgr = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                if bgr.shape[0] < _MIN_TEMPLATE or bgr.shape[1] < _MIN_TEMPLATE:
                    continue
                gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            self._variants.append((scale, bgr, gray, cv2.Canny(gray, *canny)))
        if not self._variants:
            raise ValueError(f"模板 {name!r} 在所有尺度下都太小，无法使用")
        self._coarse: dict[tuple[str, int], list[tuple[float, np.ndarray]]] = {}

    @property
    def size(self) -> tuple[int, int]:
        """1.0 尺度下的 ``(宽, 高)``。"""
        h, w = self.original.shape[:2]
        return w, h

    def variants(self, mode: MatchMode, coarse: int = 1) -> list[tuple[float, np.ndarray]]:
        """返回 ``[(scale, 该尺度该模式该降采样级别的图), ...]``。

        降采样同样遵循"先缩灰度再算 Canny"。
        """
        if coarse <= 1:
            index = {"color": 1, "gray": 2, "edge": 3}[mode]
            return [(v[0], v[index]) for v in self._variants]
        key = (mode, coarse)
        got = self._coarse.get(key)
        if got is not None:
            return got
        out: list[tuple[float, np.ndarray]] = []
        for scale, bgr, gray, _edges in self._variants:
            base = gray if mode in ("gray", "edge") else bgr
            small = _downscale(base, coarse)
            if min(small.shape[:2]) < 2:
                continue
            if mode == "edge":
                low, high = (max(1, v // coarse) for v in self._canny)
                small = cv2.Canny(small, low, high)
            out.append((scale, small))
        self._coarse[key] = out
        return out

    def __repr__(self) -> str:
        w, h = self.size
        return f"Template({self.name!r}, {w}x{h}, scales={self.scales})"


# ---------------------------------------------------------------- 匹配器


class Matcher:
    """按名字管理模板，并在画面上找它们。

    :param template_dir: 模板图片所在目录（``.png`` / ``.jpg`` 等，cv2 能读的格式）。
    :param scales: 多尺度搜索的比例。**不需要多尺度就传 ``(1.0,)``**，快好几倍。
    :param canny: Canny 的 ``(低阈值, 高阈值)``。
    :param threshold: 默认置信度阈值。
    :param mode: 默认匹配模式，见模块文档。**默认 ``gray``**。
    """

    def __init__(
        self,
        template_dir: str | None = None,
        *,
        scales: tuple[float, ...] = DEFAULT_SCALES,
        canny: tuple[int, int] = DEFAULT_CANNY,
        threshold: float = DEFAULT_THRESHOLD,
        mode: MatchMode = DEFAULT_MODE,
    ) -> None:
        self.template_dir = template_dir
        self.scales = tuple(scales)
        self.canny = canny
        self.threshold = threshold
        self.mode = mode
        self._templates: dict[str, Template] = {}

    # ---- 模板管理 ----

    def add(self, name: str, image: np.ndarray) -> Template:
        """直接用一个数组注册模板（不读磁盘）。"""
        tmpl = Template(name, image, scales=self.scales, canny=self.canny)
        self._templates[name] = tmpl
        return tmpl

    def load(self, name: str) -> Template:
        """按名字取模板，首次调用时从磁盘读并**预计算**各尺度。

        .. note::
           用 ``np.fromfile`` + ``cv2.imdecode`` 而不是 ``cv2.imread`` ——
           后者在 Windows 上遇到**中文路径**会静默返回 ``None``。
        """
        tmpl = self._templates.get(name)
        if tmpl is not None:
            return tmpl
        if self.template_dir is None:
            raise FileNotFoundError(f"没设模板目录，也没有内存模板 {name!r}")
        from pathlib import Path

        path = Path(self.template_dir) / name
        if not path.is_file():
            raise FileNotFoundError(path)
        raw = np.fromfile(str(path), dtype=np.uint8)
        image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"读不出模板图（格式不支持？）: {path}")
        return self.add(name, image)

    def names(self) -> list[str]:
        """已经注册（含已加载）的模板名。"""
        return sorted(self._templates)

    def save_template(
        self,
        frame: FrameView,
        region: tuple[int, int, int, int],
        name: str,
        *,
        directory: str | None = None,
    ) -> str:
        """从画面里裁一块存成模板文件 —— 建模板库用这个。

        比手截图可靠：区域坐标直接来自识别结果，不会因为窗口位置变了而截错。

        .. note::
           仍然用 ``imencode`` + ``tofile`` 写盘，避开中文路径问题
           （``cv2.imwrite`` 在 Windows 上遇到中文路径会静默失败）。
        """
        from pathlib import Path

        sub = frame.crop(region).image  # 区域校验交给 crop，越界会报错
        out_dir = Path(directory or self.template_dir or ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / name
        ok, buf = cv2.imencode(path.suffix or ".png", sub)
        if not ok:
            raise ValueError(f"编码失败: {path}")
        buf.tofile(str(path))
        self._templates.pop(name, None)  # 名字被复用了，丢掉旧缓存
        return str(path)

    # ---- 查找 ----

    def find(
        self,
        frame: FrameView,
        name: str | Template,
        *,
        threshold: float | None = None,
        region: tuple[int, int, int, int] | None = None,
        max_results: int = 4,
        coarse: int = 1,
        mode: MatchMode | None = None,
    ) -> list[Match]:
        """在画面（或其中一块区域）里找模板，返回**按分数降序**的命中。

        :param region: 只在 ``(x1, y1, x2, y2)`` 里搜。**这是最有效的提速手段** ——
            搜索范围减半，成本降到四分之一。
        :param max_results: 最多返回几个（已经过非极大值抑制）。
        :param coarse: 粗到细检索的降采样倍数，``1`` 表示关闭。
            ``4`` 表示先在 1/4 尺度上粗筛，再回全分辨率精修。
            命中坐标**始终是全分辨率的**，不受这个参数影响。
        """
        tmpl = name if isinstance(name, Template) else self.load(name)
        view = frame.crop(region)
        thr = self.threshold if threshold is None else threshold
        use_mode = mode or self.mode
        ox, oy = (region[0], region[1]) if region is not None else (0, 0)

        hits = _search(view, tmpl, use_mode, threshold=thr, max_results=max_results, coarse=coarse)
        return [h.shifted(ox, oy) for h in hits]

    def find_best(self, frame: FrameView, name: str | Template, **kw) -> Match | None:
        """只返回分数最高的那个命中，找不到返回 ``None``。"""
        hits = self.find(frame, name, max_results=1, **kw)
        return hits[0] if hits else None

    def find_any(
        self, frame: FrameView, names: list[str], **kw
    ) -> tuple[str, Match] | None:
        """按顺序试多个模板，返回**第一个**命中的 ``(模板名, 命中)``。

        适合"按钮有好几种外观"的场景：``find_any(frame, ["ok.png", "ok_alt.png"])``。
        """
        for name in names:
            hit = self.find_best(frame, name, **kw)
            if hit is not None:
                return name, hit
        return None


def _search(
    view: FrameView,
    tmpl: Template,
    mode: MatchMode,
    *,
    threshold: float,
    max_results: int,
    coarse: int,
) -> list[Match]:
    """核心检索：可选粗到细，返回非抑制后的命中。"""
    if coarse > 1:
        hits = _coarse_to_fine(view, tmpl, mode, threshold=threshold,
                              max_results=max_results, coarse=coarse)
        if hits:
            return hits
        # 粗筛没结果就退回全分辨率 —— 小目标可能在降采样时消失
    return _match_full(view, tmpl, mode, threshold=threshold, max_results=max_results)


def _match_full(
    view: FrameView,
    tmpl: Template,
    mode: MatchMode,
    *,
    threshold: float,
    max_results: int,
) -> list[Match]:
    """在每个尺度上做一次全分辨率匹配。"""
    search = view.level(mode, 1)
    sh, sw = search.shape[:2]
    hits: list[Match] = []
    for scale, patch in tmpl.variants(mode, 1):
        ph, pw = patch.shape[:2]
        if ph > sh or pw > sw:
            # 模板比搜索区域还大 —— 不可能命中，跳过（否则 matchTemplate 直接抛异常）
            continue
        result = cv2.matchTemplate(search, patch, cv2.TM_CCOEFF_NORMED)
        _collect(result, tmpl.name, pw, ph, threshold, hits)
    return non_max_suppress(hits)[:max_results]


def _coarse_to_fine(
    view: FrameView,
    tmpl: Template,
    mode: MatchMode,
    *,
    threshold: float,
    max_results: int,
    coarse: int,
) -> list[Match]:
    """先在 1/coarse 尺度粗筛出候选，再回全分辨率在候选附近精修。

    命中坐标始终是全分辨率的 —— 粗筛只用来**缩小搜索范围**，不参与定坐标。
    粗筛的门槛刻意压低（``threshold`` 的对折），宁可多带几个候选进去，也不要漏。
    """
    search_small = view.level(mode, coarse)
    sh, sw = search_small.shape[:2]
    stage = max(threshold - 0.25, 0.3)  # 粗筛门槛，刻意压低以免漏检
    candidates: list[tuple[int, int, int, int]] = []  # (x, y, w, h) 全分辨率

    for scale, patch in tmpl.variants(mode, coarse):
        ph, pw = patch.shape[:2]
        if ph > sh or pw > sw:
            continue
        result = cv2.matchTemplate(search_small, patch, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(result >= stage)
        if len(xs) == 0:
            continue
        scores = result[ys, xs]

        # **粗尺度上先做一次抑制**，这一步不能省。
        # 只按分数取前 N 名的话，那 N 个候选往往全挤在同一个目标周围，
        # 于是精修阶段在同一小块地方反复做全分辨率匹配 —— 实测这样
        # coarse=4 反而比全分辨率还慢（76ms vs 75ms），纯白干。
        # 抑制之后候选是**互不重叠的不同目标**，精修次数才降得下来。
        order = np.argsort(scores)[::-1][:256]
        rough = [
            Match(tmpl.name, int(xs[i]), int(ys[i]), pw, ph, float(scores[i]))
            for i in order
        ]
        for hit in non_max_suppress(rough, min_gap_ratio=1.0)[: max_results * 2]:
            # 粗尺度坐标 × coarse 换算回全分辨率
            candidates.append(
                (hit.x * coarse, hit.y * coarse, pw * coarse, ph * coarse)
            )

    if not candidates:
        return []

    full = view.level(mode, 1)
    fh, fw = full.shape[:2]
    hits: list[Match] = []
    for cx, cy, cw, ch in candidates:
        margin = coarse * 2 + 2
        x0, y0 = max(0, cx - margin), max(0, cy - margin)
        x1, y1 = min(fw, cx + cw + margin), min(fh, cy + ch + margin)
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        window = full[y0:y1, x0:x1]
        for scale, patch in tmpl.variants(mode, 1):
            ph, pw = patch.shape[:2]
            if ph > window.shape[0] or pw > window.shape[1]:
                continue
            result = cv2.matchTemplate(window, patch, cv2.TM_CCOEFF_NORMED)
            _collect(result, tmpl.name, pw, ph, threshold, hits, dx=x0, dy=y0)

    deduped = non_max_suppress(hits)
    return deduped[:max_results]


def _collect(
    result: np.ndarray,
    name: str,
    pw: int,
    ph: int,
    threshold: float,
    out: list[Match],
    *,
    dx: int = 0,
    dy: int = 0,
) -> None:
    """把 ``matchTemplate`` 结果里超过阈值的点收成 :class:`Match`。"""
    ys, xs = np.where(result >= threshold)
    for y, x in zip(ys.tolist(), xs.tolist()):
        out.append(Match(name, x + dx, y + dy, pw, ph, float(result[y, x])))


# ---------------------------------------------------------------- 颜色


COLOR_PRESETS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    # 名称: (HSV 下界, HSV 上界)，H 0~179 / S,V 0~255
    "hostile": ((0, 120, 80), (28, 255, 255)),   # 红/橙 —— 总览里的敌对
    "friendly": ((40, 80, 60), (135, 255, 255)),  # 绿/蓝 —— 友军
    "yellow": ((20, 140, 120), (35, 255, 255)),   # 亮黄 —— 路线上的下一跳星门
}
"""EVE 里几个常用的颜色区间（HSV）。

来源是 ``EVE Toools`` 的实测标定，但**注意它按 RGB 解释画面**，
这里已按 BGR 重新核对过阈值含义（HSV 只对色相敏感，色序搞反会整体错位，
所以预设值在本模块统一按 BGR 输入解释）。
"""


def find_blobs_by_hsv(
    frame: FrameView | np.ndarray,
    lower: tuple[int, int, int],
    upper: tuple[int, int, int],
    *,
    min_area: int = 40,
    region: tuple[int, int, int, int] | None = None,
) -> list[tuple[int, int, int]]:
    """按 HSV 区间找色块，返回 ``[(中心x, 中心y, 面积), ...]``，按面积降序。

    :param frame: :class:`FrameView` 或 **BGR** 数组。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    if region is not None:
        x1, y1, x2, y2 = region
        image = image[y1:y2, x1:x2]
    else:
        x1 = y1 = 0
    if image.size == 0:
        return []
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(lower, np.uint8), np.array(upper, np.uint8))
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out: list[tuple[int, int, int]] = []
    for i in range(1, count):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < min_area:
            continue
        cx, cy = centroids[i]
        # 用 int(x + 0.5) 而不是 int(round(x))：后者的"银行家舍入"会把
        # 104.5 舍成 104、39.5 舍成 40，同一份代码里出现两种行为，很难查。
        out.append((int(cx + 0.5) + x1, int(cy + 0.5) + y1, area))
    out.sort(key=lambda item: -item[2])
    return out


def find_blobs_by_bgr(
    frame: FrameView | np.ndarray,
    target: tuple[int, int, int],
    *,
    tolerance: int = 24,
    min_area: int = 40,
    region: tuple[int, int, int, int] | None = None,
) -> list[tuple[int, int, int]]:
    """按 BGR 值 + 容差找色块。适合颜色固定的 UI 元素、纯色图标。"""
    image = frame.image if isinstance(frame, FrameView) else frame
    if region is not None:
        x1, y1, x2, y2 = region
        image = image[y1:y2, x1:x2]
    else:
        x1 = y1 = 0
    if image.size == 0:
        return []
    target_arr = np.array(target, dtype=np.int16)
    diff = np.abs(image.astype(np.int16) - target_arr)
    mask = (diff.max(axis=2) <= tolerance).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out: list[tuple[int, int, int]] = []
    for i in range(1, count):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < min_area:
            continue
        cx, cy = centroids[i]
        # 用 int(x + 0.5) 而不是 int(round(x))：后者的"银行家舍入"会把
        # 104.5 舍成 104、39.5 舍成 40，同一份代码里出现两种行为，很难查。
        out.append((int(cx + 0.5) + x1, int(cy + 0.5) + y1, area))
    out.sort(key=lambda item: -item[2])
    return out


def count_color_ratio(
    frame: FrameView | np.ndarray,
    target: tuple[int, int, int],
    *,
    tolerance: int = 24,
    region: tuple[int, int, int, int] | None = None,
) -> float:
    """某种颜色在（区域内的）画面里占多大比例，``0.0~1.0``。

    适合判断"整个区域是不是变成了某种颜色"，比如确认一条进度条已充满、
    或者画面是不是被某个全屏遮罩盖住了。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    if region is not None:
        x1, y1, x2, y2 = region
        image = image[y1:y2, x1:x2]
    if image.size == 0:
        return 0.0
    diff = np.abs(image.astype(np.int16) - np.array(target, dtype=np.int16))
    return float((diff.max(axis=2) <= tolerance).mean())
