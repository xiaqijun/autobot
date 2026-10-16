"""把"文字框"扩成**窗口整框**（含标题栏/边框）—— 数据加载时大小不再变 ✓。

    uv run python scripts/yolo/frame.py            # 扩一遍，重写标签
    uv run python scripts/yolo/frame.py --draw      # 顺便出图看

用户："这些框里面有数据会加载，大小会受到文字影响变化吧，不能识别整个框嘛"

问题是真的 ✓
------------
现在的标签是**从文字簇算出来的** ✗ —— 列表一长出内容（"没有发现任何东西"
变成 20 行），框就会跟着长大 ✗。拿它当训练目标，模型学到的也是**会变的框** ✗。
应该标**窗口整框**（面板 + 标题栏 + 边框）✓ —— 内容怎么变它都不动 ✓。

怎么自动找窗口边界（实测数据）
------------------------------
    太空背景      均 10  中 10  最亮 10
    窗口面板底    均 21  中 22  最亮 232（有字）
    **窗口边框线** 均 30  中 31  最亮 42   <- 亮，但**不像文字那么亮** ✓

所以判据两条（都很硬 ✓）：

    面板：中位亮度 > 15（太空是 10 ✗）
    边框：中位 > 15 **且** 最亮 < 120（文字行最亮 232 ✗ 一眼区分 ✓）

从文字框往外扫，**遇到边框线就停** ✓ —— 扫不到（有的窗口没画那条边）
就停在面板消失处 ✓。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import numpy as np  # noqa: E402

import seed as sd  # noqa: E402

YOLO_DIR = _HERE.parent.parent / "ui_profiles" / "yolo"
IMAGES = YOLO_DIR / "images"
LABELS = YOLO_DIR / "labels"

LIMIT = 150
"""每个方向最多往外找这么多像素（防止一路吃到隔壁窗口 ✗）。"""

PANEL_MED = 15
"""中位亮度超过它 -> 这里还是"窗口面板"（太空是 10 ✗）。"""

BORDER_MAX = 120
"""边框线的最亮值上限 —— 用来和"文字行"区分（文字最亮 232 ✗）。"""


def _line(v, sl) -> tuple[int, int]:
    """一条线（一行或一列）的 ``(中位, 最亮)``。"""
    seg = v[sl]
    return int(np.median(seg)), int(seg.max())


def expand(img, box, *, limit: int = LIMIT) -> tuple[int, int, int, int]:
    """把文字框扩成窗口整框。"""
    v = img.max(axis=2).astype(int)
    h, w = v.shape
    x1, y1, x2, y2 = box

    def is_border(med: int, mx: int) -> bool:
        return med > PANEL_MED and mx < BORDER_MAX

    def is_panel(med: int) -> bool:
        return med > PANEL_MED

    def walk_x(start: int, step: int, ya: int, yb: int) -> int:
        x = start
        for _ in range(limit):
            nx = x + step
            if not (0 <= nx < w):
                break
            med, mx = _line(v, (slice(ya, yb), nx))
            if is_border(med, mx):
                return nx                     # 撞到窗口边线 -> 就停这儿 ✓
            if not is_panel(med):
                break                         # 面板没了（进太空）-> 退回 ✓
            x = nx
        return x

    def walk_y(start: int, step: int, xa: int, xb: int) -> int:
        y = start
        for _ in range(limit):
            ny = y + step
            if not (0 <= ny < h):
                break
            med, mx = _line(v, (ny, slice(xa, xb)))
            if is_border(med, mx):
                return ny
            if not is_panel(med):
                break
            y = ny
        return y

    # 上下先走一遍拿到 y 范围，再用这个 y 范围走左右（横竖互相校正 ✓），
    # 最后用新 x 范围再走一次上下 ✓
    for _ in range(2):
        ny1 = walk_y(y1, -1, x1, x2)
        ny2 = walk_y(y2, +1, x1, x2)
        y1, y2 = ny1, ny2
        nx1 = walk_x(x1, -1, y1, y2)
        nx2 = walk_x(x2, +1, y1, y2)
        x1, x2 = nx1, nx2

    return (max(0, x1), max(0, y1), min(w, x2), min(h, y2))


def main() -> int:
    ap = argparse.ArgumentParser(description="把文字框扩成窗口整框")
    ap.add_argument("--draw", action="store_true", help="出图（扩前扩后对比）")
    args = ap.parse_args()

    import cv2

    files = sorted(IMAGES.glob("*.png"))
    if not files:
        print(f"{IMAGES} 里没图")
        return 1
    print(f"处理 {len(files)} 张 —— 扩前 -> 扩后")
    for p in files:
        lp = LABELS / f"{p.stem}.txt"
        if not lp.exists():
            continue
        img = cv2.imread(str(p))
        if img is None:
            continue
        h, w = img.shape[:2]
        rows = [ln.split() for ln in lp.read_text(encoding="utf-8").splitlines() if ln.strip()]
        out_lines = []
        for parts in rows:
            c = int(parts[0])
            cx, cy, bw, bh = map(float, parts[1:])
            x1 = (cx - bw / 2) * w
            y1 = (cy - bh / 2) * h
            x2 = (cx + bw / 2) * w
            y2 = (cy + bh / 2) * h
            nx1, ny1, nx2, ny2 = expand(img, (int(x1), int(y1), int(x2), int(y2)))
            if args.draw:
                cv2.rectangle(img, (int(x1), int(y1)), (int(x2), int(y2)),
                              (120, 120, 120), 1)
                cv2.rectangle(img, (nx1, ny1), (nx2, ny2),
                              sd.COLORS[c % len(sd.COLORS)], 2)
            out_lines.append("%d %.6f %.6f %.6f %.6f" % (
                c, (nx1 + nx2) / 2 / w, (ny1 + ny2) / 2 / h,
                (nx2 - nx1) / w, (ny2 - ny1) / h))
            name = sd.CLASSES[c] if c < len(sd.CLASSES) else str(c)
            print(f"  {name:<9} ({int(x1):>4d},{int(y1):>4d})-({int(x2):<4d},{int(y2):<4d})"
                  f"  ->  ({nx1:>4d},{ny1:>4d})-({nx2:<4d},{ny2:<4d})"
                  f"   {nx2 - nx1}x{ny2 - ny1}")
        lp.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        if args.draw:
            (YOLO_DIR / "framed").mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(YOLO_DIR / "framed" / p.name), img)
    if args.draw:
        print(f"\n图在 {YOLO_DIR / 'framed'}")
    print("\n下一步：uv run python scripts/yolo/train.py --epochs 120 --name win8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
