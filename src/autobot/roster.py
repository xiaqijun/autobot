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
* **``Shift``+单击 = 选一段**（从锚点连到点的那行）—— 适合目标本来就成片的情况
* **``Ctrl``+单击 = 切换**这一行（加进去 / 拿掉）—— 可以一个一个点出**任意组合**

  实测（在只有 4 行可见的小窗口上，按正确时序）::

      单击第 0 行 + Ctrl+点第 1 行      -> 2 条 ✅
      再 Ctrl+点第 2 行                 -> 3 条 ✅
      再 Ctrl+点第 2 行（同一个）       -> 2 条 ✅（能取消）

⚠️ 时序铁律：**先移动 -> 再按修饰键 -> 最后点击**
=================================================
实测对比::

    先移到位置 -> Shift -> 单击          4 条 ✅（连测 3 次都一致）
    Shift -> 移动 -> 单击                1 条 ❌（退化成了普通单击）

原因没去深究（大概是游戏把"按住修饰键时的鼠标移动"当成另一种手势），
反正时序固定下来就好。

.. warning::
   这条铁律**坑过两次**：

   * ``actions.ctrl_click_rows()`` 一直按住 Ctrl 再逐行移动 —— **只会选中最后一行**
   * "``Ctrl``+单击 = 替换"这个**错误结论**也是测试时踩了同一个坑得出来的
     （那几次的时序是"先按 Ctrl -> 再移动 -> 点击"），
     于是"选区永远只有一段"这个限制根本不存在
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass

from .clipboard import read_text, write_text
from .human import (
    HumanProfile,
    human_click,
    human_key,
    human_move_to,
)
from .jdkey import JDKeyDevice, Modifier, MouseButton
from .scanner import ScanRow
from .window import EveClient

__all__ = [
    "Anomaly",
    "parse_anomalies",
    "LIST_PROFILE",
    "SENTINEL",
    "NOTCH_ROWS",
    "page_notches",
    "click_row",
    "shift_click_row",
    "ctrl_click_row",
    "select_range",
    "select_rows",
    "reset_selection",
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
#
# 这里所有动作都走**拟人化**（见 :mod:`autobot.human`），不用 :meth:`JDKeyDevice.move_to`
# / :meth:`click` 那套机械做法。区别：
#
# ==========  ==============================  ==========================
#            机械                           拟人
# ==========  ==============================  ==========================
# 鼠标轨迹    直线 + 闭环微调                  贝塞尔弧线 + 最小抖动速度剖面 + 手抖 + 过冲回修
# 落点        每次都是行正中                   行内随机偏一点
# 停顿        固定值（0.15 / 0.2 / 0.4…）      随机区间，长短不一
# 按住时长    固定 50ms                       随机
# 按键        10ms 内按下弹起，修饰键与主键    修饰键**包住**主键，松开有先后
#             同时松
# ==========  ==============================  ==========================
#
# 固定值本身就是机器特征 —— 人不会两次都停 150 毫秒。

CLICK_SETTLE = (0.35, 1.15)
"""单击之后到下一个动作之间的停顿（秒）。**随机区间**，别每次都一样。"""

MOD_CLICK_SETTLE = (0.22, 0.65)
"""修饰键+单击之后的停顿（秒）。"""

LIST_PROFILE = HumanProfile(
    # 列表里两点之间往往只有几十像素，弧线一大反而像在画圈
    path_curvature=0.05,
    # 短距离上抖动要收着点，不然像手抖
    tremor=0.2,
    # **列表内不做过冲回修**
    #
    # 过冲是 HumanProfile 最"像人"的特征，但它适合"鼠标从屏幕一头
    # 移到另一头"那种长距离。在 20px 高的列表行里，冲过目标再拉回来
    # **看起来就是在原地乱抖** —— 实测被人一眼看出来"不像人、在乱动"。
    overshoot_prob=0.0,
    # 报文间隔抖动收一点，短距离上更稳
    interval_jitter=0.25,
)
"""**列表内点击**专用的拟人参数。

和通用的 :class:`~autobot.human.HumanProfile` 的区别：长距离移动时
（弧线、加减速、过冲回修）那些特征越明显越像人；但列表内是**短距离、
点位密集**的操作，同样的特征反而变成"乱动"。

所以这里：**弧线收敛、不做过冲、抖动减小** —— 轨迹依然不是直线、
停顿依然随机，但看起来是"看着目标点过去"，而不是"在列表里乱划"。
"""


def point_in_row(
    client: EveClient, row: ScanRow, rng: random.Random
) -> tuple[int, int]:
    """在行内随机挑一个落点。**真人不会每次都点正中心。**

    x 用高斯抖动（σ = 行宽的 15%），但避开最右边（那是滚动条列）；
    y 在行高内抖，留 5px 边距，免得跑到相邻行上。
    """
    fx, fy = row.center
    width = max(1, row.x2 - row.x1)
    lo_x = row.x1 + 20
    hi_x = max(lo_x + 1, row.x2 - 45)
    x = max(lo_x, min(hi_x, fx + int(rng.gauss(0.0, width * 0.15))))
    lo_y = row.top + 5
    hi_y = max(lo_y + 1, row.bottom - 5)
    y = max(lo_y, min(hi_y, fy + int(rng.gauss(0.0, 1.7))))
    return client.to_screen(x, y)


def click_row(
    client: EveClient,
    km: JDKeyDevice,
    row: ScanRow,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
    settle: tuple[float, float] | None = None,
) -> None:
    """**拟人地**单击一行（**替换**整个选区）。

    机械做法长这样::

        km.move_to(...)       # 直线、瞬时速度、每次都落在正中心
        time.sleep(0.15)      # 固定 150ms，分毫不差
        km.click()            # 固定按住 50ms
        time.sleep(0.4)       # 固定 400ms

    现在是：拟人轨迹（弧线 + 加减速 + 手抖 + 过冲回修）-> 行内随机落点 ->
    随机停顿 -> 随机按住时长 -> 随机收尾停顿。

    .. note::
       整段移动都发生在**按下任何修饰键之前**，所以符合时序铁律。
    """
    p = profile or LIST_PROFILE
    rng = rng or random.Random()
    human_move_to(km, *point_in_row(client, row, rng), tolerance=5, profile=p, rng=rng)
    human_click(km, profile=p, rng=rng)
    time.sleep(rng.uniform(*(settle or CLICK_SETTLE)))


def shift_click_row(
    client: EveClient,
    km: JDKeyDevice,
    row: ScanRow,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
    settle: tuple[float, float] | None = None,
) -> None:
    """``Shift``+单击一行 —— 把选区**从锚点连到这里**。

    .. important::
       **必须先移动到位置，再按 Shift，最后点。**
       反过来（按住 Shift 期间移动鼠标）会退化成普通单击，实测只选中 1 行。
    """
    _mod_click_row(client, km, row, Modifier.LSHIFT,
                   profile=profile, rng=rng, settle=settle)


def ctrl_click_row(
    client: EveClient,
    km: JDKeyDevice,
    row: ScanRow,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
    settle: tuple[float, float] | None = None,
) -> None:
    """``Ctrl``+单击一行 —— **切换**这一行的选中状态（加进去 / 拿掉）。

    所以可以一个一个点出任意组合，**选区不限于一段**。

    .. important::
       同样是**先移动 -> 再按 Ctrl -> 最后点击**（见 :func:`_mod_click_row`）。

    .. note::
       早先判"``Ctrl``+单击 = 替换"是**测错了** —— 那几次用的时序是
       ``先按 Ctrl -> 再移动 -> 点击``，正好违反时序铁律，于是退化成普通单击。
       按正确时序实测::

           单击第 0 行 + Ctrl+点第 1 行      -> 2 条 ✅
           再 Ctrl+点第 2 行                 -> 3 条 ✅
           再 Ctrl+点第 2 行（同一个）       -> 2 条 ✅（能取消）
    """
    _mod_click_row(client, km, row, Modifier.LCTRL,
                   profile=profile, rng=rng, settle=settle)


def _mod_click_row(
    client: EveClient,
    km: JDKeyDevice,
    row: ScanRow,
    mod: Modifier,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
    settle: tuple[float, float] | None = None,
) -> None:
    """修饰键 + 单击的**统一实现**（拟人版）。

    .. important::
       **时序铁律：先移动 -> 再按修饰键 -> 最后点击。**

       实测对比::

           先移到位置 -> Shift -> 单击       4 条 ✅（连测 3 次都一致）
           Shift -> 移动 -> 单击             1 条 ❌（退化成普通单击）

       原因是按住修饰键之后的鼠标移动会被游戏当成别的手势。
       ``actions.ctrl_click_rows()`` 原来就是"按住 Ctrl 再逐行移动"，一直是坏的。

       所以这里**所有鼠标移动都在按修饰键之前做完**，而且刻意不调
       :func:`human_click` —— 它有一定概率在松手后补一点尾动，
       那会变成"按住修饰键时移动鼠标"。
    """
    p = profile or LIST_PROFILE
    rng = rng or random.Random()

    human_move_to(km, *point_in_row(client, row, rng), tolerance=5, profile=p, rng=rng)
    time.sleep(rng.uniform(0.10, 0.34))          # 到位后、按键前的停顿
    km.modifier_down(mod)                        # 此后不再移动鼠标
    try:
        # 实测（2026-10-20）：HID 按下修饰键后，**系统状态要 ~50~100ms 才更新** ✗
        # 以前只等 70~220ms ✗ -> 偶尔点击时 Ctrl 还没"生效" ✗（锁不上/变普通单击 ✗）
        time.sleep(rng.uniform(0.16, 0.30))
        km.mouse(MouseButton.LEFT)
        time.sleep(rng.uniform(0.06, 0.14))      # 按住时长随机
        km.mouse(0)
        time.sleep(rng.uniform(0.05, 0.16))
    finally:
        km.modifier_up()
    time.sleep(rng.uniform(*(settle or MOD_CLICK_SETTLE)))


def reset_selection(
    client: EveClient,
    km: JDKeyDevice,
    row: ScanRow,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> None:
    """把 ``row`` 先选中、再取消 —— 结果是**整个列表都没有选中项**。

    为什么需要它
    ------------
    **有行处于选中状态时，那一整行都会变亮**，行分隔线就淹没在亮块里，
    :func:`autobot.scanner.find_scan_rows` 会切不出行 ——
    实测 14 行的列表只切出 **1 行**（分隔线条带里出现一条 82 行高的亮带）。

    而"普通单击 = 替换选区"和"``Ctrl``+单击 = 切换"这两条都实测过，
    所以点一下、再 ``Ctrl`` 点一下同一行，就能把列表恢复成"什么都没选"。
    """
    click_row(client, km, row, profile=profile, rng=rng)
    ctrl_click_row(client, km, row, profile=profile, rng=rng)


def select_range(
    client: EveClient,
    km: JDKeyDevice,
    first: ScanRow,
    last: ScanRow | None = None,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> None:
    """选中 ``first`` 到 ``last`` 这一段（``last`` 省略就只选 ``first``）。

    两步：单击 ``first`` 立锚点（会清掉之前的选区），再 Shift+单击 ``last``。

    .. note::
       要选**不相邻**的多个目标请用 :func:`select_rows` ——
       ``Ctrl``+单击是切换语义，可以任意组合。
    """
    rng = rng or random.Random()
    click_row(client, km, first, profile=profile, rng=rng)
    if last is not None and last is not first:
        shift_click_row(client, km, last, profile=profile, rng=rng)


def select_rows(
    client: EveClient,
    km: JDKeyDevice,
    picks: list[ScanRow],
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> None:
    """选中若干行 —— **任意组合，不限于一段**。

    第一行用普通单击（它会**替换**掉之前的选区、顺便立下锚点），
    其余全部 ``Ctrl``+单击（切换语义，一个个加上去）。
    """
    rng = rng or random.Random()
    for index, row in enumerate(picks):
        if index == 0:
            click_row(client, km, row, profile=profile, rng=rng)
        else:
            ctrl_click_row(client, km, row, profile=profile, rng=rng)


# ------------------------------------------------------------------ 从剪贴板读


def copy_selection(
    km: JDKeyDevice,
    *,
    attempts: int = 4,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> list[Anomaly] | None:
    """复制**当前选中的**内容并读出来。没复制到返回 ``None``。

    实测复制**偶尔不生效**（剪贴板里还是哨兵），所以要重试。

    .. note::
       发送用 :func:`human_key`，不是 ``km.hotkey()`` 那种 ``AUTO_10MS``
       （10ms 内按下弹起、修饰键和主键同时松开）—— 那个时序一眼是机器。

       复制**不会**清掉选区 —— 所以可以先"复制核对一下选对了没"，
       确认之后再动手清除。实测连读两次结果一样。
    """
    rng = rng or random.Random()
    for _ in range(attempts):
        write_text(SENTINEL)
        human_key(km, "c", LCTRL, profile=profile, rng=rng)
        time.sleep(rng.uniform(0.7, 1.35))
        got = read_text()
        if got != SENTINEL:
            return parse_anomalies(got)
        time.sleep(rng.uniform(0.4, 0.9))
    return None


def read_all(
    client: EveClient,
    km: JDKeyDevice,
    rows: list[ScanRow],
    *,
    focus_index: int = 1,
    expect: float | None = None,
    attempts: int = 6,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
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
    rng = rng or random.Random()
    click_row(client, km, rows[min(focus_index, len(rows) - 1)],
              profile=profile, rng=rng)
    best: list[Anomaly] | None = None
    for _ in range(attempts):
        human_key(km, "a", LCTRL, profile=profile, rng=rng)
        time.sleep(rng.uniform(0.35, 0.75))
        got = copy_selection(km, attempts=1, profile=profile, rng=rng)
        if got and (best is None or len(got) > len(best)):
            best = got
        if got:
            if expect and len(got) >= expect * 0.9:
                return got
            if not expect and len(got) > len(rows):
                return got
        time.sleep(rng.uniform(0.35, 0.85))
    return best


def page_entries(
    client: EveClient,
    km: JDKeyDevice,
    rows: list[ScanRow],
    *,
    attempts: int = 3,
    include_last: bool = True,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> list[Anomaly] | None:
    """问出**当前这一屏**是哪几条 + 复制。

    :param include_last: 要不要连**最下面那一行**也读进来。

        末行**不能用 Shift 点**（实测 Shift 点第 0~5 行都正常，一点末行就
        只选中锚点那一行），所以要多按一下 ``Ctrl``+单击把它补进来 ——
        每页就多一次点击。

        而每页的最后一行**本来就会被下一页的重叠覆盖**，所以逐页读的时候
        可以关掉它（每页 3 下变 2 下，鼠标在列表里少跑三分之一）；
        只有**最后一页**的末行需要单独补一次。

    实测返回的条数**正好等于可见行数**（14 行 -> 14 条），且是连续的 ——
    所以它就是这一页的精确内容，页偏移 = 第一条在完整名单里的下标。

    .. warning::
       它会把整页选中（**并冲掉之前的选区**），所以只能在选择动作**之前**用。
    """
    rng = rng or random.Random()
    for _ in range(attempts):
        click_row(client, km, rows[0], profile=profile, rng=rng)
        if len(rows) >= 3:
            # ⚠️ **最下面那一行不能用 Shift 点。**
            # 实测（7 行可见）：Shift 点第 0~5 行都正常，一点第 6 行就只选中锚点那一行。
            #    第2行+Shift第5行 -> 4 条 ✅
            #    第0行+Shift第6行 -> 1 条 ❌（末行）
            # 而**普通单击**末行是好的（逐行核对过），Ctrl+单击也是好的。
            # 所以末行要用 Ctrl+单击单独补 —— 但那要多一次点击，
            # 而末行本来就会被下一页的重叠覆盖，所以默认只在需要时才补。
            shift_click_row(client, km, rows[-2], profile=profile, rng=rng)
            if include_last:
                ctrl_click_row(client, km, rows[-1], profile=profile, rng=rng)
        got = copy_selection(km, attempts=2, profile=profile, rng=rng)
        if got:
            return got
    return None


# ------------------------------------------------------------------- 规划分段


def plan_runs(indices: list[int]) -> list[tuple[int, int]]:
    """把排好序的下标切成**连续的段**，返回 ``[(起, 止), ...]``（都含端点）。

    用途：用 ``Shift``+单击一把选一段（比逐行 ``Ctrl``+单击少点很多下）。
    不相邻的目标也可以全部用 ``Ctrl``+单击点出来（见 :func:`select_rows`），
    只是点得多一些 —— 分段只是为了**少点几下**，不是硬限制::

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
