"""轻量标注器：给 YOLO 画"窗口框"（OpenCV 窗口，不依赖任何标注软件）。

    uv run python scripts/yolo/label.py
    uv run python scripts/yolo/label.py --start 5      # 从第 5 张开始

操作
----
    左键拖    画一个新框
    左键点    选中已有的框（点空白 = 取消选中）
    D / ←退格 删掉选中的框
    1 2 3 4   给"选中的 / 接下来画的"框定类
                  1 扫描器   2 总览   3 本地(Local)   4 跃迁窗口
    C         **把上一张的框原样抄过来** —— 布局没变时这么标最快 ✓
    A         清空这张的框
    S         保存
    N / P     下一张 / 上一张（会自动保存）
    Q / Esc   退出（自动保存）

为什么要有「C 抄上一张」
-----------------------
窗口**绝大多数时候都摆在同一处** ✓ —— 一张张手工拖 20 遍纯属浪费 ✗。
标好第一张，之后一路 ``C → N → C → N`` 就行 ✓。
真挪过窗口的那张**要动手拖** ✓ —— 那种样本最值钱（模型才有泛化 ✗）。

标签存成 YOLO 格式：``ui_profiles/yolo/labels/<同名>.txt``
    每行 ``类别 中心x 中心y 宽 高``（0~1 归一化）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

_HERE = Path(__file__).resolve().parent
ROOT = _HERE.parent.parent
IMAGES = ROOT / "ui_profiles" / "yolo" / "images"
LABELS = ROOT / "ui_profiles" / "yolo" / "labels"

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly", "safespot", "drones",
           "prod"]
CLASS_CN = ["扫描器", "跃迁窗口", "本地(Local)", "刷怪(总览)", "友军(总览)", "安全点",
            "无人机", "生产"]
COLORS = [(0, 200, 255), (80, 220, 80), (255, 160, 60), (230, 90, 230), (60, 200, 255),
          (255, 80, 120), (120, 255, 200), (0, 90, 255)]

WIN = "yolo_label"
MAX_W, MAX_H = 1720, 860
"""窗口最大尺寸 —— 留出标题栏和任务栏的位置，别让关键部分被挡在外面。"""

S: dict = {}


def _to_img(x: int, y: int) -> tuple[int, int]:
    px, py = S["pad"]
    sc = S["scale"]
    return int((x - px) / sc), int((y - py) / sc)


def _to_win(x: float, y: float) -> tuple[int, int]:
    px, py = S["pad"]
    sc = S["scale"]
    return int(x * sc + px), int(y * sc + py)


def _hit(x: int, y: int) -> int:
    """点 (x,y)（图片坐标）落在哪个框里 —— 从后往前找，后画的在上。"""
    for i in range(len(S["boxes"]) - 1, -1, -1):
        _c, x1, y1, x2, y2 = S["boxes"][i]
        if x1 <= x <= x2 and y1 <= y <= y2:
            return i
    return -1


def render() -> None:
    img = S["img"]
    h, w = img.shape[:2]
    sc = min(1.0, MAX_W / w, MAX_H / h)
    S["scale"] = sc
    nw, nh = max(1, int(w * sc)), max(1, int(h * sc))
    disp = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA) if sc < 1.0 else img.copy()
    S["pad"] = (0, 0)
    for i, (c, x1, y1, x2, y2) in enumerate(S["boxes"]):
        p1, p2 = _to_win(x1, y1), _to_win(x2, y2)
        col = COLORS[c]
        cv2.rectangle(disp, p1, p2, col, 3 if i == S["sel"] else 1)
        cv2.putText(disp, f"{c + 1} {CLASS_CN[c]}", (p1[0] + 2, max(14, p1[1] - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 1, cv2.LINE_AA)
    if S.get("drag_from") is not None:
        p1, p2 = _to_win(*S["drag_from"]), _to_win(*S["drag_to"])
        cv2.rectangle(disp, p1, p2, COLORS[S["cur"]], 1)
    cv2.putText(disp, f"{S['i'] + 1}/{len(S['files'])}  {S['stem']}   "
                      f"下一个框的类：{S['cur'] + 1} {CLASS_CN[S['cur']]}"
                      f"   (C 抄上一张 / S 保存 / N 下一张 / Q 退出)",
                (8, nh - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
    cv2.imshow(WIN, disp)


def on_mouse(event, x, y, _flags, _param) -> None:
    if S["img"] is None:
        return
    if event == cv2.EVENT_LBUTTONDOWN:
        S["drag_from"] = _to_img(x, y)
        S["drag_to"] = S["drag_from"]
    elif event == cv2.EVENT_MOUSEMOVE and S.get("drag_from") is not None:
        S["drag_to"] = _to_img(x, y)
    elif event == cv2.EVENT_LBUTTONUP and S.get("drag_from") is not None:
        x1, y1 = S["drag_from"]
        x2, y2 = _to_img(x, y)
        S["drag_from"] = None
        if abs(x2 - x1) < 6 or abs(y2 - y1) < 6:
            S["sel"] = _hit(x2, y2)          # 小拖动 = 点选
        else:
            S["boxes"].append([S["cur"], min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)])
            S["sel"] = len(S["boxes"]) - 1
    render()


def load(i: int) -> None:
    S["i"] = i
    path = S["files"][i]
    S["stem"] = path.stem
    img = cv2.imread(str(path))
    if img is None:
        raise SystemExit(f"读不了图片：{path}")
    S["img"] = img
    S["boxes"], S["sel"], S["cur"] = [], -1, 0
    lp = LABELS / f"{path.stem}.txt"
    if lp.exists():
        h, w = img.shape[:2]
        for line in lp.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) != 5:
                continue
            c, cx, cy, bw, bh = int(parts[0]), *map(float, parts[1:])
            S["boxes"].append([c,
                               int((cx - bw / 2) * w), int((cy - bh / 2) * h),
                               int((cx + bw / 2) * w), int((cy + bh / 2) * h)])
    render()


def save() -> None:
    if S["img"] is None:
        return
    h, w = S["img"].shape[:2]
    lp = LABELS / f"{S['stem']}.txt"
    if not S["boxes"]:
        if lp.exists():
            lp.unlink()
        return
    lines = []
    for c, x1, y1, x2, y2 in S["boxes"]:
        lines.append(f"{c} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} "
                     f"{(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
    LABELS.mkdir(parents=True, exist_ok=True)
    lp.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="给窗口画框（YOLO 标注）")
    ap.add_argument("--images", type=Path, default=IMAGES, help="图片目录")
    ap.add_argument("--start", type=int, default=1, help="从第几张开始（1 起）")
    args = ap.parse_args()

    if not args.images.exists():
        print(f"没有图片目录 {args.images} —— 先采数据：")
        print("    uv run python scripts/yolo/collect.py --n 5")
        return 1
    files = sorted(p for p in args.images.iterdir() if p.suffix.lower() in (".png", ".jpg"))
    if not files:
        print(f"{args.images} 里没有图片 —— 先跑 collect.py")
        return 1
    S["files"] = files
    LABELS.mkdir(parents=True, exist_ok=True)

    print(f"共 {len(files)} 张，已标的：{len(list(LABELS.glob('*.txt')))} 张")
    print("  1 扫描器   2 跃迁窗口   3 本地(Local)   4 刷怪(总览)   5 友军(总览)")
    print("  拖 = 画框 · 点 = 选中 · D = 删 · C = 抄上一张 · S = 存 · N/P = 翻页 · Q = 退")

    cv2.namedWindow(WIN, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(WIN, on_mouse)
    load(min(max(args.start, 1), len(files)) - 1)
    prev: list | None = None

    while True:
        k = cv2.waitKey(30) & 0xFF
        if k in (ord("q"), 27):
            save()
            break
        if k in (ord("1"), ord("2"), ord("3"), ord("4"), ord("5")):
            c = k - ord("1")
            if S["sel"] >= 0:
                S["boxes"][S["sel"]][0] = c
            S["cur"] = c
            render()
        elif k in (ord("d"), 8):
            if S["sel"] >= 0:
                S["boxes"].pop(S["sel"])
                S["sel"] = -1
                render()
        elif k == ord("a"):
            S["boxes"], S["sel"] = [], -1
            render()
        elif k == ord("c"):
            if prev:
                S["boxes"] = [list(b) for b in prev]
                S["sel"] = -1
            render()
        elif k == ord("s"):
            save()
            print(f"  已存 {S['stem']}.txt（{len(S['boxes'])} 个框）")
        elif k in (ord("n"), ord("p")):
            save()
            prev = [list(b) for b in S["boxes"]]
            nxt = S["i"] + (1 if k == ord("n") else -1)
            if 0 <= nxt < len(S["files"]):
                load(nxt)
        elif cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:
            save()
            break

    cv2.destroyAllWindows()
    print(f"标了 {len(list(LABELS.glob('*.txt')))} 张 -> {LABELS}")
    print("下一步：uv run python scripts/yolo/train.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
