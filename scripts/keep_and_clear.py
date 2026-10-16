"""按名字保留异常、清掉其余的（**v3：键盘驱动**）。

流程::

    1  滚到顶，单击可见区第 0 行            <- 建立坐标基准、把焦点给列表
    2  Ctrl+A + Ctrl+C                      <- **一次**拿到全量名单（35 条，有序！）
    3  按名字匹配 -> 要保留的是第 14、15、16 条
    4  按**连续段**处理：段首 Ctrl+单击，段内其余用 **Ctrl+Down** 补（纯键盘）
    5  复制核对 == 正好这几条 -> 右键 -> 清除其他结果

**要保留的条数越少、越集中，动鼠标的次数越少。** 连续的一段只要 1 次鼠标 ——
因为 ``Ctrl+Down`` 是"移动**并**加选"，按住 Ctrl 连按 Down 就一路加上去了，
真人也是这么拉选区的。

为什么从「几何驱动」改成「键盘驱动」
------------------------------------
老流程是**逐页读**的：每页点三下（第 0 行 + Shift 倒数第二行 + Ctrl 末行）
再复制，翻 6 页就是 **18 次单击 + 18 次复制**，鼠标在列表里上下跑；第二趟
还要滚回顶部按行号重点一遍。观感就是"鼠标在里面乱点"。

而真正的病根是**整套行号映射都建在"认行"上**：实测同一帧、锚点分 1.000 的
情况下，:func:`~autobot.scanner.find_scan_rows` 能切出 12 行、4 行，也切出过
1 行。它一歪，翻页步长、"这一页是哪几条"、第二趟的行号全都跟着歪。

实测（见 ``docs/keyboard-flow.md``）发现两件事，把上面这些整个废掉：

* ``Ctrl+A`` + 复制 = **一次拿到全量名单，而且顺序就是列表顺序** ——
  "要保留的是第几条"直接算得出来，**不需要翻页、不需要逐行问**
* ``Down``/``Up`` 能移动选区、``Down`` 能走到底（自动滚动）、
  ``Ctrl+Down`` 移动**并**加选 —— 键盘能走位

于是 v3 **只点"要保留的那几行"**：鼠标动作从 20+ 次降到 3~6 次，
而且全部落在**同一个 y**（可见区第 0 行）—— 看着就是"滚一滚、点一下"。

坐标怎么来（不认行、不标定滚轮）
--------------------------------
* 行高 ``20px``、第 0 行中心在窗口顶下方 ``95px`` —— 量出来的常数
* "可见区第 0 行是哪一条"会随滚动变，用**可撤销的探针**问出来：
  ``Ctrl+单击第 0 行`` + 复制 -> 看选区多出来的那条在全量名单里排第几。
  （``Ctrl+单击`` 是**切换**语义，所以再点一次就撤销了。）
* 滚轮一格 = ``2.37`` 行（**非整数**），所以滚动只当"大概"用，
  落点一律靠探针确认 —— **不标定步长**

用法::

    uv run python scripts/keep_and_clear.py --list                       # 先看有哪些名字
    uv run python scripts/keep_and_clear.py --keep "废弃的古斯塔斯老巢（难度8）"        # 演练
    uv run python scripts/keep_and_clear.py --keep "废弃的古斯塔斯老巢（难度8）" --yes  # 真做

名字怎么匹配
------------
**默认按完整名称精确匹配**（只忽略全角/半角和空格）。名字用 ``--list`` 打出来
直接复制。拿不准时加 ``--fuzzy`` 退回"按顺序包含"（``废弃老巢`` 也能命中），
但它**可能命中你没想要的**。

安全检查
--------
* 默认**演练**，要真做必须显式加 ``--yes``
* 动手前核对"点击真能送到游戏"（``is_clickable``）
* 选完先**复制核对**：剪贴板里的必须正好是要保留的那些，对不上就中止、不清除
* 一条都没命中 -> 中止（不然「清除其他结果」会把列表清空）
* 跑完清掉残留选区

全程拟人节奏（见 :mod:`autobot.human`）：鼠标走贝塞尔弧线 + 最小抖动速度
剖面 + 手抖 + 过冲回修（列表内不过冲，见 :data:`~autobot.roster.LIST_PROFILE`），
停顿/按住时长全是随机区间 —— **没有一处写死的毫秒数**。
"""

from __future__ import annotations

import argparse
import random
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, ".")

from autobot.actions import clear_others, grab_frame, scroll_list  # noqa: E402
from autobot.human import human_key, human_move_to, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.roster import (  # noqa: E402
    NOTCH_ROWS,
    Anomaly,
    click_row,
    copy_selection,
    ctrl_click_row,
)
from autobot.scanner import ScanRow, find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import Matcher  # noqa: E402
from autobot.window import (  # noqa: E402
    find_eve_clients,
    input_focus,
    is_clickable,
    restore_window,
)

PROFILE_DIR = Path("ui_profiles")


def normalize_name(text: str) -> str:
    """归一化名字：全角/半角统一（NFKC）、去掉所有空白。"""
    return "".join(unicodedata.normalize("NFKC", text).split())


def is_subsequence(pattern: str, text: str) -> bool:
    """``pattern`` 的字符是不是**按顺序**都出现在 ``text`` 里。只有 ``--fuzzy`` 用。"""
    it = iter(text)
    return all(ch in it for ch in pattern)


def matches(entry: Anomaly, patterns: list[str], *, fuzzy: bool) -> bool:
    """这一条要不要保留。"""
    name = normalize_name(entry.name)
    if fuzzy:
        return any(is_subsequence(normalize_name(p), name) for p in patterns)
    return any(normalize_name(p) == name for p in patterns)


LAST_RECT = PROFILE_DIR / "scanner_last.json"
"""上次找到的扫描器窗口位置。窗口不是活动窗口时，靠它点一下把窗口激活。"""


def _remember_rect(win) -> None:
    try:
        import json
        LAST_RECT.write_text(
            json.dumps({"x": win.x, "y": win.y, "w": win.w, "h": win.h}),
            encoding="utf-8",
        )
    except OSError:
        pass


def _load_rect() -> tuple[int, int, int, int] | None:
    try:
        import json
        # utf-8-sig：PowerShell 写出来的 UTF-8 会带 BOM，普通 utf-8 解析不了
        data = json.loads(LAST_RECT.read_text(encoding="utf-8-sig"))
        return int(data["x"]), int(data["y"]), int(data["w"]), int(data["h"])
    except (OSError, ValueError, KeyError):
        return None


def locate_scanner(client, km, finder, *, rng):
    """定位扫描器窗口。**找不到时先把它激活再试一次。**

    为什么需要这个
    --------------
    ``WindowFinder`` 的锚点是窗口标题栏那组按钮 ``⋮▢—✕``，
    而 **EVE 只在「活动窗口」上才画那组按钮**。
    所以窗口明明开着、只是没被点中时，``find_best`` 会返回 ``None`` ——
    以前这里直接报"没找到扫描器窗口 —— 游戏里把它打开"，**会把人误导**。

    现在用上次记住的位置点它一下（点标题栏那一带，不碰列表），激活后再找。
    """
    win = finder.find_best(grab_frame(client), "scanner")
    if win is not None:
        _remember_rect(win)
        return win

    # 低阈值兜底：标题栏布局变了（比如多出「已过滤N个 ▾」这种标签）时
    # 锚点分数会从 1.000 掉到 0.6 以下，被默认阈值刷掉 —— 但窗口其实开着、也是活动的。
    #
    # ⚠️ **不能只看分数挑**：实测同一帧里 (234,39) 得 0.573、(-326,242) 得 0.522，
    # 而分数会随帧抖动，下一帧就翻过来了（真的那次反而被选掉）。
    # 所以**拿"能不能切出行"当判据** —— 只有真窗口才切得出列表行。
    frame = grab_frame(client)
    try:
        hits = finder.find(frame, "scanner", max_results=8, threshold=0.35)
    except TypeError:
        hits = []
    for cand in hits:
        if len(find_scan_rows(frame, cand)) >= 3:
            print(f"  ⚠️ 锚点分数只有 {cand.score:.2f}（阈值 0.72）—— 标题栏布局多半变过了")
            print(f"     按低阈值采用: ({cand.x},{cand.y}) {cand.w}x{cand.h}"
                  f"（用「能切出行」验证过）")
            print("     建议重跑一次锚点标定脚本，把模板重新截一遍")
            _remember_rect(cand)
            return cand

    rect = _load_rect()
    if rect is None:
        print("  ❌ 找不到扫描器窗口 —— 游戏里把它打开")
        return None

    x, y, w, h = rect
    print("  ⚠️ 找不到扫描器窗口 —— 它多半**不是活动窗口**")
    print("     （EVE 只在活动窗口上画标题栏按钮，而锚点就是那组按钮）")
    print(f"     用上次记住的位置点它一下激活: ({x + w // 2}, {y + 10})")
    km.move_to(*client.to_screen(x + w // 2, y + 10))     # 点标题栏那一带
    time.sleep(0.15)
    km.click()
    time.sleep(rng.uniform(0.6, 1.2))

    win = finder.find_best(grab_frame(client), "scanner")
    if win is not None:
        print("  ✅ 激活成功")
        _remember_rect(win)
    else:
        print("  ❌ 点了一下还是找不到 —— 手动点一下扫描器窗口再重试")
    return win


# ---- 坐标：全是量出来的常数，不用认行 -------------------------------------

ROW_H = 20
"""列表行高（像素）。实测 10 行占 180px，``(273-93)/9 = 20.0``。"""

ROW0_MID = 95
"""可见区**第 0 行中心**在窗口内的 y。

.. important::
   这是**中心**，不是顶边。行框只取中心上下各 6px，稳稳落在 20px 的行里 ——
   曾经把中心当顶边用，``point_in_row`` 的随机落点有一半掉进下一行。
"""

COL_X1, COL_X2 = 100, 380
"""名字列在窗口内的横向范围。避开最右边的「信号」箭头，点哪儿都是选整行。"""

TOP_NOTCHES = 60

READ_BY = "ocr"
"""读名单的方式 ✓

``"ocr"``       —— 新：OCR 读扫描器（不动键鼠 ✓ 1~3 秒 ✓）
``"keyboard"``  —— 旧：Shift+Down 扫到底 + Ctrl+C 读剪贴板（更慢、要动键鼠 ✗）

用户："接下来重新做异常扫描，使用OCR" -> "替换吧"
**要回滚就把这里改回 "keyboard"** ✓ —— 老路径原样留在代码里 ✓
"""

FULL_SWEEP = 45
"""拿全量名单时按多少下 ``Shift+Down``。比列表长就行 —— 越过末尾无害。"""


def row_at(win, i: int) -> ScanRow:
    """造一个行对象（**不认行**，纯按窗口坐标推）。``i`` = 可见区第 i 行。"""
    mid = win.y + ROW0_MID + i * ROW_H
    return ScanRow(index=i, top=mid - 6, bottom=mid + 6,
                   x1=win.x + COL_X1, x2=win.x + COL_X2)


def shift_sweep(client, km, n: int, *, rng) -> None:
    """按住 ``Shift``，以**键盘重复的节奏**连按 ``Down`` —— 纯键盘的"全选"。

    .. important::
       **节奏要像"按住不放"，不是"一下一下按"。**

       真人要把列表拉到底，是**按住 Shift 再按住 Down**，由系统的键盘重复
       连发下去（Windows 默认约 30 行/秒），整个过程一两秒。而这里原先用的是
       人味停顿（每下 0.3s = 3 行/秒）—— **45 下要 13.5 秒，既慢又反而不像人**。

       实测过"真的按住不放"（``modifier_down`` + ``key_down``）：
       **我们的 HID 设备不触发系统键盘重复**（按住 1.2s 仍然只走一行）。
       所以就自己发，但按 key-repeat 的间隔发 —— 观感和真人一样。

       ``hotkey`` 是机械路径（10ms 按下弹起），用在这里正合适：正在模拟的
       就是键盘重复，不需要每一下都带犹豫。

    .. important::
       **修饰键必须每次都带上。** HID 报文里的修饰键字节是**当前键盘状态**，
       不是"按下"事件 —— 先 ``modifier_down`` 再发不带修饰键的报文，等于
       把 Shift **松开**了。实测就是这样：扫完只拿到 1 条（等于没扩选）。
       所以每一条报文都用 ``key_down(..., modifiers=LSHIFT)`` 带着 Shift。

    .. important::
       **节奏有下限，太快游戏会丢键。** 实测 20~34ms 一下（≈30 行/秒，
       系统键盘重复的上限）会漏 —— 3 条的列表只扫到 2 条；而 ``hotkey``
       默认的 10ms 按住时长也太短，游戏来不及收。现在按住 26~42ms、
       间隔 30~50ms（≈13~18 行/秒），**既明显快过"一下一下按"，又不丢**。

    .. important::
       为什么不用 ``Ctrl+A``：实测它虽然一次就选中全部（复制确实拿到全量），
       但**会把键盘焦点从列表上带走** —— 之后 ``Down`` 不生效、单击也不收敛，
       列表卡死在"全选"状态，怎么都清不掉（点空白、点列头、再按 Ctrl+A
       全试过，无效）。``Shift+Down`` 是**列表自己的范围扩选**，焦点不会跑。

       ``Shift+End`` / ``Shift+PageDown`` 也都试过，**都不扩选**（还是 1 条）。
       "真的按住不放"也试过：**我们的 HID 设备不触发系统键盘重复**
       （按住 1.2s 仍然只走一行），所以只能自己发。
    """
    time.sleep(rng.uniform(0.06, 0.12))
    for i in range(n):
        km.key_down("downarrow", Modifier.LSHIFT)
        time.sleep(rng.uniform(0.026, 0.042))
        km.key_up()
        time.sleep(rng.uniform(0.030, 0.050))
        if i and i % 20 == 0:
            time.sleep(rng.uniform(0.04, 0.1))   # 偶尔一点点波动
    human_pause(rng, (0.35, 0.7))


def collapse(client, km, row, *, rng) -> None:
    """单击一行，把选区**收成这一条**（单击 = 替换语义）。收尾用。

    .. important::
       **只做一下单击** —— 不滚回顶部、不循环、不核对。理由：

       * **不需要清空。** v3 主流程靠"第一段那次普通单击"顺势打散扫出来的
         全选（见 :meth:`ListCursor._probe`），根本不走这里。
       * **残留一条无害，流程自愈。** 下次跑的第一下普通单击就是替换语义，
         会把它冲掉。以前那个"滚动 + 单击 + Ctrl+单击 + 复制核对 + 最多 3 轮"
         的版本不但清不干净（实测连试 3 次都还剩 3 条），还额外花掉
         两次 :func:`~autobot.actions.scroll_list`（一次十几秒）。
    """
    click_row(client, km, row, rng=rng)
    human_pause(rng, (0.2, 0.5))


def park_cursor(km, win, *, rng) -> None:
    """跑完把鼠标**挪到列表中间**，别停在按钮上。

    实测踩过：鼠标停在窗口右下的「发射」按钮上时，它会**顶掉右键菜单的点击**，
    于是"清除其他结果"静默失败、列表一条没清。**只移动、不点击**。
    """
    y = win.y + ROW0_MID + 4 * ROW_H
    human_move_to(km, win.x + COL_X1 + 20, y, tolerance=8, rng=rng)


class ListCursor:
    """按**序号**操作列表的行 —— 不认行、不标定滚轮。

    **序号** = 列表从头数第几条。``Ctrl+A`` 拿到的全量名单**顺序就是它**。

    核心约定：**要动第 k 条，就先把它滚到"可见区第 0 行"，再点那个固定的 y。**
    滚了多少格不重要 —— 落点由一次**可撤销的探针**确认::

        Ctrl+单击可见区第 0 行  ->  Ctrl+C  ->  看选区多出来的那条排第几
            正是第 k 条 -> 探针本身就是"选中"，收工
            不是第 k 条 -> 再 Ctrl+单击一次撤销，按误差修正后重滚

    因为全量名单**有序**，任何被点到的行都能反查出序号 —— 于是滚动量不需要
    精确（1 格 = 2.37 行这种非整数关系也无所谓），**行号和屏幕位置也不会脱节**。
    """

    def __init__(self, client, km, win, full: list[Anomaly], *, rng):
        self.client = client
        self.km = km
        self.win = win
        self.full = full
        self.rng = rng
        self.by_ident = {e.ident: i for i, e in enumerate(full)}
        self.row0 = row_at(win, 0)
        self.at_top: int | None = None
        """可见区第 0 行 = 全量名单的第几条。``None`` = 还不知道。"""
        self.picked: list[str] = []
        """**我们确信**已选中的 ident（按点的顺序）。当"复制前"的基准用。"""

    # ---- 基础动作 ----
    def _copy(self, what: str) -> list[Anomaly] | None:
        got = copy_selection(self.km, attempts=2, rng=self.rng)
        if not got:
            print(f"    ⚠️ {what}：复制没拿到内容")
        return got

    def _click_row0(self, *, ctrl: bool) -> None:
        if ctrl:
            ctrl_click_row(self.client, self.km, self.row0, rng=self.rng)
        else:
            click_row(self.client, self.km, self.row0, rng=self.rng)
        human_pause(self.rng, (0.2, 0.45))

    def scroll_rows(self, rows: int) -> None:
        """按**行**滚。非整数（1 格 = 2.37 行），所以只是"滚个大概"。"""
        if rows == 0:
            return
        notches = -round(rows / NOTCH_ROWS)
        if notches == 0:
            notches = -1 if rows > 0 else 1
        scroll_list(self.client, self.km, self.win, notches, rng=self.rng)
        human_pause(self.rng, (0.25, 0.6))

    # ---- 探针 ----
    def _probe(self, *, collapse: bool) -> int | None:
        """点一下可见区第 0 行 + 复制，**问出它是全量名单里的第几条**。

        :param collapse: 用哪种点法 —— 这也是本流程最省事的一处设计：

            * ``True`` 用**普通单击**：选区被**替换**成这一条。多选（比如
              ``Shift+Down`` 扫到底留下的"全选"）会被**一次打散** ——
              所以**根本不需要"先清空选区"**，单击自己就把这件事做了。
            * ``False`` 用 ``Ctrl+单击``：**加选**（切换语义）。

        .. important::
           基准**取自剪贴板**，不用自己的账本。曾经拿"我以为已选中的"做差集，
           结果上一次跑残留的混进来、差出"多了 3 条"，流程当场卡住。
           真实选区只有游戏知道。
        """
        base = copy_selection(self.km, attempts=2, rng=self.rng) or []
        before = [e.ident for e in base]

        if collapse:
            click_row(self.client, self.km, self.row0, rng=self.rng)
        else:
            ctrl_click_row(self.client, self.km, self.row0, rng=self.rng)
        human_pause(self.rng, (0.2, 0.45))

        got = self._copy("探针")
        if got is None:
            return None
        after = [e.ident for e in got]
        added = [i for i in after if i not in before]
        self.picked = after

        if collapse:
            # 普通单击 = 替换：选区应当**正好**是这一条
            if len(after) != 1:
                print(f"    ⚠️ 探针：单击后选区是 {len(after)} 条，不是 1 条")
                if not after:
                    return None
            ident = after[-1]
        else:
            if len(added) != 1:
                print(f"    ⚠️ 探针：选区不是「刚好多一条」（多了 {len(added)} 条）")
                if not added:
                    return None
                ident = added[-1]
            else:
                ident = added[0]

        idx = self.by_ident.get(ident)
        if idx is None:
            print(f"    ⚠️ 探针：点到的 {ident} 不在全量名单里 —— 列表变过了？")
            return None
        self.at_top = idx
        return idx

    def undo_probe(self) -> None:
        """把刚才探针顺手选中的那一条反选掉（``Ctrl+单击`` 是切换语义）。"""
        ctrl_click_row(self.client, self.km, self.row0, rng=self.rng)
        human_pause(self.rng, (0.2, 0.45))
        got = copy_selection(self.km, attempts=2, rng=self.rng) or []
        self.picked = [e.ident for e in got]     # 以剪贴板为准

    # ---- 主流程 ----
    def select(self, ordinal: int, *, collapse: bool = False, attempts: int = 4) -> bool:
        """把第 ``ordinal`` 条**选中**（并且让它落在可见区第 0 行）。

        :param collapse: 见 :meth:`_probe`。**第一段必须传 True** ——
            那时的选区是 ``Shift+Down`` 扫出来的"全选"，普通单击一次就打散了。
            后面的段传 False（``Ctrl+单击`` 加选，不能把前面的段冲掉）。
        """
        for attempt in range(1, attempts + 1):
            if self.at_top != ordinal:
                # 滚到"它应该在可见区第 0 行"的位置（滚多少只是"大概"）
                self.scroll_rows(ordinal - (self.at_top or 0))
                if self._probe(collapse=collapse) is None:
                    return False
                if self.at_top == ordinal:
                    return True                      # 点中的正是目标 -> 已选中
                if not collapse:
                    self.undo_probe()                # 点错了 -> 撤销
                if attempt >= attempts:
                    break
                continue
            # 可见区第 0 行就是目标：再问一句确认，它已经在选区里
            if self._probe(collapse=False) is None:
                return False
            return self.at_top == ordinal

        print(f"    ❌ 试了 {attempts} 次都没能把第 {ordinal + 1} 条滚到位置上")
        return False

    def extend_down(self, n: int) -> None:
        """**纯键盘**把选区往下加 ``n`` 行（``Ctrl+Down`` = 移动并加选）。

        这是"连续一段"的主力：段首用一次 ``Ctrl+单击`` 选中，剩下的按着 Ctrl
        连按 Down 就一路加上去了 —— **一个鼠标动作都不用**，看着也最像人
        （真人就是这么按住 Ctrl 一格格往下拉的）。
        """
        for _ in range(n):
            human_key(self.km, "downarrow", Modifier.LCTRL, rng=self.rng)
            time.sleep(self.rng.uniform(0.09, 0.16))
        human_pause(self.rng, (0.25, 0.55))
        # 序号是已知的 —— 走过的这几条直接记进"已选中"
        if self.at_top is not None:
            for k in range(self.at_top + 1, self.at_top + n + 1):
                if 0 <= k < len(self.full):
                    self.picked.append(self.full[k].ident)
            self.at_top += n


def runs_of(indices: list[int]) -> list[tuple[int, int]]:
    """把序号列表切成**连续段** ``(起, 止)``。

    为什么按"段"处理：``Ctrl+Down`` 是**移动并加选** —— 所以**连续的一段可以
    纯键盘扫下来**（按住 Ctrl 连按 Down）。而 ``Ctrl+单击`` 是唯一的"加一条"
    鼠标动作。合起来就是：

        **每段只要 1 次鼠标**（落在段首），段内其余的行全部用键盘补。
    """
    out: list[tuple[int, int]] = []
    for i in sorted(indices):
        if out and i == out[-1][1] + 1:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def read_scanner_ocr(client) -> list:
    """**OCR 读扫描器名单** —— 替掉"Shift+Down 扫到底 + Ctrl+C 读剪贴板" ✓

    用户："接下来重新做异常扫描，使用OCR" -> "替换吧"

    返回的对象字段和原来**一致**（下游只用到两个 ✓）：

        .name     名字原样（`废弃的古斯塔斯老巢（难度8）`）—— matches() 用它 ✓
        .ident    身份键（原来是列表 ID，如 `OTN-952`）—— 复查比对用它 ✓

    所以**不用去动 Anomaly 类** ✗ —— 用 SimpleNamespace 顶这两个字段就够 ✓

    好处：**不动键盘、不点鼠标** ✓ 1~3 秒 ✓ 不用善后（清选择/挪光标）✓
    区域由 YOLO 现场给「scanner」整框 ✓（不写死坐标 ✗）
    """
    import types

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from scan_anomalies import read_list

    out = []
    for r in read_list(client):
        out.append(types.SimpleNamespace(name=r["名字"], ident=r["ID"] or r["名字"]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="按名字保留异常，清掉其余的（v3 键盘驱动）")
    ap.add_argument("--list", action="store_true",
                    help="只打出列表里**所有条目的完整名字**（复制用），不动游戏")
    ap.add_argument("--keep", default="",
                    help="要保留的**完整名称**（逗号分隔）。全角/半角括号、空格都会自动忽略")
    ap.add_argument("--fuzzy", action="store_true",
                    help="退回「按顺序包含」匹配。**可能命中你没想要的**，优先用完整名称")
    ap.add_argument("--yes", action="store_true", help="真做（不加就是演练）")
    args = ap.parse_args()

    patterns = [s.strip() for s in args.keep.split(",") if s.strip()]
    if not patterns and not args.list:
        print("要么给 --keep（完整名称，逗号分隔），要么用 --list 先看有哪些名字")
        return 1

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]

    if not client.capturable:
        # 最小化的窗口 **DWM 会停止合成**，任何抓屏 API 都拿不到画面，
        # 所以这里必须先把窗口还原 —— 与其让人手动点，不如自己还原。
        print("客户端最小化了 —— 自动还原…")
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        clients = find_eve_clients()          # 几何变了，重新取
        if not clients:
            print("  ❌ 还原后发现不了客户端")
            return 1
        client = clients[0]
        if not client.capturable:
            print("  ❌ 还原后还是抓不到画面 —— 手动把游戏窗口点出来再重跑")
            return 1
        print("  ✅ 已还原")

    finder = WindowFinder.load(PROFILE_DIR)
    matcher = Matcher(str(PROFILE_DIR), scales=(1.0,))
    km = JDKeyDevice()
    rng = random.Random()

    T0 = time.perf_counter()
    with input_focus(client.hwnd):
        time.sleep(0.9)
        win = locate_scanner(client, km, finder, rng=rng)
        if win is None:
            return 1
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   锚点分 {win.score:.3f}")

        anchor = row_at(win, 0)
        if not is_clickable(client, *anchor.center):
            print("  ❌ 置顶之后该点仍不属于游戏窗口 —— 点击会静默失效，中止")
            return 1

        # ---- 1. 滚到顶 + 把焦点给列表 ----
        print()
        print("滚到列表顶部…")
        scroll_list(client, km, win, TOP_NOTCHES, rng=rng)
        human_pause(rng, (0.4, 0.8))

        # 锚点：普通单击第 0 行。**替换语义** —— 无论之前选了什么，现在都是"只有它"。
        print("单击可见区第 0 行（建立基准）…")
        click_row(client, km, anchor, rng=rng)
        human_pause(rng, (0.3, 0.6))
        first = copy_selection(km, attempts=2, rng=rng)
        if not first:
            print("  ❌ 单击第 0 行后复制不到内容 —— 中止")
            return 1
        if len(first) != 1:
            # 窗口刚获得焦点时第一下单击常被吃掉，选区还是上次残留的那一片。
            # 不致命（下面 Ctrl+A 会重置、clear_selection 会清干净），但要说一声。
            print(f"  ⚠️ 单击第 0 行后选区是 {len(first)} 条 —— 这一下多半被"
                  f"「窗口刚获得焦点」吃掉了，重点一次")
            click_row(client, km, anchor, rng=rng)
            human_pause(rng, (0.3, 0.6))

        # ---- 2. Shift+Down 扫到底 + 复制：一次拿到全量名单 ----
        #
        # ⚠️ **不能用 Ctrl+A**：它虽然一次就全选（复制确实拿到全量），
        # 但会把**键盘焦点从列表上带走** —— 之后 Down 不生效、单击也不收敛，
        # 列表卡死在"全选"状态清不掉。Shift+Down 是列表自己的范围扩选，
        # 焦点不会跑。实测见 scripts/test_clear_all.py。
        if READ_BY == "ocr":
            print("OCR 读扫描器名单（不动键鼠）…")
            full = read_scanner_ocr(client)
        else:
            print("按住 Shift 连按 Down 扫到底 + 复制（一次拿全量名单）…")
            shift_sweep(client, km, FULL_SWEEP, rng=rng)
            full = copy_selection(km, attempts=3, rng=rng)
        if not full:
            print("  ❌ 扫到底 + 复制没拿到内容 —— 中止")
            collapse(client, km, anchor, rng=rng)
            return 1
        print(f"  全量名单 {len(full)} 条"
              f"        （读名单用了 {time.perf_counter() - T0:.1f}s）")

        # ---- 3. 匹配 ----
        keep_idx = [i for i, e in enumerate(full) if matches(e, patterns, fuzzy=args.fuzzy)]

        # ---- --list ----
        if args.list:
            counts: dict[str, int] = {}
            for entry in full:
                counts[entry.name] = counts.get(entry.name, 0) + 1
            print()
            print("=" * 78)
            print("列表里的完整名字（复制去给 --keep）")
            print("=" * 78)
            for name, count in counts.items():
                print(f"  {count:>2}×  {name}")
            print()
            print(f"  共 {len(full)} 条 / {len(counts)} 种")
            print()
            print("  清理选区…")
            collapse(client, km, anchor, rng=rng)
            if keep_idx:
                print(f"  要保留哪一种就照抄，例如：")
                print(f'    uv run python scripts/keep_and_clear.py '
                      f'--keep "{full[keep_idx[0]].name}"')
            return 0

        # ---- 安全阀 ----
        if not keep_idx:
            print()
            print("  ❌ 一条都没命中 —— 中止（不然「清除其他结果」会把列表清空）")
            print("     用 --list 看看列表里到底有哪些名字")
            collapse(client, km, anchor, rng=rng)
            return 1
        if len(keep_idx) == len(full):
            print("  ⚠️ 全都命中 = 没啥可清，中止")
            collapse(client, km, anchor, rng=rng)
            return 1

        ids = [full[i].ident for i in keep_idx]
        print()
        print(f"  要保留 {len(keep_idx)} 条：{'、'.join(ids)}")
        print(f"  （会清掉其余 {len(full) - len(keep_idx)} 条 —— "
              f"**被清掉的信号要重新扫描才会回来**）")

        if not args.yes:
            print()
            print("=" * 78)
            print("演练结束（没动游戏）")
            print("=" * 78)
            print("  真做时**每段只动一次鼠标**（段首 Ctrl+单击），段内其余全用键盘补：")
            for a, b in runs_of(keep_idx):
                span = f"第 {a + 1}~{b + 1} 条" if b > a else f"第 {a + 1} 条"
                keys = f"   + Ctrl+Down ×{b - a}" if b > a else ""
                print(f"    Ctrl+单击 {span:<14} {full[a].ident:<10} {full[a].name}{keys}")
            print("  然后复制核对，对上了才右键 -> 清除其他结果。")
            print()
            print("  确认无误后加 --yes 真做。")
            print()
            print("  清理选区…")
            collapse(client, km, anchor, rng=rng)
            return 0

        # ---- 4. 逐个选中 ----
        #
        # ⚠️ **不需要"先清空选区"。** 扫到底留下的"全选"由**第一段的那次普通单击**
        # 一次打散（单击 = 替换语义）。以前那个"清空选区"步骤反而是个坑：
        # 扫到底之后列表停在底部，固定的落点不在行上，清来清去都清不掉。
        cur = ListCursor(client, km, win, full, rng=rng)
        runs = runs_of(keep_idx)
        human_pause(rng, (0.3, 0.7))
        print(f"  要保留的 {len(keep_idx)} 条分成 {len(runs)} 段"
              f"（每段 1 次鼠标，段内其余全用键盘）")
        for n, (a, b) in enumerate(runs, 1):
            first, last = full[a], full[b]
            span = f"第 {a + 1}~{b + 1} 条" if b > a else f"第 {a + 1} 条"
            print(f"  [{n}/{len(runs)}] {span}   {first.ident} … {last.ident}"
                  f"   {first.name}")
            # 第一段用普通单击（顺手把"全选"打散），后面的段用 Ctrl+单击（加选）
            if not cur.select(a, collapse=(n == 1)):
                print("  ❌ 定位不到这一条 —— 中止（列表原样未动）")
                collapse(client, km, cur.row0, rng=rng)
                return 1
            if b > a:
                print(f"        段首 1 次 Ctrl+单击，其余 {b - a} 条用 Ctrl+Down 补")
                cur.extend_down(b - a)
            human_pause(rng, (0.3, 0.7))

        # ---- 5. 复制核对 ----
        print()
        print("复制核对…")
        got = copy_selection(km, attempts=3, rng=rng) or []
        got_ids = sorted(e.ident for e in got)
        if got_ids != sorted(ids):
            print(f"  ❌ 对不上！选中的是 {got_ids}")
            print(f"     期望的是   {sorted(ids)}")
            print("     列表原样未动，中止。")
            collapse(client, km, cur.row0, rng=rng)
            return 1
        print(f"  ✅ 正好是那 {len(got)} 条")

        # ---- 6. 右键 -> 清除其他结果 ----
        print()
        print("右键 -> 清除其他结果…")
        # ⚠️ **必须看返回值。** 实测有一次它静默失败（右键菜单没点到），
        # 脚本照样打印"完成"，而列表其实还是 35 条。
        park_cursor(km, win, rng=rng)     # 别让鼠标停在「发射」那种按钮上
        human_pause(rng, (0.2, 0.4))
        if not clear_others(client, km, matcher, cur.row0, rng=rng):
            print("  ❌ 没点到「清除其他结果」—— 列表原样未动")
            collapse(client, km, cur.row0, rng=rng)
            return 1
        human_pause(rng, (0.5, 1.0))

        # ---- 6. **复查**：重新读一遍列表，确认真的只剩这几条 ----
        #
        # 这是整条流程最后一句话，也是唯一能证明"游戏真的变了"的一句 ——
        # 前面的"复制核对"只证明**选区选对了**，不证明清除生效了。
        print()
        print("复查（重新读一遍列表）…")
        human_pause(rng, (0.3, 0.6))
        if READ_BY == "ocr":
            left = read_scanner_ocr(client)
        else:
            scroll_list(client, km, win, TOP_NOTCHES, rng=rng)
            human_pause(rng, (0.3, 0.6))
            click_row(client, km, anchor, rng=rng)
            human_pause(rng, (0.3, 0.6))
            shift_sweep(client, km, FULL_SWEEP, rng=rng)
            left = copy_selection(km, attempts=3, rng=rng) or []
        left_ids = sorted(e.ident for e in left)
        if left_ids != sorted(ids):
            print(f"  ❌ 复查不过：列表里还有 {len(left)} 条，不是预期的 {len(ids)} 条")
            print(f"     前几条：{'、'.join(left_ids[:8])}"
                  f"{'…' if len(left_ids) > 8 else ''}")
            collapse(client, km, anchor, rng=rng)
            return 1
        print(f"  ✅ 复查通过：列表里正好是那 {len(left)} 条")

        print()
        print("=" * 78)
        print("完成")
        print("=" * 78)
        print("  清掉选区…")
        collapse(client, km, cur.row0, rng=rng)
        park_cursor(km, win, rng=rng)
        print(f"  总耗时 {time.perf_counter() - T0:.1f}s")
        print("  剩下的是：")
        for entry in full:
            if entry.ident in ids:
                print(f"    {entry.ident:<10} {entry.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
