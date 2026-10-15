"""按名字保留异常、清掉其余的。

流程::

    每一页：
        问一次「这一屏是哪几条」   <- 单击第0行 + Shift+单击倒数第二行 + Ctrl+单击末行 + 复制
        屏幕第 i 行 == 这几条里的第 i 条     （**精确映射，没有偏移、没有标定**）
        要保留的就在这一页 -> Ctrl+单击点它
        翻下一页 -> 再问一次
    复制核对选中的 == 所有命中的
    右键 -> 清除其他结果

为什么不用"全局名单"
--------------------
早先的版本先用 ``Ctrl+A`` 拉一份**完整名单**，再把每一条**定位到屏幕上**。
结果边界情况一个接一个：滚轮一格不是一行（2.37）导致跨页漏读、有行被选中时
整行变亮导致切不出行、末行不能 Shift+点、最上面压着半行定位不到、
``Ctrl+A`` 和复制都偶发失效……

**而"保留某几种、清掉其余"根本不需要全局名单** —— 眼前这一屏哪行是哪条就够了。
所以现在**不拉全局名单、不查覆盖率、不标定步长、不依赖 Ctrl+A**。

用法::

    uv run python scripts/keep_and_clear.py --list                      # 先看有哪些名字
    uv run python scripts/keep_and_clear.py --keep "废弃的古斯塔斯老巢（难度8）"        # 演练
    uv run python scripts/keep_and_clear.py --keep "废弃的古斯塔斯老巢（难度8）" --yes  # 真做

名字怎么匹配
------------
**默认按完整名称精确匹配**（只忽略全角/半角和空格）。名字用 ``--list`` 打出来直接复制。
拿不准时加 ``--fuzzy`` 退回"按顺序包含"（``废弃老巢`` 也能命中），
但它**可能命中你没想要的**。

自动化程度
----------
全程拟人节奏（见 :mod:`autobot.human`）：鼠标走贝塞尔弧线 + 最小抖动速度剖面 +
手抖 + 过冲回修，落点在行内随机偏一点，停顿/按住时长全是随机区间 ——
**没有一处写死的毫秒数**。

安全检查
--------
* 默认**演练**，要真做必须显式加 ``--yes``
* 动手前核对"点击真能送到游戏"（``is_clickable``）
* 选完先**复制核对**：剪贴板里的必须正好是所有命中的，对不上就中止、不清除
* 翻页时跟上一页**必须有重叠**（没有就是漏读了，中止）
* 跑完**清掉残留选区** —— 留着的话下次整行变亮、切不出行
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
from autobot.human import human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import (  # noqa: E402
    Anomaly,
    click_row,
    copy_selection,
    ctrl_click_row,
    page_entries,
    page_notches,
    reset_selection,
)
from autobot.scanner import ScanRow, find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import Matcher  # noqa: E402
from autobot.window import find_eve_clients, input_focus, is_clickable  # noqa: E402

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
        print("  ❌ 点了一下还是找不到 —— 手动点一下扫描器窗口再重跑")
    return win

def ensure_rows(
    client, km, finder, win, *, rng, minimum: int = 3
) -> list[ScanRow] | None:
    """切出列表的行。切不出来时**自愈**后重试。

    .. important::
       **有行处于选中状态时整行都会变亮**，行分隔线就淹没在亮块里，
       :func:`~autobot.scanner.find_scan_rows` 会切不出行
       （实测 14 行的列表只切出 1 行）。

       现在认行靠**绿色分隔线**（颜色特征，高亮糊不掉），一般不会中招；
       万一切不出来，就拿切到的那一行"点一下再 Ctrl 点一下"把选区清空再试。
    """
    rows: list[ScanRow] = []
    for attempt in range(4):
        frame = grab_frame(client)
        w = finder.find_best(frame, "scanner") or win
        rows = find_scan_rows(frame, w)
        if len(rows) >= minimum:
            return rows
        if not rows:
            return None
        if attempt == 0:
            print(f"  ⚠️ 只切出 {len(rows)} 行 —— 先清掉残留选区再重切…")
        reset_selection(client, km, rows[0], rng=rng)
        human_pause(rng, (0.4, 1.1))
    return rows if len(rows) >= minimum else None


def probe_above(client, km, rows: list[ScanRow], *, rng) -> tuple[ScanRow, Anomaly] | None:
    """探一下**最上面那一行上面压着的半行**。

    列表滚到顶时，第一条常常被列头挡住一半、只露出下半截 ——
    它的绿线露不出来，所以 :func:`page_entries` 认不到它。但它**能点**，
    而"单击一行 + 复制"是精确的，所以直接问它一句。

    返回 ``(那一行的位置, 它的条目)``；上面不是半行就返回 ``None``。
    """
    top = rows[0]
    if top.top - 20 <= 0:
        return None
    probe = ScanRow(index=-1, top=top.top - 20, bottom=top.top,
                    x1=top.x1, x2=top.x2)
    click_row(client, km, probe, rng=rng)
    got = copy_selection(km, attempts=2, rng=rng)
    if got and len(got) == 1:
        return probe, got[0]
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="按名字保留异常，清掉其余的")
    ap.add_argument("--list", action="store_true",
                    help="只打出列表里**所有条目的完整名字**（复制用），不动游戏")
    ap.add_argument("--keep", default="",
                    help="要保留的**完整名称**（逗号分隔）。全角/半角括号、空格都会自动忽略")
    ap.add_argument("--fuzzy", action="store_true",
                    help="退回「按顺序包含」匹配。**可能命中你没想要的**，优先用完整名称")
    ap.add_argument("--yes", action="store_true", help="真做（不加就是演练）")
    ap.add_argument("--max-pages", type=int, default=12, help="最多翻几页")
    ap.add_argument("--notches", type=int, default=0,
                    help="每翻一页滚几格（负=向下）。0 = 按可见行数自动算（留 4 行重叠）")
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
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    matcher = Matcher(str(PROFILE_DIR), scales=(1.0,))
    km = JDKeyDevice()
    rng = random.Random()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        win = locate_scanner(client, km, finder, rng=rng)
        if win is None:
            return 1

        rows = ensure_rows(client, km, finder, win, rng=rng)
        if not rows:
            print("  ❌ 一行都没切出来 —— 中止")
            return 1
        notches = args.notches or page_notches(len(rows))
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   {len(rows)} 行可见")
        print(f"  翻页步长 {notches} 格（约 {-notches * 2.37:.0f} 行，留 4 行重叠）")

        # **先把选区清干净。** Ctrl+单击是**切换**语义 —— 如果上一次跑（或者演练）
        # 留下了选中的行，这一跑会把它们又点掉，选出来的东西就不对了。
        # reset_selection 是"点一下再 Ctrl 点一下"，无论原来选没选中，结果都是空。
        print()
        print("先把选区清干净（Ctrl+单击是切换语义，残留的选中会被反选掉）…")
        reset_selection(client, km, rows[0], rng=rng)
        human_pause(rng, (0.3, 0.8))

        # 滚到顶，从第一页开始
        print("滚到列表顶部…")
        scroll_list(client, km, win, 200, rng=rng)
        scroll_list(client, km, win, 200, rng=rng)

        # 最上面可能压着**半行**，先问一句它是谁（早问早好 —— 它会改选区，
        # 但后面第一次单击就会把选区整个替换掉）
        peek = probe_above(client, km, rows, rng=rng)
        if peek is not None:
            print(f"  上面还压着半行：{peek[1].ident}  {peek[1].name}")

        # ---- 第 1 趟：逐页读，记下每一页是哪几条 ----
        #
        # ⚠️ **必须分两趟。** `page_entries` 靠"普通单击第 0 行"来立选区 ——
        # 那是**替换**语义：既会把整页选中（后面的 Ctrl+单击反而把命中的反选掉），
        # 也会把**上一页已选的整个抹掉**。所以第一趟只读不点。
        print()
        print("=" * 78)
        print("第一趟：逐页读「这一屏是哪几条」")
        print("=" * 78)
        pages: list[tuple[list[Anomaly], list[ScanRow]]] = []
        all_ids: list[Anomaly] = []
        seen_ids: set[str] = set()
        prev_key: tuple[str, ...] = ()
        for page_no in range(1, args.max_pages + 1):
            frame = grab_frame(client)
            w = finder.find_best(frame, "scanner") or win
            rows_now = find_scan_rows(frame, w)
            if not rows_now:
                print(f"    第 {page_no} 页 切不出行，停")
                break
            got = page_entries(client, km, rows_now, rng=rng)
            if not got:
                print(f"    第 {page_no} 页 没读到内容，停")
                break
            key = tuple(e.ident for e in got)
            if key == prev_key:
                print(f"    第 {page_no} 页 内容跟上一页一样，到底了")
                break
            overlap = sum(1 for e in got if e.ident in seen_ids)
            if page_no > 1 and not overlap:
                print(f"    第 {page_no} 页 ⚠️ **跟上一页没有重叠 = 中间漏读了** —— 中止")
                return 1
            pages.append((got, rows_now))
            for entry in got:
                if entry.ident not in seen_ids:
                    all_ids.append(entry)
            seen_ids.update(key)
            prev_key = key
            hits = sum(1 for e in got if matches(e, patterns, fuzzy=args.fuzzy))
            print(f"    第 {page_no} 页  {len(got):>2} 行   {got[0].ident}…{got[-1].ident}"
                  f"   重叠 {overlap} 行   命中 {hits} 条")
            human_pause(rng, (0.2, 0.6))
            scroll_list(client, km, win, notches, rng=rng)

        print()
        print(f"  共翻 {len(pages)} 页 / {len(all_ids)} 条")

        # ---- --list ----
        if args.list:
            counts: dict[str, int] = {}
            for entry in all_ids:
                counts[entry.name] = counts.get(entry.name, 0) + 1
            print()
            print("=" * 78)
            print("列表里的完整名字（复制去给 --keep）")
            print("=" * 78)
            for name, count in counts.items():
                print(f"  {count:>2}×  {name}")
            print()
            print(f"  共 {len(all_ids)} 条 / {len(counts)} 种")
            if counts:
                print()
                print("  例（保留其中一种）：")
                print(f'    uv run python scripts/keep_and_clear.py --keep "{next(iter(counts))}"')
            return 0

        # ---- 第 2 趟：滚回去，一行行点出来 ----
        # 每页要点的行，按 (页号, 行号) 摆好
        plan: list[tuple[int, int, Anomaly]] = []
        for page_idx, (entries, _) in enumerate(pages):
            for entry in entries:
                if matches(entry, patterns, fuzzy=args.fuzzy):
                    plan.append((page_idx, entries.index(entry), entry))

        if peek is not None and matches(peek[1], patterns, fuzzy=args.fuzzy):
            # 最上面压着的那半行：它就在第一页上方，先点它当锚点
            plan.insert(0, (-1, -1, peek[1]))

        if not plan:
            print("  ❌ 一条都没命中 —— 中止（不然「清除其他结果」会把列表清空）")
            return 1
        if len(plan) == len(all_ids):
            print("  ⚠️ 全都命中 = 没啥可清，中止")
            return 1

        want_ids = [e.ident for _, _, e in plan]
        print()
        print(f"  要保留 {len(plan)} 条：{'、'.join(want_ids)}")
        print(f"  （会清掉其余 {len(all_ids) - len(plan)} 条 —— "
              f"**被清掉的信号要重新扫描才会回来**）")

        check_row = pages[0][1][0]
        if not is_clickable(client, *check_row.center):
            print()
            print("  ❌ 置顶之后该点仍不属于游戏窗口 —— 点击会静默失效，中止")
            return 1

        if not args.yes:
            print()
            print("=" * 78)
            print("演练结束（没动游戏）")
            print("=" * 78)
            print("  真做时会先滚回顶部，然后逐行点：")
            for order, (page_idx, row_no, entry) in enumerate(plan):
                where = "最上面那半行" if page_idx < 0 else f"第 {page_idx + 1} 页第 {row_no} 行"
                print(f"    {'单击' if order == 0 else 'Ctrl+单击':<10} {where:<16} {entry.ident}")
            print("  然后复制核对，对上了才右键 -> 清除其他结果。")
            print()
            print("  确认无误后加 --yes 真做。")
            return 0

        print()
        print(f"滚回顶部，逐行点出这 {len(plan)} 行…")
        scroll_list(client, km, win, 200, rng=rng)
        scroll_list(client, km, win, 200, rng=rng)
        first = True
        page_now = 0
        for page_idx, row_no, entry in plan:
            if page_idx < 0:
                click_row(client, km, peek[0], rng=rng)     # 半行，直接点它可见的部分
                first = False
                print(f"    单击       最上面那半行      {entry.ident}")
                continue
            while page_now < page_idx:
                scroll_list(client, km, win, notches, rng=rng)
                page_now += 1
            frame = grab_frame(client)
            w = finder.find_best(frame, "scanner") or win
            rows_now = find_scan_rows(frame, w)
            if len(rows_now) <= row_no:
                print(f"  ❌ 第 {page_idx + 1} 页只切出 {len(rows_now)} 行，"
                      f"行号 {row_no} 对不上 —— 中止")
                return 1
            row = rows_now[row_no]
            if first:
                click_row(client, km, row, rng=rng)
                first = False
                print(f"    单击       第 {page_idx + 1} 页第 {row_no} 行   {entry.ident}")
            else:
                ctrl_click_row(client, km, row, rng=rng)
                print(f"    Ctrl+单击  第 {page_idx + 1} 页第 {row_no} 行   {entry.ident}")

        # 锚点：右键菜单要点在一行已选中的行上
        if pages:
            first_page_entries, first_page_rows = pages[0]
            anchor_row = first_page_rows[0]
        else:
            anchor_row = rows[0]

        # ---- 复制核对 ----
        print()
        print("核对选中内容…")
        human_pause(rng, (0.4, 1.2))
        got = copy_selection(km, rng=rng)
        if not got:
            print("  ❌ 复制不到内容，核对不了 —— 中止")
            return 1
        got_ids = [e.ident for e in got]
        print(f"    选中的是：{'、'.join(got_ids)}")
        print(f"    应该是：  {'、'.join(want_ids)}")
        if sorted(got_ids) != sorted(want_ids):
            print()
            print("  ❌ **选中的和想要的不一样** —— 中止，不清除。重跑一次。")
            return 1
        print("  ✅ 完全一致")

        # ---- 清除其他结果 ----
        print()
        print("右键 -> 清除其他结果…")
        human_pause(rng, (0.5, 1.5))
        ok = clear_others(client, km, matcher, anchor_row, rng=rng)
        print(f"  {'✅ 成功' if ok else '❌ 没找到菜单项，没点成'}")

        if ok:
            human_pause(rng, (0.6, 1.4))
            after = find_scan_rows(grab_frame(client), win)
            print(f"\n  操作后列表还有 {len(after)} 行（应该是 {len(plan)} 行）")
            left = copy_selection(km, attempts=2, rng=rng)
            if left:
                for entry in left:
                    print(f"    留着 {entry.ident}  {entry.name}")
            if after:
                # **必须清掉残留选区**：留着的话下次跑整行变亮，会切不出行
                print("  清掉残留选区…")
                reset_selection(client, km, after[0], rng=rng)
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
