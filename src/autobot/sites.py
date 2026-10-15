"""站点名模板库：认出扫描器里每一行是哪种异常。

为什么用模板而不是 OCR
----------------------
实测（``docs`` 里记着）Windows OCR 读 EVE 那 12px 的中文，
形近字大量混淆（塔→堪、巢→崬、贼窝→整个丢失），最好的预处理也只有 2/4 正确。

而**站点类型是个小集合** —— 一个区域里通常只有五六种，
每种的完整名字是**固定字符串**（连难度都是固定的，例如"圣坛"恒为难度10）。
所以模板匹配是 100% 准确的，而且零额外依赖。

匹配什么
--------
匹配**这一行的"名字"栏**那一片像素。同一行名的像素几乎逐字节相同，
不同行名差异明显，所以直接用灰度差的均值就能判等，不需要复杂的匹配算法。

代价：换区域（不同势力有不同站点名）或改游戏 UI 缩放之后要重建模板库。
重建是半自动的（见 ``scripts/build_sites.py``），不用手工裁图。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .scanner import ScanRow
from .ui import UiWindow
from .vision import FrameView

__all__ = [
    "SiteKind",
    "SiteLibrary",
    "NAME_STRIP",
    "text_box",
    "crop_name",
]

NAME_STRIP: tuple[int, int] = (180, 352)
"""窗口内「名字」栏的横向范围 ``(左, 右)``。

实测：名字文字从窗口内 x≈185 开始，到 x≈345 结束
（再往右是「组」栏，例如"战斗地点"）。
"""

TEXT_BAND: tuple[int, int] = (1, 15)
"""行内「文字带」的纵向范围 ``(起, 止)``（相对行顶）。

**不能整行裁**：行间距 20px，而**行间分隔线**落在行顶 +15~+16 处。
整行裁的话分隔线会混进模板，于是模板里多出一条**横贯的直线** ——
这正是之前锚点踩过的坑（长直边会让模板失去区分度，还会在别处大量误匹配）。

实测证据：整行裁时，有下一行的行裁出来 16px 高、最后一行为 12px 高，
于是"同一行的名字"被判成了两类。改成只裁文字带之后才一致。
"""

_MATCH_HEIGHT = 20

_MAX_DIFF = 28.0
"""归类时的**绝对**差异上限（:func:`difference` 的返回值，0~100）。

实测同一行名在不同背景/亮度下差异在 0.0~17.0。所以 28 留了余地。
超过它说明"和谁都不像" —— 多半是出现了没见过的站点类型。
"""

_MAX_RATIO = 0.75
"""归类时"最像 / 第二像"的比值上限。

**这一条比绝对阈值更重要。** 实测最像的两个不同类之间差异只有 17.8
（"庇护所"和"避难所"共享 8 个字里的 6 个），只看绝对值分不出
"认对了"还是"认成隔壁了"。而各类的 最像/第二像 比值都远小于 0.75。
"""

_SHIFT_TOLERANCE = 4
"""匹配时容忍多少像素的位移（**水平和垂直都算**）。

为什么需要：实测**行顶会漂移** —— 同一个窗口、同一份列表，不同时刻
切出来的行顶能差 3 像素（随滚动位置和窗口布局变）。裁片固定的话，
这 3px 就让文字在裁片里挪了位置，相关系数从 0.99 掉到 0.7 以下，
14 行全部认不出。

做法：把搜索图往外扩一圈，让模板能在里面**上下左右**滑动找最佳对位。
"""

_CLUSTER_DIFF = 8.0
"""**建库**时判定"和已有的某一类算同一类"的绝对差异上限。

和 :data:`_MAX_DIFF` 不是一回事，两者用途不同：

· 归类（已有模板库，选最像的）：用 :data:`_MAX_DIFF` + :data:`_MAX_RATIO`
· 建库（还没有模板，问"这算不算同一类"）：用本值

本值必须卡在**类内最大**和**类间最小**之间。实测：

    类内（正常行）0.0~0.2
    类内（淡出的末行）17.0        <- 见下
    类间最小 17.8（庇护所 vs 避难所）

也就是说"暗行 17.0"和"最像的两个不同类 17.8"只差 0.8，
**光靠一个绝对阈值分不开**。所以 :meth:`SiteLibrary.cluster` 会先把
**明显偏暗的行**排除掉再聚类（它们多半是列表底部淡出的那些），
归类阶段再让它们按 argmin 归队。
"""

_BRIGHT_TOLERANCE = 0.9
"""建库时，裁片平均亮度低于中位数的这个比例就当成"淡出的一行"，不参与聚类。

实测列表底部淡出的那行灰度均值 77.7，其余行 88.7~91.7 —— 只低约 13%，
所以容差放到 0.9 才抓得住。而**正常行之间的差异只有 3%**，0.9 不会误伤。
"""


def text_box(cell: np.ndarray, *, contrast: int = 25) -> tuple[int, int, int, int]:
    """在名字栏小图里找出文字的紧外框 ``(x1, y1, x2, y2)``，找不到返回全零。

    :param contrast: 与背景中位数的差超过它才算"文字"。
        默认 25 比看起来低 —— 实测列表**最后一行的字明显更暗**
        （多半是底部的淡出效果），阈值取 45 时那一行会被判成"没有文字"。
    """
    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY) if cell.ndim == 3 else cell
    bg = float(np.median(gray))
    mask = np.abs(gray.astype(np.int16) - bg) > contrast
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return 0, 0, 0, 0
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def strip_separators(cell: np.ndarray, *, ratio: float = 0.55) -> np.ndarray:
    """把**横贯整行的亮线**（行间分隔线）抹成背景色。

    为什么不能靠"固定带宽躲开它"：分隔线的位置随行高和滚动位置变，
    实测同一窗口不同时刻行顶能差 3 像素 —— 固定带宽要么切掉字的顶部，
    要么把分隔线混进来。而**模板里绝不该有长直边**
    （锚点那边已经踩过一次：长直边会让模板失去区分度，到处误匹配）。

    背景取值用**第 20 百分位**而不是中位数 —— 中位数在文字占比大时会
    取到文字的颜色，阈值就失效了（实测踩过）。
    """
    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY) if cell.ndim == 3 else cell
    bg = int(np.percentile(gray, 20))
    text = (gray.astype(np.int16) - bg) > 40
    across = text.mean(axis=1) > ratio      # 横贯整行的才算分隔线
    if not across.any():
        return cell
    out = np.array(cell, copy=True)
    out[across] = bg
    return out


def crop_name(
    frame: FrameView | np.ndarray,
    window: UiWindow,
    row: ScanRow,
    *,
    strip: tuple[int, int] = NAME_STRIP,
    half_height: int = 7,
    search_margin: int = 12,
) -> np.ndarray | None:
    """裁出一行的「名字」栏，**按文字自身的纵向中心对齐**。

    :param half_height: 以文字纵向中心为准，上下各取多少像素（默认 7 -> 14 高）。
    :param search_margin: 在行框外多搜多少像素找文字。

    .. important::
       **不能用"行顶 + 固定偏移"来裁。** 实测行顶会漂移 ——
       同一个窗口、同一份列表，不同时刻切出来的行顶能差 3 像素
       （随滚动位置和窗口布局变）。固定偏移会切掉字的顶部或者把行间
       分隔线混进来，结果是 14 行**全部**认不出。

       改成"先找到文字在哪，再以它的纵向中心为准裁固定高度"之后，
       行顶漂多少都不影响 —— 裁片里文字永远在同一个位置。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    x0 = window.x + strip[0]
    x1 = window.x + strip[1]
    height = image.shape[0]
    y0 = max(0, row.top - search_margin)
    y1 = min(height, row.bottom + search_margin)
    if y1 <= y0:
        return None
    cell = strip_separators(image[y0:y1, x0:x1])
    if cell.size == 0:
        return None

    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
    bg = int(np.percentile(gray, 20))
    text = (gray.astype(np.int16) - bg) > 40
    across = text.mean(axis=1) > 0.55
    text[across] = False                     # 分隔线不算文字
    ys = np.where(text.any(axis=1))[0]
    if ys.size == 0:
        return None

    centre = y0 + (int(ys.min()) + int(ys.max())) // 2
    top = max(0, min(height - 2 * half_height, centre - half_height))
    return image[top:top + 2 * half_height, x0:x1]


def _to_gray(img: np.ndarray, height: int = _MATCH_HEIGHT) -> np.ndarray:
    """转灰度 → **二值化** → 缩放到统一高度（宽度保持，好做位移搜索）。

    .. important::
       **为什么必须二值化：窗口是半透明的。**

       文字像素 = 字色 × α + 背景 × (1-α)。背景（背后的星云）一直在变，
       于是**同一个字的像素值也跟着变**。实测：

           同一名字的两行   差异 0.0 ~ 37.6
           不同名字的两行   差异 18 ~ 90

       **两者重叠**，光比像素值分不开"同一个名字"和"两个不同的名字"。

       二值化之后只留**字的形状**，亮度差异被彻底丢掉 —— 这才是稳定特征。

    背景取第 20 百分位（而不是中位数）：文字占比大时中位数会取到文字的颜色，
    阈值就失效了（实测踩过这个坑）。阈值放在背景和峰值之间 45% 处。
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    if gray.size == 0:
        return gray.astype(np.uint8)
    lo = float(np.percentile(gray, 20))
    hi = float(np.percentile(gray, 98))
    if hi - lo < 10:
        return np.zeros_like(gray)          # 没有文字，全黑
    threshold = lo + (hi - lo) * 0.45
    bw = np.where(gray > threshold, 255, 0).astype(np.uint8)
    h = bw.shape[0]
    if h != height and h > 0:
        scale = height / h
        bw = cv2.resize(bw, (max(1, int(round(bw.shape[1] * scale))), height),
                        interpolation=cv2.INTER_AREA)
    return bw


def difference(a: np.ndarray, b: np.ndarray) -> float:
    """两张名字图的差异，**0~100，越小越像**。

    用**亮度无关**的归一化相关系数（``TM_CCOEFF_NORMED``），并且
    **容忍水平和垂直位移**。三个原因都是实测踩出来的：

    **① 容忍横向错位。** 紧裁出来的宽度会因为抗锯齿差 1 个像素，
    逐像素相减的话这 1px 错位会让差异暴涨。

    **② 容忍亮度差。** 实测列表最后一行的字明显更暗（底部淡出效果）。

    **③ 容忍纵向错位。** 行顶会随滚动位置差 3 像素，文字在裁片里就挪了位置。
    实测这一条最致命：不改的话 14 行**全部**认不出（余量掉到 0.1~3.2）。

    ``TM_CCOEFF_NORMED`` 先减均值再除标准差，解决 ①②；
    把搜索图往外扩一圈（:data:`_SHIFT_TOLERANCE`）解决 ③。
    """
    ga = _to_gray(a)
    gb = _to_gray(b)
    if ga.size == 0 or gb.size == 0:
        return 100.0
    if ga.shape[1] < gb.shape[1]:
        ga, gb = gb, ga
    if ga.shape[0] < gb.shape[0]:
        ga, gb = gb, ga
    if float(ga.std()) < 1e-6 or float(gb.std()) < 1e-6:
        return 100.0          # 纯色块，相关系数没有意义
    # 往外扩一圈，让模板能在里面上下左右滑动找对位
    pad = _SHIFT_TOLERANCE
    search = cv2.copyMakeBorder(
        ga, pad, pad, pad, pad, cv2.BORDER_REPLICATE
    )
    if search.shape[0] < gb.shape[0] or search.shape[1] < gb.shape[1]:
        return 100.0
    res = cv2.matchTemplate(search, gb, cv2.TM_CCOEFF_NORMED)
    return float(np.clip(1.0 - float(res.max()), 0.0, 1.0)) * 100.0


@dataclass
class SiteKind:
    """一种站点。"""

    label: str
    template: np.ndarray
    count: int = 0

    @property
    def size(self) -> tuple[int, int]:
        h, w = self.template.shape[:2]
        return w, h

    def __repr__(self) -> str:
        w, h = self.size
        return f"SiteKind({self.label!r}, {w}x{h}, 出现 {self.count} 次)"


class SiteLibrary:
    """站点名模板库。

    用法::

        lib = SiteLibrary.load("ui_profiles/sites")
        for row in rows:
            got = lib.identify(frame, win, row)
            if got and got.label == "圣坛":
                ...   # 这一行是圣坛
    """

    def __init__(self, *, max_diff: float = _MAX_DIFF, max_ratio: float = _MAX_RATIO,
                 cluster_diff: float = _CLUSTER_DIFF) -> None:
        self.kinds: list[SiteKind] = []
        self.max_diff = max_diff
        self.max_ratio = max_ratio
        self.cluster_diff = cluster_diff

    # ---- 建库 ----

    def add(self, label: str, template: np.ndarray) -> SiteKind:
        kind = SiteKind(label=label, template=np.array(template, copy=True))
        self.kinds.append(kind)
        return kind

    def classify(self, img: np.ndarray) -> tuple[str, float] | None:
        """认出这张名字图是哪一种站点。返回 ``(类名, 差异值)``；认不出返回 ``None``。

        **最近邻**：和库里**每一条**模板比（同一类可以有多条原型），取最像的。
        用"每个实例都当原型"而不是"每类一个代表"，是因为实测同一个名字
        在不同背景下像素差异能到 13 上下，而最像的两个**不同**名字之间只差 13.9 ——
        单点原型扛不住，多留几条实例能明显拉开余量。

        两个判据都要过：

        1. **绝对上限** ``max_diff`` —— 和谁都不像就别硬归（防没见过的类型）
        2. **领先幅度** ``max_ratio`` —— 最像的那条必须明显比**别的类**的更近。

           .. important::
              比的是"**别的类**里最像的那条"，不是"第二像的那条" ——
              因为同一个类可能有好几条原型，第二像的往往就是自己这一类的。
              一开始写错了，结果同一类被自己挤掉，全判成"认不出"。
        """
        ranked = self.scores(img)
        if not ranked:
            return None
        best_diff, best_label = ranked[0]
        if best_diff > self.max_diff:
            return None
        other = next((d for d, lab in ranked if lab != best_label), None)
        if other is not None and best_diff > other * self.max_ratio:
            return None
        return best_label, best_diff

    def cluster(self, items: list[np.ndarray], *, labels: list[str] | None = None) -> None:
        """把一批名字图聚成若干类。每一类留一个代表当模板。

        用**贪心 + 绝对阈值**：逐张和已有的类比，差异在 ``cluster_diff`` 以内就并入，
        否则新建一类。

        .. important::
           **明显偏暗的行会被跳过。** 它们多半是列表底部淡出的那几行 ——
           实测那种行和自己那一类的差异高达 17.0，而最像的两个**不同**类之间
           才差 17.8，两者只隔 0.8，**用绝对阈值根本分不开**。
           所以建库时不拿它们当样本（否则会凭空多出一类，甚至把两类粘起来），
           归类阶段再让它们按 argmin 归队（那条路已验证 0 错判）。

           跳过的行会被标在 ``skipped`` 里，调用方可以提示"这几行没参与建库"。

        :param labels: 每个类的名字。给不够时用 ``未命名1``、``未命名2``……
        """
        self.kinds.clear()
        self.skipped: list[int] = []
        if not items:
            return

        means = [float(np.asarray(
            cv2.cvtColor(x, cv2.COLOR_BGR2GRAY) if x.ndim == 3 else x
        ).mean()) for x in items]
        median = float(np.median(means))
        cutoff = median * _BRIGHT_TOLERANCE

        for i, img in enumerate(items):
            if means[i] < cutoff:
                self.skipped.append(i)
                continue
            best: tuple[float, SiteKind] | None = None
            for kind in self.kinds:
                d = difference(img, kind.template)
                if d <= self.cluster_diff and (best is None or d < best[0]):
                    best = (d, kind)
            if best is None:
                self.add("?", img)
            else:
                best[1].count += 1

        for i, kind in enumerate(self.kinds):
            kind.count += 1
            if labels and i < len(labels):
                kind.label = labels[i]
            else:
                kind.label = f"未命名{i + 1}"

    # ---- 识别 ----

    def identify(
        self,
        frame: FrameView | np.ndarray,
        window: UiWindow,
        row: ScanRow,
        *,
        strip: tuple[int, int] = NAME_STRIP,
    ) -> tuple[str, float] | None:
        """认出这一行是哪种站点。返回 ``(类名, 差异值)``；认不出返回 ``None``。"""
        img = crop_name(frame, window, row, strip=strip)
        if img is None:
            return None
        return self.classify(img)

    def add_from_row(
        self,
        label: str,
        frame: FrameView | np.ndarray,
        window: UiWindow,
        row: ScanRow,
        *,
        strip: tuple[int, int] = NAME_STRIP,
    ) -> bool:
        """把某一行的名字栏当作该类的一条原型收进库里。

        同一个类可以收多条 —— 实测同一个名字在不同背景下像素差异能到 13，
        多留几条实例能把余量拉开。
        """
        img = crop_name(frame, window, row, strip=strip)
        if img is None:
            return False
        self.add(label, img)
        return True

    def scores(self, img: np.ndarray) -> list[tuple[float, str]]:
        """到库里每条模板的差异，按从小到大排，返回 ``[(差异, 类名)]``。"""
        return sorted((difference(img, k.template), k.label) for k in self.kinds)

    def labels(self) -> list[str]:
        """库里出现过的类名（**去重**，按首次出现顺序）。"""
        seen: list[str] = []
        for k in self.kinds:
            if k.label not in seen:
                seen.append(k.label)
        return seen

    def __len__(self) -> int:
        return len(self.kinds)

    def __repr__(self) -> str:
        return f"SiteLibrary({len(self.kinds)} 种: {self.labels()})"

    # ---- 存取 ----

    def save(self, directory: str | Path) -> Path:
        """存成 ``<目录>/sites.json`` + 每种一张 ``<目录>/<名字>.png``。"""
        out = Path(directory)
        out.mkdir(parents=True, exist_ok=True)
        meta = []
        for kind in self.kinds:
            safe = "".join(c for c in kind.label if c not in r'\/:*?"<>|').strip() or "unnamed"
            name = f"{safe}.png"
            ok, buf = cv2.imencode(".png", kind.template)
            if not ok:
                raise ValueError(f"模板编码失败: {kind.label}")
            buf.tofile(str(out / name))
            meta.append({"label": kind.label, "file": name, "count": kind.count})
        (out / "sites.json").write_text(
            json.dumps({
                "max_diff": self.max_diff,
                "max_ratio": self.max_ratio,
                "kinds": meta,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return out

    @classmethod
    def load(cls, directory: str | Path) -> "SiteLibrary":
        src = Path(directory)
        meta_path = src / "sites.json"
        if not meta_path.is_file():
            raise FileNotFoundError(f"{meta_path} 不存在 —— 先跑 scripts/build_sites.py")
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        lib = cls(
            max_diff=float(data.get("max_diff", _MAX_DIFF)),
            max_ratio=float(data.get("max_ratio", _MAX_RATIO)),
        )
        for item in data["kinds"]:
            raw = np.fromfile(str(src / item["file"]), dtype=np.uint8)
            img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError(f"读不出模板 {src / item['file']}")
            kind = lib.add(item["label"], img)
            kind.count = int(item.get("count", 0))
        return lib
