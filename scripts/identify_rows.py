"""读探针扫描器列表：逐行识别出是哪种异常。

一步到位：定位窗口 -> 切行 -> 读滚动条 -> 逐行认站点类型 -> 出报告与标注图。

用法::

    uv run python scripts/identify_rows.py                 # 抓实时画面
    uv run python scripts/identify_rows.py --shot scan_win.png
    uv run python scripts/identify_rows.py --keep-top      # 不置顶（只读的话不需要）

.. note::
   默认会**先把游戏置顶**。原因是锚点依赖窗口标题栏那组按钮，而
   EVE 只在**活动窗口**上显示它们；游戏不是前台时锚点检测会返回 0 组，
   表现为"突然找不到窗口了"。只读的话其实不需要置顶，但锚点需要，
   所以默认还是置一下（读完撤销）。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.scanner import find_scan_rows, read_scrollbar  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.sites import SiteLibrary, crop_name  # noqa: E402
from autobot.ui import UiWindow, WindowFinder  # noqa: E402
from autobot.window import drop_topmost, find_eve_clients, raise_window  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = Path("ui_profiles")
SITE_DIR = PROFILE_DIR / "sites"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面（窗口最小化了？）")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="读探针扫描器并识别站点类型")
    ap.add_argument("--shot", default=None, help="用已存的窗口区域图，不抓屏")
    ap.add_argument("--keep-top", action="store_true", help="不置顶游戏窗口")
    ap.add_argument("--out", default="rows_identified.png")
    args = ap.parse_args()

    finder = WindowFinder.load(PROFILE_DIR)
    lib = SiteLibrary.load(SITE_DIR)
    print(f"站点模板库：{lib.labels()}")

    raised = False
    if args.shot:
        img = cv2.imread(str(SHOTS / args.shot), cv2.IMREAD_COLOR)
        if img is None:
            print(f"读不出 {args.shot}")
            return 1
        win = UiWindow("scanner", 0, 0, img.shape[1], img.shape[0], 1.0, 0, 0)
        frame = img
        client = None
    else:
        clients = find_eve_clients()
        if not clients:
            print("没找到 EVE 客户端")
            return 1
        client = clients[0]
        if not client.capturable:
            print("客户端最小化了，先还原")
            return 1
        if not args.keep_top:
            raise_window(client.hwnd)
            raised = True
            time.sleep(0.9)
        frame = grab(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口 —— 在游戏里打开它")
            if raised:
                drop_topmost(client.hwnd)
            return 1

    try:
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")

        rows = find_scan_rows(frame, win)
        if not rows:
            print("没切出任何行")
            return 1
        print(f"切出 {len(rows)} 行（y {rows[0].top}~{rows[-1].bottom}，"
              f"行距 {rows[1].top - rows[0].top if len(rows) > 1 else '?'}）")

        st = read_scrollbar(frame, win, rows)
        if st is None:
            print("没读到滚动条")
        else:
            print(f"滚动条：{st}")
            print(f"  可见 {len(rows)} 行 / 估算共 {len(rows) / st.visible_ratio:.0f} 行"
                  f"（可见比例 {st.visible_ratio * 100:.0f}%）")

        # ---- 逐行识别 ----
        print()
        print("=" * 78)
        print("逐行识别")
        print("=" * 78)
        print(f"  {'#':>3} {'位置':<14} {'站点类型':<10} {'差异':>6} {'余量':>7}  判定")
        print("  " + "-" * 70)

        marked = np.array(frame, copy=True)
        results: list[tuple[int, str, float, float]] = []
        unknown: list[int] = []
        for row in rows:
            got = lib.identify(frame, win, row)
            cell = crop_name(frame, win, row)
            ranked = lib.scores(cell) if cell is not None else []
            if ranked:
                # 余量 = **别的类**里最像的 − 最像的。
                # 不能拿"第二像"来算 —— 同一个类往往有多条原型，
                # 第二像的多半就是自己这一类的，算出来永远是 0。
                best_d, best_lab = ranked[0]
                other_d = next((d for d, lab in ranked if lab != best_lab), 999.0)
                margin = other_d - best_d
            else:
                margin = 999.0
            if got is None:
                unknown.append(row.index)
                label, diff = "?", float("nan")
                colour = (0, 0, 255)
                verdict = "认不出"
            else:
                label, diff = got[0], got[1]
                colour = (0, 220, 0)
                verdict = "ok" if margin > 8 else "余量偏小"
            results.append((row.index, label, diff, margin))
            print(f"  {row.index:>3} {str(row.center):<14} {label:<10} "
                  f"{diff:>6.1f} {margin:>7.1f}  {verdict}")
            cv2.rectangle(marked, (row.x1, row.top), (row.x2, row.bottom), colour, 1)
            cv2.putText(marked, f"{row.index}:{label}", (row.x2 + 6, row.top + 14),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, colour, 1, cv2.LINE_AA)

        # ---- 统计 ----
        print()
        print("=" * 78)
        print("汇总")
        print("=" * 78)
        from collections import Counter
        counts = Counter(label for _, label, _, _ in results)
        for label, n in counts.most_common():
            rows_of = [i for i, l, _, _ in results if l == label]
            print(f"  {label:<10} {n:>2} 个   行 {rows_of}")
        if unknown:
            print(f"  认不出      {len(unknown)} 个   行 {unknown}")

        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / args.out
        crop = marked[max(0, win.y - 8):win.bottom + 8, max(0, win.x - 8):win.right + 60]
        ok, buf = cv2.imencode(".png", cv2.resize(
            crop, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST))
        if ok:
            buf.tofile(str(path))
        print(f"\n  标注图  {path}")

        # 终端是 GBK，中文列名会乱 —— 另存一份 UTF-8
        txt = SHOTS / "identify_rows.txt"
        txt.write_text(
            "\n".join(f"行 {i:>3}  {label:<10} 差异 {d:6.1f}  余量 {m:6.1f}"
                      for i, label, d, m in results)
            + f"\n\n汇总: {dict(counts)}\n",
            encoding="utf-8",
        )
        print(f"  逐行结果  {txt}")
        return 0
    finally:
        if raised and client is not None:
            drop_topmost(client.hwnd)
            print("已撤销置顶")


if __name__ == "__main__":
    sys.exit(main())
