"""验证行切分：把切出来的行画到画面上，肉眼核对。

判据很简单 —— **行框必须正好套住列表里的每一行**，不多不少：
  · 多出底部那一栏（"未装配发射器"）= 行距容差太松
  · 少了几行 = 容差太紧，或者图标列范围不对
  · 框偏移 = 行高算错

同时打印每行的中心坐标 —— 那就是右键要点的地方。
"""

from __future__ import annotations

import os
import random
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.scanner import annotate_rows, find_scan_rows, pick_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def save(img: np.ndarray, name: str, scale: int = 2) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = img if scale == 1 else cv2.resize(
        img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    path = SHOTS / name
    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise ValueError("编码失败")
    buf.tofile(str(path))
    return path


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
    frame = grab(client)
    win = finder.find_best(frame, "scanner")
    if win is None:
        print("没找到扫描器窗口")
        return 1
    print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}")

    rows = find_scan_rows(frame, win)
    print(f"\n切出 {len(rows)} 行：")
    print(f"  {'#':>3} {'y 范围':<14} {'中心':<14} 高度")
    print("  " + "-" * 46)
    for r in rows:
        print(f"  {r.index:>3} {f'{r.top}~{r.bottom}':<14} "
              f"{str(r.center):<14} {r.height}")

    if len(rows) >= 3:
        tops = [r.top for r in rows]
        gaps = [tops[i] - tops[i - 1] for i in range(1, len(tops))]
        print(f"\n  行距 {gaps}")
        print(f"  中位 {int(np.median(gaps))}  一致 = "
              f"{'✅' if max(gaps) - min(gaps) <= 2 else '⚠️ 有波动'}")

    # 画出来核对
    marked = annotate_rows(frame, rows)
    crop = marked[win.y - 10:win.bottom + 12, win.x - 6:win.right + 40]
    p = save(crop, "rows_check.png", 2)
    print(f"\n  核对图  {p}")
    print("  （绿框=切出来的行，右边黄字=行号；框必须正好套住每一行）")

    # 挑选策略演示
    print()
    print("=" * 74)
    print("挑选策略")
    print("=" * 74)
    rng = random.Random(1234)   # 固定种子，结果可复现
    for which, kw in [
        ("top", {}),
        ("bottom", {}),
        ("random", {}),
        ("random_top_n", {"top_n": 5}),
    ]:
        got = pick_rows(rows, which=which, count=2, rng=rng, **kw)
        print(f"  {which:<14} -> 第 {[r.index for r in got]} 行  "
              f"中心 {[r.center for r in got]}")

    print()
    print("  说明：列表通常按距离排序，所以 top = 最近的。")
    print("       random_top_n 是拟人化用的 —— 总挑第一行最容易被看出是脚本。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
