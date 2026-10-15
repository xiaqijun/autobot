"""按名字保留异常、清掉其余的 —— 走剪贴板读列表，不用识图。

流程::

    读完整名单（Ctrl+A，重试到条数合理）
      -> 逐页问"这一页是哪几条"（跟上一页必须有重叠）
      -> 拼出全量 -> **核对覆盖率：完整名单里每一条都要在某页里找到**
      -> 按名字挑 -> 选中它们 -> 复制核对 -> 右键 -> 清除其他结果

相比上一版（``select_and_clear.py``，靠模板匹配认站点类型）的好处：

* **零误判** —— 名字是从游戏里复制出来的原文，不是"猜出来的"
* **不用维护模板库** —— 有多少种异常都无所谓，换区域也不用重新标
* **不受 UI 缩放影响**

⚠️ 为什么要有"覆盖率检查"
-------------------------
第一版翻页用了"一屏 14 行 ≈ 滚 14 格"这个**从来没验证过的假设**。
实测**一格滚轮走 2.37 行**，所以滚 10 格走了 24 行 —— 一屏才 14 行，
**每翻一页漏掉 10 行**。当时漏读了 8 条，其中包括用户要找的 3 个
「废弃的古斯塔斯老巢（难度8）」；它们没被读到 -> 没被选中 ->
跟着"其他结果"一起被「清除其他结果」清掉了。

所以现在三道防线：

1. **翻页步长按实测比例算**（:func:`autobot.roster.page_notches`），留 4 行重叠
2. **每页查重叠** —— 跟上一页没有任何重叠就是有空档，**直接中止**
3. **动手前查覆盖率** —— 完整名单里每一条都必须落在某一页上，
   少一条就中止（这条才是真正的兜底，前两条只是让它别失败）

用法::

    # 先演练：只列表格和计划，不动游戏
    uv run python scripts/keep_and_clear.py --keep 废弃老巢

    # 确认无误后真做
    uv run python scripts/keep_and_clear.py --keep 废弃老巢 --yes

名字怎么匹配
------------
**按顺序包含**（子序列），而不是要求原文子串。因为游戏里叫
``废弃的古斯塔斯老巢（难度8）``，而你习惯输入 ``废弃老巢`` ——
它不是原文子串，但这些字都按顺序出现，所以算命中::

    废弃老巢  ->  ✅ 废弃的古斯塔斯老巢（难度8）
              ->  ❌ 废弃的古斯塔斯据点          （没有「老巢」）
              ->  ❌ 废弃的古斯塔斯集会点（难度6） （没有「老巢」）
              ->  ❌ 荒废的古斯塔斯老巢（难度8）   （没有「弃」）
              ->  ❌ 隐秘的古斯塔斯老巢（难度8）   （没有「废」）

一次只能保留**一段**
-------------------
实测：``Shift``+单击是"从锚点连到这里"，而普通单击会把选区**整个替换掉** ——
所以选区永远只有一段。要保留的如果分成不相邻的几段，本脚本会**拒绝执行**
并告诉你分成了几段。

安全检查
--------
* 默认**演练**，要真做必须显式加 ``--yes``
* 动手前核对"点击真能送到游戏"（``is_clickable``）
* 选完先**复制核对**：剪贴板里的必须正好是要保留的那几条，
  对不上就中止，不执行清除
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")

from autobot.actions import clear_others, grab_frame, scroll_list  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import (  # noqa: E402
    Anomaly,
    copy_selection,
    page_entries,
    page_notches,
    plan_runs,
    read_all,
    select_range,
)
from autobot.scanner import ScanRow, find_scan_rows, read_scrollbar  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import Matcher  # noqa: E402
from autobot.window import find_eve_clients, input_focus, is_clickable  # noqa: E402

PROFILE_DIR = Path("ui_profiles")


def is_subsequence(pattern: str, text: str) -> bool:
    """``pattern`` 的字符是不是**按顺序**都出现在 ``text`` 里。"""
    it = iter(text)
    return all(ch in it for ch in pattern)


def shorten(text: str, width: int = 26) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def scan_pages(
    client,
    km,
    finder,
    win,
    *,
    max_pages: int,
    notches: int,
    expected: set[str] | None = None,
    verbose: bool = True,
) -> tuple[list[tuple[list[Anomaly], list[ScanRow]]], list[int]]:
    """**逐页问**"这一页是哪几条"，一直翻到**覆盖完整名单**为止。

    :param expected: 完整名单的全部信号 ID。给了就**以它为准决定何时停**。
    :return: ``(页列表, 有空档的页号列表)``。页列表是 ``[(条目, 行), ...]``。
        "空档"= 这一页跟前面读到的**没有任何重叠** —— 中间漏了内容。

    每页用 ``page_entries``（单击第0行 + Shift+单击末行 + 复制）。
    实测返回条数**正好等于可见行数**，所以页偏移是精确的。

    .. important::
       **不要拿滚动条的 ``at_bottom`` 当停止条件。** 实测它在这里不可靠 ——
       曾经把 34 条的列表估成"共 2 行"，于是翻到第 3 页就以为到底了，
       少读 2 条，最后被「清除其他结果」顺手清掉。
       现在的停止条件是"**完整名单里的每一条都见过了**"，滚动条只是提示。
    """
    scroll_list(client, km, win, 200)
    scroll_list(client, km, win, 200)

    pages: list[tuple[list[Anomaly], list[ScanRow]]] = []
    gaps: list[int] = []
    seen: set[str] = set()
    prev_key: tuple[str, ...] = ()
    for _ in range(max_pages):
        frame = grab_frame(client)
        w = finder.find_best(frame, "scanner") or win
        rows = find_scan_rows(frame, w)
        if not rows:
            break
        got = page_entries(client, km, rows)
        if not got:
            if verbose:
                print("    ⚠️ 这一页没读到内容，停下")
            break

        key = tuple(e.ident for e in got)
        if key == prev_key:
            break                       # 滚不动了（到底了，或者滚动没生效）

        ids = list(key)
        overlap = [i for i in ids if i in seen]
        gap = bool(pages) and not overlap
        if gap:
            gaps.append(len(pages))

        if verbose:
            note = "  ⚠️ **跟前面没有重叠 = 中间漏读了**" if gap else \
                   f"  重叠 {len(overlap)} 行"
            print(f"    第 {len(pages) + 1} 页  {len(got):>2} 行   "
                  f"{got[0].ident}…{got[-1].ident}{note}")

        pages.append((got, rows))
        seen.update(ids)
        prev_key = key

        if expected is not None and expected <= seen:
            if verbose:
                print(f"    ✅ 完整名单 {len(expected)} 条已全部见到，不用再翻")
            break
        scroll_list(client, km, w, notches)
    return pages, gaps


def main() -> int:
    ap = argparse.ArgumentParser(description="按名字保留异常，清掉其余的")
    ap.add_argument("--keep", required=True,
                    help="要保留的名字（逗号分隔）。**按顺序包含**匹配 —— "
                         "输入「废弃老巢」就能命中「废弃的古斯塔斯老巢（难度8）」")
    ap.add_argument("--yes", action="store_true", help="真做（不加就是演练）")
    ap.add_argument("--max-pages", type=int, default=12, help="最多翻几页")
    ap.add_argument("--notches", type=int, default=0,
                    help="每翻一页滚几格（负=向下）。0 = **按可见行数自动算**"
                         "（留 4 行重叠），一般不用手填")
    args = ap.parse_args()

    patterns = [s.strip() for s in args.keep.split(",") if s.strip()]
    if not patterns:
        print("--keep 是空的")
        return 1

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    matcher = Matcher(str(PROFILE_DIR), scales=(1.0,))
    km = JDKeyDevice()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口 —— 游戏里把它打开")
            return 1
        rows = find_scan_rows(frame, win)
        if len(rows) < 3:
            print(f"只切出 {len(rows)} 行，太少，中止")
            return 1
        st = read_scrollbar(frame, win, rows)
        est = st.estimated_total if (st and st.scrollable) else float(len(rows))
        notches = args.notches or page_notches(len(rows))
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   {len(rows)} 行可见")
        print(f"  滚动条估算共 {est:.0f} 行   翻页步长 {notches} 格"
              f"（约 {-notches * 2.37:.0f} 行，留 4 行重叠）")

        # ---- 1 完整名单 ----
        print()
        print("读完整名单（Ctrl+A + 复制，重试到条数合理）…")
        roster = read_all(client, km, rows, expect=est)
        if not roster:
            print("  ❌ 没读到。可能列表是空的、或者这一屏点不中")
            return 1
        print(f"  ✅ {len(roster)} 条（可见 {len(rows)} 行）")

        # ---- 2 逐页定位 ----
        print()
        print("逐页定位（每页问一次「这一页是哪几条」，跟上一页必须有重叠）…")
        pages, gaps = scan_pages(client, km, finder, win,
                                 max_pages=args.max_pages, notches=notches,
                                 expected={e.ident for e in roster})
        if not pages:
            print("  ❌ 一页都没读到")
            return 1
        if gaps:
            print()
            print(f"  ❌ 第 {', '.join(str(g + 1) for g in gaps)} 页跟前面**没有重叠** ——"
                  f" 中间漏读了内容。中止。")
            print("     调小步长重试：--notches " + str(max(1, -notches) - 2))
            return 1

        # 拼出全量（页之间有重叠，按信号 ID 去重，顺序保留）
        order: list[Anomaly] = []
        seen_ids: set[str] = set()
        located: dict[str, tuple[int, int]] = {}
        for page_no, (entries, _rows) in enumerate(pages):
            for row_no, entry in enumerate(entries):
                located.setdefault(entry.ident, (page_no, row_no))
                if entry.ident not in seen_ids:
                    seen_ids.add(entry.ident)
                    order.append(entry)
        print(f"  ✅ 翻页共看到 {len(order)} 条")

        # ---- 3 覆盖率检查（真正的兜底）----
        print()
        print("=" * 78)
        print("覆盖率检查：完整名单里的每一条，都要在翻过的页里找到")
        print("=" * 78)
        missing = [e for e in roster if e.ident not in seen_ids]
        print(f"  完整名单 {len(roster)} 条   翻页看到 {len(order)} 条   "
              f"对不上 {len(missing)} 条")
        if missing:
            print()
            print("  ❌ **有条目没在翻页里出现** —— 说明翻页漏读了，中止。")
            for entry in missing:
                print(f"       {entry.ident:<9} {entry.name}")
            print()
            print("  （这正是第一版的 bug：步长按没验证过的假设算，"
                  "每页漏掉 10 行，")
            print("    漏掉的那些没被选中，最后跟着「清除其他结果」一起被清掉了）")
            return 1
        print("  ✅ 一条不漏")

        # 以完整名单为准（顺序、条数都信它），位置从翻页结果里取
        roster = list(roster)

        # ---- 4 按名字挑 ----
        want = [i for i, e in enumerate(roster)
                if any(is_subsequence(p, e.name) for p in patterns)]
        print()
        print("=" * 78)
        print(f"按名字匹配「{'、'.join(patterns)}」")
        print("=" * 78)
        print(f"  {'#':>3}  {'信号':<9} {'名字':<30} {'页':>2} {'行':>3}  处理")
        print("  " + "-" * 66)
        for i, entry in enumerate(roster):
            keep = i in want
            page_no, row_no = located.get(entry.ident, (-1, -1))
            print(f"  {i:>3}  {entry.ident:<9} {shorten(entry.name, 28):<30} "
                  f"{page_no + 1:>2} {row_no:>3}  {'**保留**' if keep else '清除'}")
        print()
        print(f"  命中 {len(want)} 条："
              f"{'、'.join(roster[i].ident for i in want) or '（一条都没有）'}")

        if not want:
            print()
            print("  ❌ 一条都没命中 —— 中止（不然「清除其他结果」会把列表清空）")
            return 1
        if len(want) == len(roster):
            print()
            print("  ⚠️ 全都命中 = 没啥可清，中止")
            return 1

        # ---- 5 分段检查 ----
        runs = plan_runs(want)
        print()
        if len(runs) > 1:
            print(f"  ⚠️ 命中的是 **{len(runs)} 段**，但它们不相邻：")
            for start, end in runs:
                print(f"      #{start}~#{end}  " +
                      "、".join(roster[i].ident for i in range(start, end + 1)))
            print()
            print("  实测普通单击会把选区整个替换掉、Shift+单击只能从锚点连一段，")
            print("  所以**选区永远只有一段** —— 硬选的话中间不想要的也会被留下。")
            print("  -> 中止。要么 --keep 只给一段，要么等「多段支持」做好。")
            return 1
        run_start, run_end = runs[0]

        # ---- 6 找一页能完整容纳这一段 ----
        target: tuple[int, int, int] | None = None
        for page_no, (entries, _rows) in enumerate(pages):
            ids = [e.ident for e in entries]
            start_id, end_id = roster[run_start].ident, roster[run_end].ident
            if start_id in ids and end_id in ids:
                first, last = ids.index(start_id), ids.index(end_id)
                if last >= first:
                    target = (page_no, first, last)
                    break
        if target is None:
            print()
            print("  ❌ 没有任何一页能**完整**容纳这一段")
            return 1
        page_no, first_row_no, last_row_no = target
        print(f"  命中的是一整段：全量第 {run_start}~{run_end} 条 ✅")
        print(f"  它完整落在**第 {page_no + 1} 页**的第 {first_row_no}~{last_row_no} 行")
        print(f"  （会清掉其余 {len(roster) - len(want)} 条 —— "
              f"**被清掉的信号要重新扫描才会回来**）")

        start_row = pages[page_no][1][first_row_no]
        if not is_clickable(client, *start_row.center):
            print()
            print("  ❌ 置顶之后该点仍不属于游戏窗口 —— 点击会静默失效，中止")
            return 1

        if not args.yes:
            print()
            print("=" * 78)
            print("演练结束（没动游戏）")
            print("=" * 78)
            print(f"  真做时会：滚到第 {page_no + 1} 页，单击第 {first_row_no} 行、"
                  f"Shift+单击第 {last_row_no} 行，")
            print("  复制核对选中内容，然后右键 -> 清除其他结果。")
            print()
            print("  确认无误后加 --yes 真做。")
            return 0

        # ---- 7 滚到那一页并选中 ----
        print()
        print(f"滚到第 {page_no + 1} 页…")
        scroll_list(client, km, win, 200)
        scroll_list(client, km, win, 200)
        for _ in range(page_no):
            scroll_list(client, km, win, notches)

        frame = grab_frame(client)
        w = finder.find_best(frame, "scanner") or win
        rows_now = find_scan_rows(frame, w)
        need = max(first_row_no, last_row_no)
        if len(rows_now) <= need:
            print(f"  ❌ 现在只切出 {len(rows_now)} 行，行号 {need} 对不上 —— 中止")
            return 1

        start_row = rows_now[first_row_no]
        end_row = rows_now[last_row_no]
        print(f"  单击第 {start_row.index} 行、Shift+单击第 {end_row.index} 行…")
        select_range(client, km, start_row, end_row)

        # ---- 8 复制核对 ----
        print("  核对选中内容…")
        picked = copy_selection(km)
        if not picked:
            print("  ❌ 复制不到内容，核对不了 —— 中止")
            return 1
        picked_ids = [e.ident for e in picked]
        want_ids = [roster[i].ident for i in want]
        print(f"    选中的是：{'、'.join(picked_ids)}")
        print(f"    应该是：  {'、'.join(want_ids)}")
        if picked_ids != want_ids:
            print()
            print("  ❌ **选中的和想要的不一样** —— 中止，不清除。")
            print("     （列表可能在翻页期间变过，重跑一次）")
            return 1
        print("  ✅ 完全一致")

        # ---- 9 清除其他结果 ----
        print()
        print("右键 -> 清除其他结果…")
        ok = clear_others(client, km, matcher, start_row)
        print(f"  {'✅ 成功' if ok else '❌ 没找到菜单项，没点成'}")

        if ok:
            time.sleep(0.8)
            after = find_scan_rows(grab_frame(client), win)
            print(f"\n  操作后列表还有 {len(after)} 行（应该是 {len(want)} 行）")
            left = copy_selection(km, attempts=2)
            if left:
                for entry in left:
                    print(f"    留着 {entry.ident}  {entry.name}")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
