"""量一下"滚轮一格 = 列表走几行"，以及翻页到底有没有漏读。

为什么必须量
------------
``keep_and_clear.py`` 默认 ``--notches -10``，因为老代码里写着"一屏 14 行 ≈ 滚 14 格"。
**这个假设从来没验证过。** 结果实测漏读了 8 条（含用户要找的 3 个「废弃的古斯塔斯老巢」），
而"清除其他结果"把它们连同其他的一起清掉了。

这个脚本做两件事：

1. **量准**：从顶页开始，滚 K 格后看第一行变成了完整名单的第几条 -> 得到"格 -> 行"的比例
2. **查漏**：按当前默认的翻页方式走一遍，把每页读到的条目拼起来，
   跟 ``Ctrl+A`` 拿到的完整名单对比 —— **少了哪些，直接列出来**

``Ctrl+A`` 那次偶尔会失败（复制出来只有刚点的那一行），所以这里**重试到条数合理为止**，
并且跟滚动条估算的总行数交叉核对。
"""

from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame, scroll_list  # noqa: E402
from autobot.clipboard import read_text, write_text  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.roster import click_row, copy_selection, page_entries  # noqa: E402
from autobot.scanner import find_scan_rows, read_scrollbar  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"
LCTRL = Modifier.LCTRL


def read_full(client, km, rows, *, expect: int, tries: int = 8):
    """读完整名单。**重试到条数合理为止** —— Ctrl+A 偶尔会失效。"""
    click_row(client, km, rows[1])
    best: list[tuple[str, str]] = []
    for attempt in range(tries):
        km.hotkey("a", modifiers=LCTRL)
        time.sleep(0.45)
        got = copy_selection(km, attempts=2)
        names = [(e.ident, e.name) for e in got] if got else []
        if len(names) > len(best):
            best = names
        if len(names) >= expect * 0.9:
            return names, attempt + 1
        time.sleep(0.4)
    return best, tries


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    km = JDKeyDevice()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(frame, win)
        st = read_scrollbar(frame, win, rows)
        total_est = st.estimated_total if st else float("nan")
        print(f"可见 {len(rows)} 行   滚动条估算共 {total_est:.1f} 行")
        if st is not None and st.scrollable:
            print(f"  （滑块 {st.thumb_len}/{st.track_len}px = {st.visible_ratio * 100:.0f}%）")

        # 滚到顶
        scroll_list(client, km, win, 200)
        scroll_list(client, km, win, 200)

        # ---- 完整名单（重试到合理为止）----
        print()
        print("=" * 78)
        print("① 读完整名单（Ctrl+A，重试到条数合理）")
        print("=" * 78)
        expect = int(total_est) if st and st.scrollable else len(rows)
        full, used = read_full(client, km, rows, expect=expect)
        print(f"  {used} 次尝试后拿到 {len(full)} 条（滚动条估算 {expect} 行）")
        for i, (ident, name) in enumerate(full):
            print(f"    {i:>3}  {ident:<9} {name}")
        if not full:
            print("  ❌ 一条都没读到")
            return 1
        index_of = {ident: i for i, (ident, _) in enumerate(full)}

        # ---- 量"格 -> 行" ----
        print()
        print("=" * 78)
        print("② 滚轮一格 = 列表走几行？")
        print("=" * 78)
        print(f"  {'滚格数':>6}  {'第一行变成':<28} {'相当于走了几行':>14}")
        print("  " + "-" * 56)
        samples: list[tuple[int, int]] = []
        for notches in (1, 2, 3, 5, 8, 10, 14):
            scroll_list(client, km, win, 200)      # 先回顶
            scroll_list(client, km, win, 200)
            if notches:
                scroll_list(client, km, win, -notches)
            frame = grab_frame(client)
            w = finder.find_best(frame, "scanner") or win
            now = find_scan_rows(frame, w)
            got = page_entries(client, km, now)
            if not got:
                print(f"  {notches:>6}  （没读到）")
                continue
            first = got[0].ident
            where = index_of.get(first)
            if where is None:
                print(f"  {notches:>6}  {first:<28} （不在完整名单里）")
                continue
            print(f"  {notches:>6}  {first:<28} {where:>14}")
            if notches:
                samples.append((notches, where))
        if samples:
            import statistics
            ratios = [w / n for n, w in samples]
            print()
            print(f"  实测比例：{', '.join(f'{r:.2f}' for r in ratios)} 行/格")
            print(f"  中位数 **{statistics.median(ratios):.2f} 行/格**")
            print(f"  -> 一屏 {len(rows)} 行大约要滚 "
                  f"**{len(rows) / statistics.median(ratios):.0f} 格**")
            print(f"  -> 现在脚本默认的 -10 格，实际走了约 "
                  f"**{10 * statistics.median(ratios):.0f} 行**")

        # ---- 按当前默认翻页，查漏 ----
        print()
        print("=" * 78)
        print("③ 按 --notches -10 翻页，跟完整名单对比")
        print("=" * 78)
        scroll_list(client, km, win, 200)
        scroll_list(client, km, win, 200)
        seen_order: list[str] = []
        seen_set: set[str] = set()
        for page in range(8):
            frame = grab_frame(client)
            w = finder.find_best(frame, "scanner") or win
            now = find_scan_rows(frame, w)
            st_now = read_scrollbar(frame, w, now)
            got = page_entries(client, km, now)
            if not got:
                break
            ids = [e.ident for e in got]
            overlap = [i for i in ids if i in seen_set]
            fresh = [i for i in ids if i not in seen_set]
            print(f"    第 {page + 1} 页  {ids[0]}…{ids[-1]}   "
                  f"跟前面重叠 {len(overlap)} 行，新增 {len(fresh)} 行"
                  + ("   ⚠️ **没有重叠 = 中间漏读了**" if page and not overlap else ""))
            for i in fresh:
                seen_set.add(i)
                seen_order.append(i)
            if st_now is not None and st_now.at_bottom:
                print("    （到底了）")
                break
            scroll_list(client, km, win, -10)

        print()
        print(f"  翻页读到 {len(seen_order)} 条，完整名单 {len(full)} 条")
        missing = [ident for ident, _ in full if ident not in seen_set]
        if missing:
            print(f"  ❌ **漏读了 {len(missing)} 条**：")
            for ident in missing:
                name = next(n for i, n in full if i == ident)
                print(f"       {ident:<9} {name}")
        else:
            print("  ✅ 一条不漏")
        return 0


if __name__ == "__main__":
    sys.exit(main())
