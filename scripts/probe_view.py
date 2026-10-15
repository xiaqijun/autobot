"""探针取景器：把画面的一块区域放大、叠上坐标网格，存成图供肉眼读取精确坐标。

为什么需要它
------------
写识别代码前得先知道"目标在画面里的确切范围"。靠估算是不可靠的 ——
第一次估按钮组的位置就估窄了，把最右边的 ✕ 切掉了，而且顶部混进了标题栏的亮条，
导致模板变成"均匀亮条 + 暗区"，在横向滑动时处处高相关（匹配出 12 个假阳性）。

所以先看清楚再动手。网格线画在**整幅画面的坐标系**上，
所以图上读到的数字可以直接写进代码。

用法::

    uv run python scripts/probe_view.py                       # 用最近抓的那帧
    uv run python scripts/probe_view.py --shot full.png
    uv run python scripts/probe_view.py -r 200,20,900,120 -s 3 -g 50
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

SHOT_DIR = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))


def load_latest(shot_dir: Path) -> tuple[np.ndarray, Path]:
    """取最近更新的 full.png。"""
    candidates = sorted(shot_dir.glob("full*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError(f"{shot_dir} 里没有 full*.png，先跑 scripts/shot.py")
    path = candidates[0]
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"读不出 {path}")
    return img, path


def draw_grid(crop: np.ndarray, origin: tuple[int, int], scale: int, step: int) -> np.ndarray:
    """在放大后的图上画**整幅画面坐标系**的网格。

    刻度数字标在边缘；细线是 step/5 的小格，粗线是 step 的主格。
    """
    big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    h, w = big.shape[:2]
    ox, oy = origin
    minor = max(1, step // 5)

    def vline(full_x: int, colour, thick: int) -> None:
        px = (full_x - ox) * scale
        if 0 <= px < w:
            cv2.line(big, (px, 0), (px, h - 1), colour, thick)

    def hline(full_y: int, colour, thick: int) -> None:
        py = (full_y - oy) * scale
        if 0 <= py < h:
            cv2.line(big, (0, py), (w - 1, py), colour, thick)

    x0 = (ox // minor + 1) * minor
    for x in range(x0, ox + crop.shape[1] // 1 + minor, minor):
        major = x % step == 0
        vline(x, (90, 160, 90) if major else (55, 90, 55), 2 if major else 1)
    y0 = (oy // minor + 1) * minor
    for y in range(y0, oy + crop.shape[0] + minor, minor):
        major = y % step == 0
        hline(y, (90, 160, 90) if major else (55, 90, 55), 2 if major else 1)

    # 主网格线上标数字
    for x in range((ox // step + 1) * step, ox + crop.shape[1], step):
        px = (x - ox) * scale
        cv2.putText(big, str(x), (px + 3, 16), cv2.FONT_HERSHEY_SIMPLEX,
                    0.45, (0, 255, 255), 1, cv2.LINE_AA)
    for y in range((oy // step + 1) * step, oy + crop.shape[0], step):
        py = (y - oy) * scale
        cv2.putText(big, str(y), (3, py + 14), cv2.FONT_HERSHEY_SIMPLEX,
                    0.45, (0, 255, 255), 1, cv2.LINE_AA)
    return big


def main() -> None:
    ap = argparse.ArgumentParser(description="带坐标网格的探针取景器")
    ap.add_argument("--shot", default=None, help="图文件名（默认 full.png）")
    ap.add_argument("-r", "--region", default=None,
                    help="区域 x1,y1,x2,y2（默认全图）")
    ap.add_argument("-s", "--scale", type=int, default=3, help="放大倍数（默认 3）")
    ap.add_argument("-g", "--grid", type=int, default=50, help="主网格步长（默认 50）")
    ap.add_argument("-o", "--out", default="probe.png", help="输出文件名")
    args = ap.parse_args()

    if args.shot:
        path = SHOT_DIR / args.shot
        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if img is None:
            print(f"读不出 {path}")
            return
    else:
        img, path = load_latest(SHOT_DIR)
    h, w = img.shape[:2]

    if args.region:
        x1, y1, x2, y2 = (int(v) for v in args.region.split(","))
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
    else:
        x1, y1, x2, y2 = 0, 0, w, h
    crop = img[y1:y2, x1:x2]
    if crop.size == 0:
        print(f"区域 {(x1, y1, x2, y2)} 是空的")
        return

    big = draw_grid(crop, (x1, y1), args.scale, args.grid)
    out = SHOT_DIR / args.out
    cv2.imwrite(str(out), big)
    print(f"源图    {path.name}  {w}x{h}")
    print(f"区域    ({x1},{y1})-({x2},{y2})  {crop.shape[1]}x{crop.shape[0]}")
    print(f"放大    {args.scale}x  ->  {big.shape[1]}x{big.shape[0]}")
    print(f"输出    {out}")
    print(f"        网格主格 {args.grid}px，细格 {max(1, args.grid // 5)}px（数字=画面坐标）")


if __name__ == "__main__":
    main()
