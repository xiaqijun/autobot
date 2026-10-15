"""按名字保留异常、清掉其余的 —— 走剪贴板读列表，不用识图。

流程::

    逐页问"这一页是哪几条" -> 拼出全量 -> 按名字挑 -> 选中它们 -> 右键 -> 清除其他结果

相比上一版（``select_and_clear.py``，靠模板匹配认站点类型）的好处：

* **零误判** —— 名字是从游戏里复制出来的原文，不是"猜出来的"
* **不用维护模板库** —— 有多少种异常都无所谓，换区域也不用重新标
* **不受 UI 缩放影响**

为什么不靠 ``Ctrl+A``
---------------------
``Ctrl+A`` + 复制确实能一次拿到**完整列表**（连没显示出来的行也拿到），
但实测它**偶尔不生效**（复制出来的只有刚点的那一行）。整个流程压在一次按键上太脆。

而 ``单击第0行 + Shift+单击末行 + 复制`` 每次都**正好返回可见行数**（实测 14 行 -> 14 条），
稳得多。逐页问一遍，拼起来就是全量，还顺便拿到了"每条在第几页第几行"——
这正是后面要点它时需要的东西。所以干脆不用 ``Ctrl+A``。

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
所以选区永远只有一段。要保留的如果分成不相邻的几段（比如还想留 ``隐秘老巢``），
本脚本会**拒绝执行**并告诉你分成了几段，免得手一抖把中间不想要的也留下。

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
    plan_runs,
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
    win: "UiWindow",  # noqa: F821
    *,
    max_pages: int,
    notches: int,
    verbose: bool = True,
) -> list[tuple[list[Anomaly], list[ScanRow]]]:
    """**逐页问**"这一页是哪几条"，返回 ``[(条目, 行), ...]``（按页顺序）。

    每页用 ``page_entries``（单击第0行 + Shift+单击末行 + 复制）。
    实测返回条数**正好等于可见行数**，所以页偏移是精确的。

    :param notches: 每翻一页滚几格（负=向下）。**默认比一屏略少**，
        让前后两页有重叠 —— 这样"一段目标正好卡在页边界上"也能在
        某一页里完整看到。

    .. note::
       每页都会把整页选中一次，但真正的选择放在最后做，所以无所谓。
    """
    scroll_list(client, km, win, 200)
    scroll_list(client, km, win, 200)

    pages: list[tuple[list[Anomaly], list[ScanRow]]] = []
    seen: set[tuple[str, ...]] = set()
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
        if key in seen:
            break                       # 滚不动了（到底了，或者滚动没生效）
        seen.add(key)
        pages.append((got, rows))
        if verbose:
            print(f"    第 {len(pages)} 页  {len(got):>2} 行   {got[0].ident}…{got[-1].ident}"
                  f"   {shorten(got[0].name)} … {shorten(got[-1].name)}")

        st = read_scrollbar(frame, w, rows)
        if st is not None and st.at_bottom:
            break
        scroll_list(client, km, w, notches)
    return pages


def main() -> int:
    ap = argparse.ArgumentParser(description="按名字保留异常，清掉其余的")
    ap.add_argument("--keep", required=True,
                    help="要保留的名字（逗号分隔）。**按顺序包含**匹配 —— "
                         "输入「废弃老巢」就能命中「废弃的古斯塔斯老巢（难度8）」")
    ap.add_argument("--yes", action="store_true", help="真做（不加就是演练）")
    ap.add_argument("--max-pages", type=int, default=8, help="最多翻几页")
    ap.add_argument("--notches", type=int, default=-10,
                    help="每翻一页滚几格（负=向下）。默认 -10 比一屏略少，"
                         "让前后两页**有重叠**，免得目标正好卡在页边界上被跳过")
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
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   {len(rows)} 行可见")

        # ---- 1 逐页读 ----
        print()
        print("逐页读列表（每页都问一次「这一页是哪几条」）…")
        pages = scan_pages(client, km, finder, win,
                           max_pages=args.max_pages, notches=args.notches)
        if not pages:
            print("  ❌ 一页都没读到")
            return 1

        # 拼出全量（页之间有重叠，按信号 ID 去重，顺序保留）
        order: list[Anomaly] = []
        seen_ids: set[str] = set()
        located: dict[str, tuple[int, int]] = {}      # 信号 ID -> (页号, 页内行号)
        for page_no, (entries, _rows) in enumerate(pages):
            for row_no, entry in enumerate(entries):
                located.setdefault(entry.ident, (page_no, row_no))
                if entry.ident not in seen_ids:
                    seen_ids.add(entry.ident)
                    order.append(entry)
        print(f"  ✅ 共 {len(order)} 条（翻了 {len(pages)} 页）")

        # ---- 2 按名字挑 ----
        want = [i for i, e in enumerate(order)
                if any(is_subsequence(p, e.name) for p in patterns)]
        print()
        print("=" * 78)
        print(f"按名字匹配「{'、'.join(patterns)}」")
        print("=" * 78)
        print(f"  {'#':>3}  {'信号':<9} {'名字':<30} {'页':>2} {'行':>3}  处理")
        print("  " + "-" * 66)
        for i, entry in enumerate(order):
            keep = i in want
            page_no, row_no = located.get(entry.ident, (-1, -1))
            print(f"  {i:>3}  {entry.ident:<9} {shorten(entry.name, 28):<30} "
                  f"{page_no + 1:>2} {row_no:>3}  {'**保留**' if keep else '清除'}")
        print()
        print(f"  命中 {len(want)} 条："
              f"{'、'.join(order[i].ident for i in want) or '（一条都没有）'}")

        if not want:
            print()
            print("  ❌ 一条都没命中 —— 中止（不然「清除其他结果」会把列表清空）")
            return 1
        if len(want) == len(order):
            print()
            print("  ⚠️ 全都命中 = 没啥可清，中止")
            return 1

        # ---- 3 分段检查 ----
        runs = plan_runs(want)
        print()
        if len(runs) > 1:
            print(f"  ⚠️ 命中的是 **{len(runs)} 段**，但它们不相邻：")
            for start, end in runs:
                print(f"      #{start}~#{end}  " +
                      "、".join(order[i].ident for i in range(start, end + 1)))
            print()
            print("  实测普通单击会把选区整个替换掉、Shift+单击只能从锚点连一段，")
            print("  所以**选区永远只有一段** —— 硬选的话中间不想要的也会被留下。")
            print("  -> 中止。要么 --keep 只给一段，要么分几次做。")
            return 1
        run_start, run_end = runs[0]

        # ---- 4 找一页能完整容纳这一段（页之间有重叠，一般都能找到）----
        target: tuple[int, int, int] | None = None    # (页号, 起始行, 结束行)
        for page_no, (entries, _rows) in enumerate(pages):
            ids = [e.ident for e in entries]
            start_id, end_id = order[run_start].ident, order[run_end].ident
            if start_id in ids and end_id in ids:
                first, last = ids.index(start_id), ids.index(end_id)
                if first >= 0 and last >= first:
                    target = (page_no, first, last)
                    break
        if target is None:
            print()
            print("  ❌ 没有任何一页能**完整**容纳这一段（跨页太长）")
            print("     把滚动位置调一下再跑，或者手动选")
            return 1
        page_no, first_row_no, last_row_no = target
        print(f"  命中的是一整段：全量第 {run_start}~{run_end} 条 ✅")
        print(f"  它完整落在**第 {page_no + 1} 页**的第 {first_row_no}~{last_row_no} 行")

        start_row = pages[page_no][1][first_row_no]
        end_row = pages[page_no][1][last_row_no]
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

        # ---- 5 滚到那一页并选中 ----
        print()
        print(f"滚到第 {page_no + 1} 页…")
        scroll_list(client, km, win, 200)
        scroll_list(client, km, win, 200)
        for _ in range(page_no):
            scroll_list(client, km, win, args.notches)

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

        # ---- 6 复制核对 ----
        print("  核对选中内容…")
        picked = copy_selection(km)
        if not picked:
            print("  ❌ 复制不到内容，核对不了 —— 中止")
            return 1
        picked_ids = [e.ident for e in picked]
        want_ids = [order[i].ident for i in want]
        print(f"    选中的是：{'、'.join(picked_ids)}")
        print(f"    应该是：  {'、'.join(want_ids)}")
        if picked_ids != want_ids:
            print()
            print("  ❌ **选中的和想要的不一样** —— 中止，不清除。")
            print("     （列表可能在翻页期间变过，重跑一次）")
            return 1
        print("  ✅ 完全一致")

        # ---- 7 清除其他结果 ----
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
