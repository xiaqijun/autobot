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

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly", "safespot", "drones",
           "prod"]
CLASS_CN = {"scanner": "扫描器", "warpwin": "跃迁窗口", "local": "本地(Local)",
            "spawn": "刷怪(总览)", "friendly": "友军(总览)", "safespot": "安全点",
            "drones": "无人机", "prod": "生产"}
COLORS = [(0, 200, 255), (80, 220, 80), (255, 160, 60), (230, 90, 230),
          (60, 200, 255), (255, 80, 120), (120, 255, 200), (0, 90, 255)]

ANCHORS = (
    # (关键词, 类名) —— **顺序就是优先级** ✓
    ("信号", "scanner"),
    ("刷怪", "spawn"),
    ("友军", "friendly"),
    ("生产", "prod"),
    ("本地", "local"),
    ("军团", "local"),
    ("安全点", "safespot"),
    # 无人机窗口的锚点**必须写全** ✗ —— 只写"无人机"会踩坑：
    # 扫描器列表里就有"无人机小队"这种**异常名** ✓（那是刷怪目标，不是窗口）
    # 于是整扇扫描器被认成无人机窗口，真正的无人机窗口反而被"同类只认一个"顶掉 ✗✗
    ("太空中的无人机", "drones"),
    ("挂舱中的无人机", "drones"),
    ("机库中的无人机", "drones"),
    ("跃迁", "warpwin"),
)

GAP_FINE = 8
"""第一遍分块的粒度要**细**。

.. important::
   用户的窗口是**紧挨着摆**的 —— 实测"本地"最长的人名结尾在 x≈219，
   "安全点"窗口的标题从 x≈234 开始，**只隔 14px** ✗。
   原来按 25px 合并，于是一路串起来：
   扫描器 ↔ 本地 ↔ 安全点 全并成一个簇 ✗✗（安全点就这样被吃掉了）

   所以：先按 8px 分成小块 ✓，再**从锚点（表头/标题）往外长** ——
   长大时只要撞见别的窗口的锚点就**停下** ✓，绝不越界 ✗
"""

GROW = 50
"""从已认领的字块继续往外认领，最多隔这么远。

.. important::
   原来写的 24 —— **太紧** ✗：实测扫描器的「信号」表头在 x 657~687，
   而它的「名字」列在 x 419~620，**隔着 37px** ✗ -> 接不上 -> 扫描器窗口
   只剩"信号"一段文字 -> 被 :data:`MIN_ITEMS` 整个丢掉 ✗✗

   放宽到 50 是安全的 ✓：真正会"串错"的那些块（隔壁窗口的表头/标题）
   **自己带锚点** ✓，带锚点的块一被认领就**再也不许被抢** ✓ ——
   所以距离放宽只会让"没主的块"更容易找到自己的家 ✓，
   不会让窗口互相吞 ✗（有分数排序兜底：谁近归谁 ✓）"""

SIDE_PENALTY = 12
"""**并排**（左右相邻）算"弱关系"，扣分；**上下堆叠**算强关系 ✓。

为什么：同一扇窗的几列（距离/ID/名字…）彼此隔 ~10px 是**并排** ✗，
而隔壁那扇窗的文字（本地的人名 ↔ 安全点的标题）也是隔 ~14px **并排** ✗ ——
光看距离分不开 ✗。但窗口内部真正的关系是**上下堆叠**（表头 → 行），
所以给"并排"加罚，让安全点的行优先归给**它自己的标题**（在它正上方 ✓）✓"""


def _score(block: tuple, claimed: tuple) -> int:
    """一个没主的字块，离某个"已认领的字块"有多近（越小越该归它）。

    纯上下堆叠：原样返回距离 ✓
    只要带一点左右分离：加 :data:`SIDE_PENALTY`（并排 = 弱关系 ✓）
    """
    ax1, ay1, ax2, ay2 = block
    bx1, by1, bx2, by2 = claimed
    dx = max(0, max(ax1, bx1) - min(ax2, bx2))
    dy = max(0, max(ay1, by1) - min(ay2, by2))
    d = max(dx, dy)
    return d + SIDE_PENALTY if dx > 0 else d

MIN_ITEMS = 3
"""一个窗口至少要有这么多段文字（滤掉零散噪声）。"""

PAD = 6
"""框往外放几像素（文字贴着边不好看，也给下游留点余量）。"""


def _gap(a: tuple, b: tuple) -> int:
    """两块"隔多远"（两个方向都要近才算近 -> 取大的那个）。"""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    dx = max(0, max(ax1, bx1) - min(ax2, bx2))
    dy = max(0, max(ay1, by1) - min(ay2, by2))
    return max(dx, dy)


def _blocks(items: list, gap: int) -> list:
    """并查集分块 -> ``[(外框, [文字...]), ...]``"""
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
        for j in range(i + 1, n):
            if _gap(boxes[i], boxes[j]) <= gap:
                parent[find(j)] = find(i)

    groups: dict = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    out = []
    for idxs in groups.values():
        x1 = min(boxes[i][0] for i in idxs)
        y1 = min(boxes[i][1] for i in idxs)
        x2 = max(boxes[i][2] for i in idxs)
        y2 = max(boxes[i][3] for i in idxs)
        out.append(((x1, y1, x2, y2), [texts[i] for i in idxs]))
    return out


def anchor_of(texts: list[str]) -> str | None:
    """这块文字里有没有"窗口锚点"（表头 / 标题）？有就返回类名。"""
    j = "".join(t.replace(" ", "") for t in texts)
    for kw, name in ANCHORS:
        if kw in j:
            return name
    return None


def cluster(items: list) -> list[tuple[tuple[int, int, int, int], list[str]]]:
    """分块 -> **按锚点带出整扇窗** -> ``[(外框, [文字...]), ...]``

    .. important::
       这是播种器准不准的**关键一步**，原来那版就是栽在这儿 ✗ ——
       它只按"靠得近"合并，而用户的窗口是**紧挨着摆**的（本地和
       安全点只隔 14px ✗），于是一路串成一个大簇，安全点被本地吃掉了 ✗✗

    现在的两步：

        1 先按 :data:`GAP_FINE` 分成**小块** —— 别一上来就跨窗串联 ✗
        2 带锚点的块（信号/刷怪/友军/本地/安全点/无人机/跃迁）**各自立窗** ✓；
          没锚点的块（列表里的行、按钮…）**归给最近的那扇窗** ——
          但只有距离 ≤ :data:`GROW` 才给 ✓，远了谁都不要 ✗

    这样"被邻居吃掉"就不会再发生：安全点的块**自己带着锚点** ✓
    """
    parts = _blocks(items, GAP_FINE)

    owners: dict = {}
    for i, (_rect, texts) in enumerate(parts):
        a = anchor_of(texts)
        if a and a not in owners:
            owners[a] = [i]
    if not owners:
        return []

    claimed = {i for idxs in owners.values() for i in idxs}
    # **接力认领**（不是一轮就完 ✗）：列表的"距离/ID/名字"几列彼此隔 ~10px，
    # 一轮只能吃到隔壁一列 —— 得靠"已经认领的块"继续往外接力 ✓
    # 每轮把所有候选按分数排好、低者优先 ✓（不受遍历顺序影响 ✓）
    while True:
        cand = []
        for i, (rect, texts) in enumerate(parts):
            if i in claimed or anchor_of(texts):
                continue
            best, bs = None, None
            for name, idxs in owners.items():
                s = min(_score(rect, parts[j][0]) for j in idxs)
                if bs is None or s < bs:
                    best, bs = name, s
            if best is not None and bs is not None and bs <= GROW:
                cand.append((bs, i, best))
        if not cand:
            break
        cand.sort()
        for _s, i, name in cand:
            if i not in claimed:
                owners[name].append(i)
                claimed.add(i)

    out = []
    for name, idxs in owners.items():
        if sum(len(parts[i][1]) for i in idxs) < MIN_ITEMS:
            continue
        x1 = min(parts[i][0][0] for i in idxs) - PAD
        y1 = min(parts[i][0][1] for i in idxs) - PAD
        x2 = max(parts[i][0][2] for i in idxs) + PAD
        y2 = max(parts[i][0][3] for i in idxs) + PAD
        texts = [t for i in idxs for t in parts[i][1]]
        out.append(((x1, y1, x2, y2), texts))
    out.sort(key=lambda r: -((r[0][2] - r[0][0]) * (r[0][3] - r[0][1])))
    return out


def classify(texts: list[str]) -> str | None:
    """看这簇文字里有哪些字，判断它是哪个窗口 —— 就是找锚点 ✓。

    判定顺序**不能乱** ✗：见 :data:`ANCHORS` —— 扫描器的列表里有
    "无人机小队"这种异常名，所以「信号」必须排在「无人机」前面 ✓，
    否则整扇扫描器会被认成无人机窗口 ✗
    """
    return anchor_of(texts)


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
