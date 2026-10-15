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


def crop_name(
    frame: FrameView | np.ndarray,
    window: UiWindow,
    row: ScanRow,
    *,
    strip: tuple[int, int] = NAME_STRIP,
    band: tuple[int, int] = TEXT_BAND,
    tight: bool = False,
) -> np.ndarray | None:
    """裁出一行的「名字」栏。

    :param band: 行内的纵向范围，默认 :data:`TEXT_BAND` —— **避开行间分隔线**。
    :param tight: 是否按文字范围紧裁。**默认关掉**，原因见下。

    .. important::
       **两个方向都不紧裁。** 看起来紧裁更干净，实测反而出问题：

       列表最后一行的字更暗（底部淡出）。固定阈值下它裁出来的框会小一圈
       （高 11 vs 14、宽 165 vs 172）。缩放到统一尺寸时**拉伸比例不同**，
       于是同一个名字被拉成两种形状，相关系数从 0.99 掉到 0.82 ——
       明明是同一种站点却被判成两类。

       改成固定列范围 + 固定文字带之后，所有裁片尺寸完全一致（172x14），
       同一行名的差异降到 0.0~0.2，问题消失。
    """
    image = frame.image if isinstance(frame, FrameView) else frame
    x0 = window.x + strip[0]
    x1 = window.x + strip[1]
    y0 = row.top + band[0]
    y1 = min(row.top + band[1], row.bottom)
    cell = image[y0:y1, x0:x1]
    if cell.size == 0:
        return None
    if not tight:
        return cell
    tx0, _ty0, tx1, _ty1 = text_box(cell)
    if tx1 <= tx0:
        return None
    return cell[:, tx0:tx1]


def _to_gray(img: np.ndarray, height: int = _MATCH_HEIGHT) -> np.ndarray:
    """转灰度 → **亮度归一化** → 按比例缩放到统一高度（宽度保持，好做位移搜索）。

    为什么要归一化亮度：实测列表**最后一行的字明显更暗**（底部淡出效果）。
    字形一模一样、只是暗了一截，但不做处理的话相关系数只有 0.82
    （差异 17.95），而**最像的两个不同类之间**差异才 18.56 ——
    于是"同一类"和"不同类"糊在一起，分离度只有 1.0 倍，等于没法分辨。

    拉到满量程之后，背景恒为 0、字恒为 255，亮度差就被消掉了。
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    if gray.size == 0:
        return gray.astype(np.uint8)
    minmax = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)
    gray = minmax.astype(np.uint8)
    h = gray.shape[0]
    if h <= 0:
        return gray
    if h != height:
        scale = height / h
        gray = cv2.resize(gray, (max(1, int(round(gray.shape[1] * scale))), height),
                          interpolation=cv2.INTER_AREA)
    return gray


def difference(a: np.ndarray, b: np.ndarray) -> float:
    """两张名字图的差异，**0~100，越小越像**。

    用**亮度无关**的归一化相关系数（``TM_CCOEFF_NORMED``），不是逐像素相减。
    两个原因，都是实测踩出来的：

    **① 容忍位移。** 紧裁出来的宽度会因为抗锯齿差 1 个像素（实测 158 vs 159），
    逐像素相减的话这 1px 错位会让差异暴涨，于是同一行名被拆成两类。

    **② 容忍亮度差。** 实测列表**最后一行的字明显更暗**（多半是列表底部的
    淡出效果）。字形一模一样、只是暗了一截，逐像素相减照样判成两类。

    ``TM_CCOEFF_NORMED`` 先减均值再除标准差，这两个问题一起解决。
    """
    ga = _to_gray(a)
    gb = _to_gray(b)
    if ga.size == 0 or gb.size == 0:
        return 100.0
    if ga.shape[1] < gb.shape[1]:
        ga, gb = gb, ga
    if ga.shape[0] < gb.shape[0] or ga.shape[1] < gb.shape[1]:
        return 100.0
    if float(ga.std()) < 1e-6 or float(gb.std()) < 1e-6:
        return 100.0          # 纯色块，相关系数没有意义
    res = cv2.matchTemplate(ga, gb, cv2.TM_CCOEFF_NORMED)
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

    def classify(self, img: np.ndarray) -> tuple[SiteKind, float] | None:
        """把一张名字图归到已有的某一类；认不出返回 ``None``。

        两个判据都要过才算认出来：

        1. **绝对上限** ``max_diff`` —— 和谁都不像就别硬归。
           防的是"出现了没见过的站点类型"。
        2. **领先幅度** ``max_ratio`` —— 最像的那个必须明显比第二像的更近。

           这一条是必须的：实测**最像的两个不同类之间差异只有 17.8**
           （"庇护所"和"避难所"共享 8 个字里的 6 个），
           所以只看绝对值没法区分"认对了"和"认成隔壁了"。

           实测各类的余量（第二像 − 最像）：矿石 83.6、圣坛 27.0、
           老巢/贼窝 20.5、庇护所/避难所 17.8、最暗的那一行 14.9。
           也就是说"最像/第二像"的比值都远小于 0.75。
        """
        ranked = self.scores(img)
        if not ranked:
            return None
        best_diff, best_kind = ranked[0]
        if best_diff > self.max_diff:
            return None
        if len(ranked) > 1:
            second_diff = ranked[1][0]
            if best_diff > second_diff * self.max_ratio:
                return None
        return best_kind, best_diff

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
    ) -> tuple[SiteKind, float] | None:
        """认出这一行是哪种站点。返回 ``(种类, 差异值)``；认不出返回 ``None``。

        差异值越小越像（0 = 逐像素相同）。
        """
        img = crop_name(frame, window, row, strip=strip)
        if img is None:
            return None
        return self.classify(img)

    def scores(self, img: np.ndarray) -> list[tuple[float, SiteKind]]:
        """到每个模板的差异，按从小到大排。调参/排查时用。"""
        return sorted((difference(img, k.template), k) for k in self.kinds)

    def labels(self) -> list[str]:
        return [k.label for k in self.kinds]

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
