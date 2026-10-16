"""用 **OCR 自动播种窗口框** —— 给 YOLO 标签打个八九不离十的底子。

    uv run python scripts/yolo/seed.py             # 给还没标签的图播种
    uv run python scripts/yolo/seed.py --draw       # 顺便把结果画出来（检查用）
    uv run python scripts/yolo/seed.py --all        # 全部重播（**会盖掉手标的** ✗）

思路
----
窗口里都有**独特的文字**，读到了就知道窗口在哪 ✓ —— 不用拖鼠标：

    扫描器     表头有「信号」（总览没有 ✓）
    总览       表头有「速度 / 联盟」
    本地       「本地 / 军团」标签
    跃迁窗口   标题「跃迁」

做法：整屏 OCR -> 把靠得近的文字块**聚成一个窗口**（并查集）-> 看这个簇里
有哪些字 -> 派出类 -> 整簇的外框（+几像素）就是框 ✓

坐标一律**现场量** ✓ —— 挪窗口、改大小都不用改代码 ✓（这正是要 YOLO 的原因 ✗）

播完还要人过一遍
----------------
播种给的是"八九不离十" ✓ —— 用 label.py 打开拖一拖才是真值 ✓
（label.py 会**读入已有标签** ✓，所以是"微调"不是"从零拖" ✓）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE.parent.parent / "src"))

from rapid_read import OcrClient  # noqa: E402

YOLO_DIR = _HERE.parent.parent / "ui_profiles" / "yolo"
IMAGES = YOLO_DIR / "images"
LABELS = YOLO_DIR / "labels"
SEEDED = YOLO_DIR / "seeded"

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly"]
CLASS_CN = {"scanner": "扫描器", "warpwin": "跃迁窗口", "local": "本地(Local)",
            "spawn": "刷怪(总览)", "friendly": "友军(总览)"}
COLORS = [(0, 200, 255), (80, 220, 80), (255, 160, 60), (230, 90, 230),
          (60, 200, 255)]

GAP = 25
"""两个文字块相距小于它就算"同一个窗口"（并查集）。"""

MIN_ITEMS = 3
"""一个窗口至少要有这么多段文字（滤掉零散噪声）。"""

PAD = 6
"""框往外放几像素（文字贴着边不好看，也给下游留点余量）。"""


def cluster(items: list) -> list[tuple[tuple[int, int, int, int], list[str]]]:
    """把 OCR 结果按"靠得近"聚成窗口 -> ``[(外框, 这个簇里的文字...), ...]``"""
    boxes = [b for _t, _s, b in items]
    texts = [t for t, _s, _b in items]
    n = len(boxes)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n):
        ax1, ay1, ax2, ay2 = boxes[i]
        for j in range(i + 1, n):
            bx1, by1, bx2, by2 = boxes[j]
            dx = max(0, max(ax1, bx1) - min(ax2, bx2))
            dy = max(0, max(ay1, by1) - min(ay2, by2))
            if dx <= GAP and dy <= GAP:
                parent[find(j)] = find(i)

    groups: dict = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    out = []
    for idxs in groups.values():
        if len(idxs) < MIN_ITEMS:
            continue
        x1 = min(boxes[i][0] for i in idxs) - PAD
        y1 = min(boxes[i][1] for i in idxs) - PAD
        x2 = max(boxes[i][2] for i in idxs) + PAD
        y2 = max(boxes[i][3] for i in idxs) + PAD
        out.append(((x1, y1, x2, y2), [texts[i] for i in idxs]))
    out.sort(key=lambda r: (r[0][0] - r[0][2]) * (r[0][1] - r[0][3]))   # 大块在前
    return out


def classify(texts: list[str]) -> str | None:
    """看这一簇里有哪些字，判断它是哪个窗口。

    用户 2026-10-16 的实际布局（别照名字猜，按**文字特征**认 ✓）：

        扫描器     表头有「信号」
        刷怪(总览)  窗口标题「刷怪」（**没有**速度/联盟列 —— 总览被拆成了两个窗）
        友军(总览)  窗口标题「友军」
        本地       「本地 / 军团」标签
        跃迁窗口    标题「跃迁」
    """
    j = "".join(t.replace(" ", "") for t in texts)
    if "信号" in j:                     # 扫描器的表头 ✓
        return "scanner"
    if "刷怪" in j:
        return "spawn"
    if "友军" in j:
        return "friendly"
    if "本地" in j or "军团" in j:
        return "local"
    if "跃迁" in j:
        return "warpwin"
    return None


def seed_one(ocr: OcrClient, path: Path, *, draw: bool = False) -> dict:
    """给一张图播种 -> ``{类名: (x1,y1,x2,y2)}``（顺便写标签文件）"""
    import cv2

    img = cv2.imread(str(path))
    if img is None:
        return {}
    h, w = img.shape[:2]
    wins: dict = {}
    extras: list[str] = []
    for rect, texts in cluster(ocr.read(img)):
        name = classify(texts)
        if name and name not in wins:
            wins[name] = rect
        elif not name:
            extras.append("".join(texts)[:20])

    LABELS.mkdir(parents=True, exist_ok=True)
    lp = LABELS / f"{path.stem}.txt"
    lines = []
    for name, (x1, y1, x2, y2) in wins.items():
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        c = CLASSES.index(name)
        lines.append(f"{c} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} "
                     f"{(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
    lp.write_text("\n".join(lines) + "\n" if lines else "", encoding="utf-8")

    if draw:
        SEEDED.mkdir(parents=True, exist_ok=True)
        for name, (x1, y1, x2, y2) in wins.items():
            col = COLORS[CLASSES.index(name)]
            cv2.rectangle(img, (x1, y1), (x2, y2), col, 2)
            cv2.putText(img, CLASS_CN[name], (x1 + 3, max(16, y1 - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, col, 2)
        cv2.imwrite(str(SEEDED / path.name), img)

    if extras:
        wins["_其他文字块"] = extras[:3]        # 只给日志看，不是框
    return wins


def main() -> int:
    ap = argparse.ArgumentParser(description="用 OCR 给窗口框播种")
    ap.add_argument("--images", type=Path, default=IMAGES)
    ap.add_argument("--all", action="store_true", help="已有标签的也重播（会盖掉手标的 ✗）")
    ap.add_argument("--only", default="", help="只处理这一张（文件名不带后缀）")
    ap.add_argument("--draw", action="store_true", help="把结果画出来存到 seeded/")
    args = ap.parse_args()

    if not args.images.exists():
        print(f"没有图片目录 {args.images} —— 先采数据：")
        print("    uv run python scripts/yolo/collect.py --n 5")
        return 1
    files = sorted(p for p in args.images.glob("*.png"))
    if args.only:
        files = [p for p in files if p.stem == args.only]
    if not files:
        print("没有要处理的图")
        return 1

    ocr = OcrClient()
    n_seed = n_skip = n_empty = 0
    try:
        for p in files:
            lp = LABELS / f"{p.stem}.txt"
            if lp.exists() and not args.all and not args.only:
                n_skip += 1
                continue
            wins = seed_one(ocr, p, draw=args.draw)
            got = [k for k in wins if not k.startswith("_")]
            if not got:
                print(f"  ✗ {p.name}：一个窗口都没认出来")
                n_empty += 1
                continue
            miss = [CLASS_CN[c] for c in CLASSES if c not in got]
            line = f"  ✓ {p.name}：{'、'.join(CLASS_CN[g] for g in got)}"
            if miss:
                line += f"   （缺：{'、'.join(miss)}）"
            print(line)
            n_seed += 1
    finally:
        ocr.close()

    print(f"\n播了 {n_seed} 张" + (f"，跳过已有标签 {n_skip} 张" if n_skip else "")
          + (f"，{n_empty} 张没认出来" if n_empty else ""))
    if args.draw:
        print(f"画好的图在 {SEEDED} —— **看一眼**，框歪了就用 label.py 拖")
    print("下一步：uv run python scripts/yolo/label.py   （微调一下）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
