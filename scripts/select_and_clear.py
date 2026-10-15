"""在扫描器里选出要刷的异常，然后清掉其余的。

流程（就是你要的那四步）::

    读行 -> 识别站点类型 -> Ctrl+单击多选要保留的 -> 右键 -> 清除其他结果

用法::

    # 先演练：只显示会选哪些行，**不动游戏**
    uv run python scripts/select_and_clear.py --keep 废弃老巢,隐秘老巢 --dry-run

    # 确认无误后真做
    uv run python scripts/select_and_clear.py --keep 废弃老巢,隐秘老巢

安全措施
--------
* 默认 **--dry-run**，要真做必须显式加 ``--yes``
* 动手前先确认"置顶之后点击真能送到游戏"（``is_clickable``）——
  被别的窗口盖住时点击会静默失效，不检查的话会以为做过了其实没做
* 全程用 ``input_focus`` 保证游戏置顶，**结束时撤销置顶**（不然它会把任务栏也压住）
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")

from autobot.actions import (  # noqa: E402
    clear_others,
    ctrl_click_rows,
    grab_frame,
    select_across_pages,
)
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.scanner import find_scan_rows, read_scrollbar  # noqa: E402
from autobot.sites import SiteLibrary  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import Matcher  # noqa: E402
from autobot.window import is_clickable, input_focus, find_eve_clients  # noqa: E402

PROFILE_DIR = Path("ui_profiles")
SITE_DIR = PROFILE_DIR / "sites"


def main() -> int:
    ap = argparse.ArgumentParser(description="选出要刷的异常，清掉其余")
    ap.add_argument("--keep", required=True,
                    help="要保留的站点类型，逗号分隔；支持前缀匹配。"
                         "例如 `废弃老巢,隐秘老巢`")
    ap.add_argument("--yes", action="store_true", help="真做（不加就是演练）")
    ap.add_argument("--invert", action="store_true",
                    help="反过来：**清掉**列出的类型，保留其余")
    ap.add_argument("--all-pages", action="store_true",
                    help="**逐页滚动选**。列表多于一屏时必须用它 —— "
                         "只选当前这屏就执行「清除其他结果」会把没看到的也清掉")
    ap.add_argument("--clear-unknown", action="store_true",
                    help="把「认不出类型」的行也清掉。默认是**保留** —— "
                         "因为认不出可能是模板库缺了新类型，清掉就丢了。"
                         "想要「只留指定的那种」，就加上它")
    args = ap.parse_args()

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    lib = SiteLibrary.load(SITE_DIR)
    matcher = Matcher(str(PROFILE_DIR), scales=(1.0,))
    km = JDKeyDevice()

    wants = [s.strip() for s in args.keep.split(",") if s.strip()]

    def matches(label: str) -> bool:
        # 类型认不出（"?"）默认**保留** —— 宁可不刷，也不要误清掉一个
        # 可能是好点、只是模板库还没收录的异常。
        # 想要"只留指定的那种"就加 --clear-unknown。
        if label == "?":
            return not args.clear_unknown
        return any(label == w or label.startswith(w) or w in label for w in wants)

    with input_focus(client.hwnd):
        time.sleep(0.9)

        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口 —— 游戏里打开它")
            return 1
        rows = find_scan_rows(frame, win)
        if not rows:
            print("没切出任何行")
            return 1

        st = read_scrollbar(frame, win, rows)
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   {len(rows)} 行可见")
        if st is not None:
            print(f"  滚动条 {st}   估算共 {len(rows)/st.visible_ratio:.0f} 行")
            if st.scrollable and not st.at_bottom:
                print("  ⚠️ 列表还有下面的内容没看到 —— 先滚到底再选，"
                      "否则「清除其他结果」会把没看到的也清掉")

        # ---- 识别 + 决定选哪些 ----
        if args.all_pages:
            print(f"  逐页扫描（列表多于一屏，只选当前这屏会把没看到的也清掉）")

            def show(page: int, items) -> None:
                print(f"\n  ── 第 {page + 1} 页 ──")
                for idx, lab, keep in items:
                    print(f"    {idx:>3}  {lab:<12} {'保留' if keep else '清除'}")

            picked = select_across_pages(
                client, km, finder, lib, matches,
                dry_run=not args.yes, on_page=show,
            )
            print()
            print(f"  逐页扫描完毕：共选中 {len(picked)} 行")
            from collections import Counter
            print(f"  类型分布：{dict(Counter(picked))}")
            if not picked:
                print("  ❌ 一行都没选中 —— 中止")
                return 1
            if not args.yes:
                print("\n  演练结束（没动游戏）。确认无误后加 --yes 真做。")
                return 0
            print("  已逐页 Ctrl+单击选中")
        else:
            print(f"  {'#':>3}  {'站点类型':<12} {'处理':<8} 说明")
            print("  " + "-" * 56)
            picked_rows = []
            for row in rows:
                got = lib.identify(frame, win, row)
                if got is None:
                    # 类型认不出 -> **默认保留**。宁可不刷，也不要误清掉一个
                    # 可能是好点、只是模板库还没收录的异常。
                    label, keep, note = "?", True, "（认不出，默认保留）"
                else:
                    label = got[0]
                    keep = matches(label) != args.invert
                    note = ""
                if keep:
                    picked_rows.append(row)
                print(f"  {row.index:>3}  {label:<12} "
                      f"{'保留' if keep else '清除':<8} {note}")

            print()
            print(f"  共 {len(rows)} 行，将 Ctrl+单击选中 {len(picked_rows)} 行，"
                  f"清掉其余 {len(rows) - len(picked_rows)} 行")
            if not picked_rows:
                print("  ❌ 一行都没选中 —— 那样「清除其他结果」会把列表清空，中止")
                return 1
            if len(picked_rows) == len(rows):
                print("  全部保留 = 没啥可清，中止")
                return 1
            picked = picked_rows

        # ---- 安全检查：点击真能送到游戏吗 ----
        probe = picked[0]
        if not is_clickable(client, *probe.center):
            print()
            print("  ❌ 置顶之后该点仍不属于游戏窗口 —— 点击会静默失效，中止")
            return 1

        if not args.yes:
            print()
            print("  演练结束（没动游戏）。确认无误后加 --yes 真做。")
            return 0

        # ---- 动手 ----
        if not args.all_pages:
            print()
            print("Ctrl+单击选中…")
            ctrl_click_rows(client, km, picked)
            print(f"  已选 {len(picked)} 行")

        print("右键 -> 清除其他结果…")
        ok = clear_others(client, km, matcher, picked[0])
        print(f"  {'✅ 成功' if ok else '❌ 没找到菜单项，没点成'}")

        time.sleep(0.8)
        after = grab_frame(client)
        rows_after = find_scan_rows(after, win)
        print(f"\n  操作后列表还有 {len(rows_after)} 行")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
