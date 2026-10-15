"""半自动建站点名模板库。

流程
----
  1. 取一帧（抓屏，或用已存的图）
  2. 定位扫描器窗口，切出行
  3. 逐行裁「名字」栏并按文字紧裁
  4. **贪心聚类** —— 像素差异小于阈值就算同一类
  5. 每类存一张模板，出一张对照图供人工核对/命名

这样不用手工裁图。站点类型在一帧里通常都出现过了（同一区域就那么几种），
所以**一帧就够建库**。

用法::

    uv run python scripts/build_sites.py                  # 抓新帧
    uv run python scripts/build_sites.py --shot scan_win.png
    uv run python scripts/build_sites.py --labels 圣坛,庇护所,老巢,贼窝,避难所,矿石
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

from autobot.scanner import annotate_rows, find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.sites import NAME_STRIP, SiteLibrary, crop_name, text_box  # noqa: E402
from autobot.ui import UiWindow, WindowFinder  # noqa: E402
from autobot.vision import FrameView  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = Path("ui_profiles")
SITE_DIR = PROFILE_DIR / "sites"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def save(img: np.ndarray, name: str, scale: int = 2) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / name
    out = img if scale == 1 else cv2.resize(
        img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise ValueError("编码失败")
    buf.tofile(str(path))
    return path


def contact_sheet(items: list[tuple[str, np.ndarray]], *, scale: int = 4,
                  pad: int = 10) -> np.ndarray:
    """把各类模板拼成一张对照图，左边标注类名。"""
    if not items:
        return np.zeros((10, 10, 3), np.uint8)
    h = max(t.shape[0] for _, t in items)
    w = max(t.shape[1] for _, t in items)
    row_h = h * scale + pad * 2
    canvas = np.full((row_h * len(items), w * scale + 220, 3), 24, np.uint8)
    for i, (label, t) in enumerate(items):
        big = cv2.resize(t, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        y = i * row_h + pad
        canvas[y:y + big.shape[0], 210:210 + big.shape[1]] = big
        cv2.putText(canvas, label, (10, y + big.shape[0] // 2 + 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2, cv2.LINE_AA)
    return canvas


def main() -> int:
    ap = argparse.ArgumentParser(description="半自动建站点名模板库")
    ap.add_argument("--shot", default=None, help="用已存的图（窗口区域），不抓屏")
    ap.add_argument("--labels", default=None, help="逗号分隔的类名，按聚类顺序对应")
    ap.add_argument("--max-diff", type=float, default=None, help="同类的绝对差异上限")
    args = ap.parse_args()

    finder = WindowFinder.load(PROFILE_DIR)

    if args.shot:
        path = SHOTS / args.shot
        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if img is None:
            print(f"读不出 {path}")
            return 1
        # scan_win.png 是**窗口区域**，得当成整窗口贴回去
        where = SHOTS / args.shot
        print(f"用已存的图 {where.name}  {img.shape[1]}x{img.shape[0]}")
        # 假定它就是窗口区域：直接造一个 (0,0) 处的窗口
        win = UiWindow("scanner", 0, 0, img.shape[1], img.shape[0], 1.0, 0, 0)
        frame = img
    else:
        clients = find_eve_clients()
        if not clients:
            print("没找到 EVE 客户端")
            return 1
        client = clients[0]
        if not client.capturable:
            print("客户端最小化了，先还原")
            return 1
        frame = grab(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口 —— 游戏里打开它，或者用 --shot 指定已存的图")
            return 1
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")

    rows = find_scan_rows(frame, win)
    if not rows:
        print("没切出任何行")
        return 1
    print(f"切出 {len(rows)} 行，名字栏窗口内 x {NAME_STRIP[0]}~{NAME_STRIP[1]}")

    # ---- 逐行裁名字 ----
    crops: list[np.ndarray] = []
    for row in rows:
        c = crop_name(frame, win, row)
        if c is None:
            print(f"  行 {row.index:>2}: 名字栏没找到文字，跳过")
            continue
        crops.append(c)
        print(f"  行 {row.index:>2}: 紧裁 {c.shape[1]}x{c.shape[0]}")

    if not crops:
        print("一行名字都没裁出来")
        return 1

    # ---- 聚类 ----
    lib = SiteLibrary()
    if args.max_diff is not None:
        lib.max_diff = args.max_diff
    lib.cluster(crops)

    print()
    print("=" * 72)
    print(f"聚成 {len(lib)} 类（最大差异 {lib.max_diff}，领先比 {lib.max_ratio}）")
    print("=" * 72)
    for i, kind in enumerate(lib.kinds):
        print(f"  [{i}] {kind}")

    # ---- 每类实际是哪几行（用**归类**判据，和运行时一致）----
    print()
    print("各类覆盖的行（归类判据：最像 + 领先幅度）:")
    skipped = getattr(lib, "skipped", [])
    if skipped:
        print(f"  建库时跳过了 {len(skipped)} 行偏暗的（列表底部淡出）: "
              f"{[rows[i].index for i in skipped if i < len(rows)]}")
    covered: dict[str, list[int]] = {k.label: [] for k in lib.kinds}
    unknown: list[int] = []
    for row in rows:
        got = lib.identify(frame, win, row)
        if got is None:
            unknown.append(row.index)
        else:
            covered[got[0].label].append(row.index)
    for kind in lib.kinds:
        print(f"  {kind.label:<10} 行 {covered[kind.label]}")
    if unknown:
        print(f"  （认不出的行: {unknown}）")

    # ---- 命名 ----
    if args.labels:
        wanted = [s.strip() for s in args.labels.split(",") if s.strip()]
        for kind, name in zip(lib.kinds, wanted):
            kind.label = name
        print(f"\n按 --labels 命名: {lib.labels()}")

    # ---- 存盘 ----
    out = lib.save(SITE_DIR)
    print(f"\n模板库已存到 {out}")
    print(f"  {lib.labels()}")

    sheet = contact_sheet([(k.label, k.template) for k in lib.kinds])
    p = save(sheet, "site_contact.png", 1)
    print(f"\n对照图  {p}")
    print("  （左边是类名，右边是模板。核对一下名字对不对）")

    if not args.labels:
        print()
        print("⚠️ 类名现在是「未命名N」。看对照图确认后重跑一次，")
        print("   加上 --labels 圣坛,庇护所,... （按上面的 [0][1]... 顺序）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
