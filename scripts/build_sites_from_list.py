"""照一份"完整的列表"逐页建模板库。

为什么需要它
------------
列表有 **35 行而一屏只显示 14 行**，所以抓一屏只能拿到一部分类型。
而用户可以从游戏里导出/抄出完整列表 —— 那份列表**就是显示顺序**，
于是可以"逐页抓裁片 + 按顺序贴标签"，一次把库建全。

用法::

    uv run python scripts/build_sites_from_list.py --labels "矿石,圣坛,圣坛,..." --extend

标签个数必须等于列表总行数（不是可见行数）。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter

sys.path.insert(0, ".")

from autobot.actions import grab_frame, scroll_list  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.scanner import find_scan_rows, read_scrollbar  # noqa: E402
from autobot.sites import SiteLibrary, crop_name  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

from pathlib import Path

PROFILE_DIR = Path("ui_profiles")
SITE_DIR = PROFILE_DIR / "sites"


def main() -> int:
    ap = argparse.ArgumentParser(description="照完整列表逐页建库")
    ap.add_argument("--labels", required=True,
                    help="逗号分隔的类型名，**按列表显示顺序**，个数要等于总行数")
    ap.add_argument("--extend", action="store_true", help="往已有的库里追加")
    ap.add_argument("--max-pages", type=int, default=8)
    args = ap.parse_args()

    names = [s.strip() for s in args.labels.split(",") if s.strip()]
    print(f"标签 {len(names)} 个：{dict(Counter(names))}")

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    if args.extend and (SITE_DIR / "sites.json").is_file():
        lib = SiteLibrary.load(SITE_DIR)
        print(f"往已有的库里追加（原 {len(lib.kinds)} 条原型、{len(lib.labels())} 个类）")
    else:
        lib = SiteLibrary()

    km = JDKeyDevice()
    cursor = 0                      # 已经贴到第几个标签
    added = 0

    with input_focus(client.hwnd):
        time.sleep(0.9)
        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        scroll_list(client, km, win, 200)
        scroll_list(client, km, win, 200)

        seen: set[tuple[int, ...]] = set()
        for page in range(args.max_pages):
            frame = grab_frame(client)
            w = finder.find_best(frame, "scanner") or win
            rows = find_scan_rows(frame, w)
            if not rows:
                break
            key = tuple(r.top for r in rows)
            if key in seen:
                break                # 滚不动了
            seen.add(key)

            # 最后一页行数可能比一屏少，所以按"每页 14 行"推算这一页的行数
            remaining = len(names) - cursor
            take = min(len(rows), remaining)
            print(f"\n  第 {page + 1} 页：切出 {len(rows)} 行，本轮贴 {take} 个标签"
                  f"（进度 {cursor}/{len(names)}）")
            for row, label in zip(rows[:take], names[cursor:cursor + take]):
                if lib.add_from_row(label, frame, w, row):
                    added += 1
                    print(f"    行 {row.index:>2} -> {label}")
            cursor += take

            if cursor >= len(names):
                break
            st = read_scrollbar(frame, w, rows)
            if st is not None and st.at_bottom:
                break
            scroll_list(client, km, w, -14)

    print()
    print("=" * 72)
    print(f"共加了 {added} 条原型（标签用了 {cursor}/{len(names)}）")
    if cursor < len(names):
        print(f"⚠️ 还有 {len(names) - cursor} 个标签没用上 —— "
              f"列表可能比预期短，或者滚动没到底")
    out = lib.save(SITE_DIR)
    print(f"库已存到 {out}")
    counts = Counter(k.label for k in lib.kinds)
    for lab in lib.labels():
        print(f"  {lab:<12} {counts[lab]} 条原型")
    return 0


if __name__ == "__main__":
    sys.exit(main())
