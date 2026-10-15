"""读扫描器列表 —— 走**剪贴板**，不走识图。

为什么是剪贴板
==============
游戏里**能复制**。实测：点一行让列表拿到焦点 -> ``Ctrl+A`` -> ``Ctrl+C``，
剪贴板里就是**完整列表**（实测 35 行，制表符分隔）::

    RSW-453  异常空间  矿石地点  中型艾克诺岩和双多特石储量  100.0%  3.72 AU
    EFD-428  异常空间  战斗地点  古斯塔斯圣坛（难度10）        100.0%  1.51 AU
    ...

这一下把**图像识别整个省掉了**：按名字选异常，不用建模板库、不用管 UI 缩放、
换区域也不用重新适配，而且**零误判**。

对比参考实现（``EVE Toools``）：它用 ``pytesseract`` 逐行 OCR 读总览，
而且**只认"异常行"这个图形模板、根本区分不出站点类型**（抓到哪行算哪行）。
我们要按名字选，那条路走不通。

能问出什么
==========
=================  ==========================================================
动作               结果
=================  ==========================================================
``Ctrl+A``+复制     **完整列表**（连**没显示出来的**行也会复制到）
单击一行 + 复制     只有那一条 —— 可以问"这一行是第几条"
单击第0行 +         **整页**（实测正好等于可见行数 14）—— 一次拿到页偏移
``Shift``+单击末行
=================  ==========================================================

怎么选
======
* **``Shift``+单击 = 选一段**（从锚点连到点的那行）。实测稳定。
* ``Ctrl``+单击 = **替换**整段选区，**不是"加进去"**（实测三次都一样）。

所以**一次只能有一段**。要保留的如果本来就连着（比如 3 行「废弃老巢」），
一次就够；不连续的话得靠"清除结果"分趟做，见 :func:`plan_runs`。

⚠️ 时序铁律：**先移动 -> 再按修饰键 -> 最后点击**
=================================================
实测对比::

    先移到位置 -> Shift -> 单击          4 条 ✅（连测 3 次都一致）
    Shift -> 移动 -> 单击                1 条 ❌（退化成了普通单击）

原因没去深究（大概是游戏把"按住 Shift 时的鼠标移动"当成另一种手势），
反正时序固定下来就好。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .clipboard import read_text, write_text
from .jdkey import JDKeyDevice, Modifier
from .scanner import ScanRow
from .window import EveClient

__all__ = [
    "Anomaly",
    "parse_anomalies",
    "SENTINEL",
    "NOTCH_ROWS",
    "page_notches",
    "click_row",
    "shift_click_row",
    "select_range",
    "copy_selection",
    "read_all",
    "page_entries",
    "plan_runs",
    "Match",
]

LCTRL = Modifier.LCTRL
LSHIFT = Modifier.LSHIFT

SENTINEL = "=== autobot sentinel ==="
"""复制前往剪贴板放个哨兵：读到它说明**没复制成功**，
读到别的才说明游戏真写进来了。不做这一步的话，复制失败时
读到的还是上一次的旧内容，会被当成成功。"""

NOTCH_ROWS = 2.37
"""滚轮**一格**大约让列表走几行。实测中位数，**不是 1**。

在一个 34 条、14 行可见的列表上量的::

    滚 1 格  -> 第一行变成第  1 条
    滚 2 格  -> 第一行变成第  5 条
    滚 3 格  -> 第一行变成第  7 条
    滚 5 格  -> 第一行变成第 12 条
    滚 8 格  -> 第一行变成第 20 条（到底了：34 − 14 = 20）

.. warning::
   老代码按"一屏 14 行 ≈ 滚 14 格"来翻页（``notches_per_page=-14``），
   而**一格实际走 2.37 行** —— 滚 10 格就走了 24 行，一屏才 14 行，
   **每翻一页漏掉 10 行**。实测因此漏读了 8 条，把用户要找的
   3 个「废弃的古斯塔斯老巢（难度8）」整个跳过去了，
   然后「清除其他结果」把它们连同别的一起清掉。
"""


def page_notches(visible_rows: int, *, overlap: int = 4) -> int:
    """翻一页该滚几格。**保证前后两页有重叠**，绝不漏读。

    :param overlap: 希望前后两页重叠几行。默认 4 —— 留够余量，
        即使滚动量比 :data:`NOTCH_ROWS` 有偏差也不会出现空档。
    """
    move = max(1, visible_rows - max(1, overlap))
    return -max(1, int(round(move / NOTCH_ROWS)))



@dataclass(frozen=True)
class Anomaly:
    """扫描器列表里的一条。"""

    ident: str
    """信号 ID，例如 ``RSW-453``。"""

    group: str
    """分组，例如 ``异常空间``。"""

    kind: str
    """地点类型，例如 ``战斗地点`` / ``矿石地点``。"""

    name: str
    """站点名，例如 ``废弃的古斯塔斯老巢（难度8）``。"""

    signal: str
    """信号强度，例如 ``100.0%``。"""

    distance: str
    """距离，例如 ``3.72 AU``（原样保留文本）。"""

    @property
    def distance_au(self) -> float | None:
        """距离换算成 AU。认不出来返回 ``None``。"""
        try:
            value, unit = self.distance.rsplit(" ", 1)
            value = float(value.replace(",", ""))
        except ValueError:
            return None
        unit = unit.upper()
        if unit == "AU":
            return value
        if unit == "KM":
            return value / 149_597_870.7
        if unit == "M":
            return value / 149_597_870_700.0
        return None

    def __str__(self) -> str:
        return f"{self.ident}  {self.name}  {self.distance}"


@dataclass(frozen=True)
class Match:
    """一条目标记录：在**完整名单**里的位置，和它在**某一页**里的位置。"""

    entry: Anomaly
    index: int
    """在完整名单里的下标（0 起）。"""

    page: int
    """在第几页（0 起）。"""

    row_index: int
    """在这一页里的第几行（0 起）。"""


def parse_anomalies(text: str) -> list[Anomaly]:
    """把剪贴板文本拆成条目。空行和列数不够的行丢掉。

    实测格式是**制表符分隔的 6 列**::

        RSW-453  异常空间  矿石地点  中型艾克诺岩和双多特石储量  100.0%  3.72 AU

    .. note::
       名字里可能带全角逗号（``艾克诺岩，双多特石小型规模矿``），
       所以**不能**按逗号或空格拆，只能按制表符。
    """
    found: list[Anomaly] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        parts = (parts + [""] * 6)[:6]
        found.append(Anomaly(*(p.strip() for p in parts)))
    return found


# --------------------------------------------------------------------- 逐个动作


def click_row(
    client: EveClient, km: JDKeyDevice, row: ScanRow, *, settle: float = 0.4
) -> None:
    """单击一行（**替换**整个选区）。

    .. note::
       先移动到位置、再点 —— 中间不带任何修饰键，所以时序铁律不影响它。
    """
    km.move_to(*client.to_screen(*row.center))
    time.sleep(0.15)
    km.click()
    time.sleep(settle)


def shift_click_row(
    client: EveClient, km: JDKeyDevice, row: ScanRow, *, settle: float = 0.45
) -> None:
    """``Shift``+单击一行 —— 把选区**从锚点连到这里**。

    .. important::
       **必须先移动到位置，再按 Shift，最后点。**
       反过来（按住 Shift 期间移动鼠标）会退化成普通单击，实测只选中 1 行。
    """
    km.move_to(*client.to_screen(*row.center))     # ① 先到位
    time.sleep(0.2)
    km.modifier_down(LSHIFT)                       # ② 再按 Shift（此后不再移动）
    try:
        time.sleep(0.25)
        km.click()                                 # ③ 点
        time.sleep(0.25)
    finally:
        km.modifier_up()
    time.sleep(settle)


def select_range(
    client: EveClient,
    km: JDKeyDevice,
    first: ScanRow,
    last: ScanRow | None = None,
    *,
    settle: float = 0.45,
) -> None:
    """选中 ``first`` 到 ``last`` 这一段（``last`` 省略就只选 ``first``）。

    两步：单击 ``first`` 立锚点（会清掉之前的选区），再 Shift+单击 ``last``。

    .. warning::
       单击那一步是**替换**语义 —— 想保留的如果分成几段，
       后一段会把前一段冲掉。见 :func:`plan_runs`。
    """
    click_row(client, km, first, settle=settle)
    if last is not None and last is not first:
        shift_click_row(client, km, last, settle=settle)


# ------------------------------------------------------------------ 从剪贴板读


def copy_selection(km: JDKeyDevice, *, attempts: int = 4, wait: float = 0.85) -> list[Anomaly] | None:
    """复制**当前选中的**内容并读出来。没复制到返回 ``None``。

    实测复制**偶尔不生效**（剪贴板里还是哨兵），所以要重试。

    .. note::
       复制**不会**清掉选区 —— 所以可以先"复制核对一下选对了没"，
       确认之后再动手清除。实测连读两次结果一样。
    """
    for _ in range(attempts):
        write_text(SENTINEL)
        km.hotkey("c", modifiers=LCTRL)
        time.sleep(wait)
        got = read_text()
        if got != SENTINEL:
            return parse_anomalies(got)
        time.sleep(0.45)
    return None


def read_all(
    client: EveClient,
    km: JDKeyDevice,
    rows: list[ScanRow],
    *,
    focus_index: int = 1,
    expect: float | None = None,
    attempts: int = 6,
) -> list[Anomaly] | None:
    """读**完整列表**（``Ctrl+A`` + 复制）。

    连**没显示出来的**行也会读到 —— 实测一屏 14 行、复制出 34 行。

    :param focus_index: 先点第几行让列表拿到焦点。
    :param expect: 期望条数（一般用滚动条估算的 ``ScrollState.estimated_total``）。
        **``Ctrl+A`` 偶尔会失效** —— 那时复制出来只有刚点的那一行，
        靠这个把重试条件定下来。不传就退回"比可见行数多即算成功"。

    .. important::
       **必须在任何选择动作之前调用** —— 它要先单击一行。
       （实测：不先点一下的话 ``Ctrl+A`` 有时根本不起作用。）
    """
    if not rows:
        return None
    click_row(client, km, rows[min(focus_index, len(rows) - 1)])
    best: list[Anomaly] | None = None
    for _ in range(attempts):
        km.hotkey("a", modifiers=LCTRL)
        time.sleep(0.45)
        got = copy_selection(km, attempts=1)
        if got and (best is None or len(got) > len(best)):
            best = got
        if got:
            if expect and len(got) >= expect * 0.9:
                return got
            if not expect and len(got) > len(rows):
                return got
        time.sleep(0.4)
    return best


def page_entries(
    client: EveClient, km: JDKeyDevice, rows: list[ScanRow], *, attempts: int = 3
) -> list[Anomaly] | None:
    """问出**当前这一屏**是哪几条：单击第 0 行 + ``Shift``+单击最后一行 + 复制。

    实测返回的条数**正好等于可见行数**（14 行 -> 14 条），且是连续的 ——
    所以它就是这一页的精确内容，页偏移 = 第一条在完整名单里的下标。

    .. warning::
       它会把整页选中（**并冲掉之前的选区**），所以只能在选择动作**之前**用。
    """
    for _ in range(attempts):
        click_row(client, km, rows[0])
        shift_click_row(client, km, rows[-1])
        got = copy_selection(km, attempts=2)
        if got:
            return got
    return None


# ------------------------------------------------------------------- 规划分段


def plan_runs(indices: list[int]) -> list[tuple[int, int]]:
    """把排好序的下标切成**连续的段**，返回 ``[(起, 止), ...]``（都含端点）。

    用途：``Shift``+单击一次只能选一段，所以先看看目标分成几段::

        >>> plan_runs([3, 4, 5])
        [(3, 5)]
        >>> plan_runs([3, 4, 5, 9, 10])
        [(3, 5), (9, 10)]
    """
    runs: list[tuple[int, int]] = []
    for index in sorted(set(indices)):
        if runs and index == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return runs
