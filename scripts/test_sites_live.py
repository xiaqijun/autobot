"""实测站点识别的**跨帧泛化**：一帧建库，另一帧上分类。

为什么必须跨帧测
----------------
同一帧上"自己和自己比"永远是 0，测不出任何东西。真正的考验是
**背景变了之后还认不认得** —— 窗口是半透明的，背后的星云一直在动，
同一个名字的像素值也跟着变。

实测数据（同一帧内）：
    同一个名字的两行   差异 0.0 ~ 13.4（背景不同）
    不同名字的两行     差异 13.9 ~ 90

只差 0.5，所以这条路能不能走通，必须跨帧验证才算数。
"""

from __future__ import annotations

import sys
import time
from collections import Counter

import numpy as np

sys.path.insert(0, ".")

from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.sites import SiteLibrary, crop_name  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import drop_topmost, find_eve_clients, raise_window  # noqa: E402

PROFILE_DIR = "ui_profiles"

# 我从裁片对照图上读出来的（当前这个列表）
LABELS = [
    "废弃老巢", "废弃集会点", "矿石",
    "废弃老巢", "废弃老巢", "废弃老巢",
    "遗弃营地",
    "隐秘老巢", "隐秘老巢", "隐秘老巢",
    "隐秘贼窝", "隐秘贼窝",
    "隐秘集会点", "隐秘集会点",
]


def grab(client):
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    raise_window(client.hwnd)
    time.sleep(0.9)
    try:
        # ---- 第一帧：建库 ----
        frame_a = grab(client)
        win = finder.find_best(frame_a, "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(frame_a, win)
        print(f"第一帧：{len(rows)} 行，窗口 ({win.x},{win.y})")

        lib = SiteLibrary()
        for row, label in zip(rows, LABELS):
            if lib.add_from_row(label, frame_a, win, row):
                pass
        print(f"  建库：{len(lib.kinds)} 条原型，{len(lib.labels())} 个类 {lib.labels()}")

        # ---- 逐帧分类 ----
        print()
        print("=" * 80)
        print("跨帧分类（每帧隔几秒，背景在变）")
        print("=" * 80)
        for round_no in range(1, 4):
            time.sleep(4.0)          # 等背景动一动
            frame = grab(client)
            w = finder.find_best(frame, "scanner")
            if w is None:
                print(f"  第 {round_no} 帧：找不到窗口")
                continue
            rows2 = find_scan_rows(frame, w)
            if len(rows2) != len(LABELS):
                print(f"  第 {round_no} 帧：行数从 {len(LABELS)} 变成 {len(rows2)}，跳过")
                continue

            ok = 0
            margins: list[float] = []
            wrong: list[str] = []
            for row, expect in zip(rows2, LABELS):
                cell = crop_name(frame, w, row)
                if cell is None:
                    continue
                ranked = lib.scores(cell)
                got = lib.classify(cell)
                best = ranked[0][0]
                other = next((d for d, lab in ranked if lab != ranked[0][1]), 999.0)
                margins.append(other - best)
                if got is not None and got[0] == expect:
                    ok += 1
                else:
                    wrong.append(f"行{row.index}: 期望 {expect} 实得 "
                                 f"{got[0] if got else '认不出'}")
            print(f"  第 {round_no} 帧：{ok}/{len(LABELS)} 正确，"
                  f"余量 最小 {min(margins):.1f} 中位 {sorted(margins)[len(margins)//2]:.1f}")
            for line in wrong:
                print(f"      {line}")

        # ---- 同一帧内自比（基线）----
        print()
        print("  参考：同一帧内分类（背景完全一样，应当全对）")
        ok = 0
        for row, expect in zip(rows, LABELS):
            cell = crop_name(frame_a, win, row)
            got = lib.classify(cell) if cell is not None else None
            if got is not None and got[0] == expect:
                ok += 1
        print(f"    {ok}/{len(LABELS)}")

        # 库里每类有几条原型
        print()
        counts = Counter(k.label for k in lib.kinds)
        print(f"  每类原型数：{dict(counts)}")
        return 0
    finally:
        drop_topmost(client.hwnd)
        print("已撤销置顶")


if __name__ == "__main__":
    sys.exit(main())
