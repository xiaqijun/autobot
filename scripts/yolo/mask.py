"""抠出**窗口整框**并写 YOLO 标签（不用拖鼠标 ✓）。

    uv run python scripts/yolo/mask.py             # 只处理还没有标签的图
    uv run python scripts/yolo/mask.py --all       # 全部重写
    uv run python scripts/yolo/mask.py --draw      # 顺便出图（ui_profiles/yolo/masked/）
    uv run python scripts/yolo/mask.py --only 某张  # 只处理一张

实测常量（2026-10-16 · 用户客户端 1920x1032 · 全是量出来的，没有猜的）
--------------------------------------------------------------------
    窗口边框     (36, 35, 34)   ±1   <- 均匀、**不透明**、所有窗口同一个色 ✓
    窗口底色     (12, 11, 10)        <- 窗口里"连续一大片"的底色 ✓
    太空背景     (10, 10, 10)        <- 会变、有质感 ✗ **所以判据里完全不用它** ✓

    窗口内"底色占比"实测：扫描器 66% / 跃迁 78% / 刷怪 93% / 友军 94%
                          本地 95% / 安全点 91% / 无人机 82%
    太空里同色占比实测：   0% / 12% / 0%          <- 分界线又宽又稳 ✓

抠法（每一步都踩过坑 ✗）
------------------------
    1 边框色掩膜 ±1
    2 **屏幕边缘当墙** —— 被屏幕截断的窗口（实测"本地"被底边切掉 ✗）
      只有这样环才能闭合 ✓
    3 findContours(RETR_CCOMP) -> **洞** = 窗口内部 ✓
       （框是闭环，洞就是窗口 —— 比直接拿外轮廓准得多 ✓）
    4 过滤：尺寸（滤假块/整屏）+ **底色占比 >= 50%**（太空和伪影过不了 ✓）
    5 OCR 锚点命名（信号/刷怪/友军/生产/本地/安全点/无人机/跃迁）
    6 **三道闸**：7 或 8 个框（8 = 多一扇「生产」✓）+ 零重叠 + 每个框都认出名字 -> 才写标签 ✓
       任何一道不过 -> **不写** ✗（宁可人工补，也不写脏标签污染训练 ✓）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE.parent.parent / "src"))

import numpy as np  # noqa: E402

from rapid_read import OcrClient  # noqa: E402

YOLO_DIR = _HERE.parent.parent / "ui_profiles" / "yolo"
IMAGES = YOLO_DIR / "images"
LABELS = YOLO_DIR / "labels"
MASKED = YOLO_DIR / "masked"

BORDER = (36, 35, 34)
INTERIOR = (12, 11, 10)
TOL = 1
"""边框色容差（±1 —— 实测 (34,34,34) 差 1~2 级就完全找不到 ✗）。"""

MIN_W, MIN_H = 150, 140
"""框的最小宽高（假块 103x85 过不了 ✓，真窗口最小 184x196 ✓）。"""

MAX_MARGIN = 120
"""离屏幕边缘这么近的"整屏大洞"不要（边缘当墙会造出一个 ✗）。"""

PAD = 1
"""洞往外扩多少（+3 会压边 ✗，+1 正好 ✓）。"""

RATIO_MIN = 50.0
"""框内底色占比低于它就丢掉（窗口 66~95% ✓ / 太空 0~12% ✗）。"""

WANTED = 7
"""基准窗数 —— 加上「生产」这第 8 扇也行 ✓（7 或 8 都收 ✓）。"""

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly", "safespot", "drones",
           "prod"]
"""必须和 train.py / label.py / detect.py 的**顺序完全一致** ✗（标签是按下标写的）

「prod」（生产 = 残骸来源 ✓）是**第 8 类** —— **加在屁股后面** ✗：
前 7 类的下标不变，老样本的标签不废 ✓（宁可序看着别扭，也不乱动下标 ✗）。
"""

ANCHORS = (
    # (关键词, 类名) —— 顺序即优先级 ✓
    ("信号", "scanner"),
    ("刷怪", "spawn"),
    ("友军", "friendly"),
    ("生产", "prod"),
    ("本地", "local"),
    ("军团", "local"),
    ("安全点", "safespot"),
    ("太空中的无人机", "drones"),
    ("挂舱中的无人机", "drones"),
    ("跃迁", "warpwin"),
)
"""**锚点必须写全** ✗：只写"无人机"会被扫描器列表里的"无人机小队"命中 ✗✓"""

CN = {"scanner": "扫描器", "warpwin": "跃迁窗口", "local": "本地", "spawn": "刷怪",
      "friendly": "友军", "safespot": "安全点", "drones": "无人机", "prod": "生产"}


def interior_ratio(img, box) -> float:
    """框内"窗口底色"的占比（%）—— 判断这是不是真窗口 ✓"""
    x1, y1, x2, y2 = box
    seg = img[y1:y2, x1:x2].reshape(-1, 3).astype(int)
    if not len(seg):
        return 0.0
    return 100.0 * (np.abs(seg - np.array(INTERIOR)).max(axis=1) <= 2).mean()


def find_boxes(img) -> list:
    """边框色掩膜 -> 洞 -> ``[((x1,y1,x2,y2), 底色占比), ...]``"""
    import cv2

    h, w = img.shape[:2]
    m = (np.abs(img.astype(int) - np.array(BORDER)).max(axis=2) <= TOL).astype(np.uint8) * 255
    m[0, :] = 255
    m[-1, :] = 255
    m[:, 0] = 255
    m[:, -1] = 255                                   # 屏幕边缘当墙 ✓
    cnts, hier = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    if hier is None:
        return out
    hier = hier[0]
    for i, c in enumerate(cnts):
        if hier[i][3] == -1:                          # 不是"洞"✗
            continue
        if cv2.contourArea(c) <= 3000:
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        if bw < MIN_W or bh < MIN_H or bw > w - MAX_MARGIN or bh > h - MAX_MARGIN:
            continue
        box = (max(0, x - PAD), max(0, y - PAD),
               min(w, x + bw + PAD), min(h, y + bh + PAD))
        out.append((box, interior_ratio(img, box)))
    out.sort(key=lambda r: (r[0][1], r[0][0]))
    return out


def _match(items, boxes) -> dict:
    """在给定的一批 OCR 结果里找锚点 -> ``{类名: 框}``"""
    named: dict = {}
    for kw, cls in ANCHORS:
        if cls in named:
            continue
        for text, _score, (bx1, by1, bx2, by2) in items:
            if kw not in text.replace(" ", ""):
                continue
            cx, cy = (bx1 + bx2) // 2, (by1 + by2) // 2
            best, bd = None, None
            for box in boxes:
                x1, y1, x2, y2 = box
                d = max(max(0, max(x1, cx) - min(x2, cx)),      # 点到矩形的距离
                        max(0, max(y1, cy) - min(y2, cy)))
                if bd is None or d < bd:
                    best, bd = box, d
            if best is not None and bd is not None and bd <= 30:
                named[cls] = best
                break
    return named


def name_boxes(ocr: OcrClient, img, boxes) -> dict:
    """给框命名 —— **两道尝试** ✓

    .. important::
       实测踩过的坑 ✗：全图 OCR **读不到**「本地军团」（那行字又小又暗 ✓），
       但**把那一列裁出来单独 OCR，[1.00] 清清楚楚** ✓✓✓

       所以：全图找不到的类 -> **只把那个框的上沿切出来再 OCR 一遍** ✓
      （窗口的标签行就在框的上沿 ✓）
    """
    boxes = list(boxes)
    named = _match(ocr.read(img), boxes)
    for box in boxes:
        if box in named.values():
            continue
        x1, y1, x2, y2 = box
        region = (x1, y1, x2, min(y2, y1 + 70))          # 上沿一条
        items = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
                 for t, s, b in ocr.read(img, region=region)]
        for cls, b in _match(items, [box]).items():
            named.setdefault(cls, b)
    return named


def overlaps(boxes) -> list:
    """返回互相压边的框对（>1px 才算，1px 是外扩造成的，无所谓 ✓）"""
    bad = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            ox = min(a[2], b[2]) - max(a[0], b[0])
            oy = min(a[3], b[3]) - max(a[1], b[1])
            if ox > 1 and oy > 1:
                bad.append((i, j, ox, oy))
    return bad


def process(ocr: OcrClient, path: Path, *, draw: bool = False) -> tuple:
    """处理一张图 -> ``(ok, named, 说明)``"""
    import cv2

    img = cv2.imread(str(path))
    if img is None:
        return False, {}, "读不了"
    h, w = img.shape[:2]
    cands = find_boxes(img)
    good = [b for b, r in cands if r >= RATIO_MIN]
    junk = [(b, r) for b, r in cands if r < RATIO_MIN]
    named = name_boxes(ocr, img, good)

    reasons = []
    if len(good) not in (WANTED, WANTED + 1):
        reasons.append(f"抠到 {len(good)} 个框（要 7 或 8 —— 8 = 多一扇「生产」✓）")
    missing = [CN[c] for c in CLASSES if c not in named
               and not (c == "prod" and len(good) == WANTED)]   # 7 框样本缺「生产」正常 ✓
    if missing:
        reasons.append(f"命名 {len(named)} 个，缺 {'、'.join(missing)}")
    if len(good) == WANTED + 1 and "prod" not in named:
        reasons.append("抠到 8 个框但「生产」没认出来 ✗（标题被挡了？）")
    ov = overlaps(list(named.values()))
    if ov:
        reasons.append(f"有 {len(ov)} 对压边")

    if not reasons:
        lines = []
        for c, name in enumerate(CLASSES):
            if name not in named:               # 7 框样本没有「生产」✓
                continue
            x1, y1, x2, y2 = named[name]
            lines.append("%d %.6f %.6f %.6f %.6f" % (
                c, (x1 + x2) / 2 / w, (y1 + y2) / 2 / h,
                (x2 - x1) / w, (y2 - y1) / h))
        LABELS.mkdir(parents=True, exist_ok=True)
        (LABELS / f"{path.stem}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    if draw:
        MASKED.mkdir(parents=True, exist_ok=True)
        out = img.copy()
        palette = [(0, 200, 255), (80, 220, 80), (255, 160, 60), (230, 90, 230),
                   (60, 200, 255), (255, 80, 120), (120, 255, 200), (0, 90, 255)]
        for c, name in enumerate(CLASSES):
            if name not in named:
                continue
            x1, y1, x2, y2 = named[name]
            col = palette[c]
            cv2.rectangle(out, (x1, y1), (x2, y2), col, 2)
            cv2.putText(out, name, (x1 + 5, y1 + 26), cv2.FONT_HERSHEY_SIMPLEX,
                        0.75, col, 2, cv2.LINE_AA)
        for box, r in junk:
            cv2.rectangle(out, (box[0], box[1]), (box[2], box[3]), (90, 90, 90), 1)
        cv2.imwrite(str(MASKED / path.name), out)

    detail = "；".join(reasons) if reasons else \
        "OK " + " ".join(f"{CN[c]}{named[c][2]-named[c][0]}x{named[c][3]-named[c][1]}"
                         for c in CLASSES if c in named)
    if junk:
        detail += f"（丢 {len(junk)} 个底色占比 {min(r for _b, r in junk):.0f}% 的假块）"
    return not reasons, named, detail


def main() -> int:
    ap = argparse.ArgumentParser(description="抠窗口整框并写标签")
    ap.add_argument("--all", action="store_true", help="已有标签的也重写")
    ap.add_argument("--only", default="", help="只处理这一张（文件名不带后缀）")
    ap.add_argument("--draw", action="store_true", help="出图到 ui_profiles/yolo/masked/")
    args = ap.parse_args()

    files = sorted(IMAGES.glob("*.png"))
    if args.only:
        files = [p for p in files if p.stem == args.only]
    if not files:
        print(f"{IMAGES} 里没图 —— 先 collect.py 采几张")
        return 1

    ocr = OcrClient()
    n_ok = n_bad = n_skip = 0
    try:
        for p in files:
            lp = LABELS / f"{p.stem}.txt"
            if lp.exists() and not args.all and not args.only:
                n_skip += 1
                continue
            ok, _named, detail = process(ocr, p, draw=args.draw)
            print(f"  {'✓' if ok else '✗'} {p.name}：{detail}")
            if ok:
                n_ok += 1
            else:
                n_bad += 1
    finally:
        ocr.close()

    print(f"\n成功 {n_ok} 张" + (f"，不合格 {n_bad} 张（**没写标签** ✗）" if n_bad else "")
          + (f"，跳过已有 {n_skip} 张" if n_skip else ""))
    if args.draw:
        print(f"图在 {MASKED}")
    print("下一步：uv run python scripts/yolo/train.py --epochs 120 --name win10")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
