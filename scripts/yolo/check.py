"""验一验 YOLO 认窗口**准不准** —— 跟 OCR 真值对比、算 IoU、出对比图。

    uv run python scripts/yolo/check.py              # 抓一帧来比，出 check.png
    uv run python scripts/yolo/check.py --image xxx.png

为什么拿 OCR 当真值
-------------------
我们没人工标注的"标准答案"，但 **OCR 的窗口框是从真读到的文字位置量出来的** ✓，
对"窗口在哪儿"这件事足够可信 ✓ —— 拿来当基准正合适 ✓

（这也正是播种器值得信的原因：它量的不是猜的坐标，是**真的读到的字** ✓）

图怎么看
--------
    粗彩框  = YOLO 认出来的
    细白框  = OCR 量出来的（真值）
    两者贴在一起 = 准 ✓    拉得越开 = 越不准 ✗
    图左上角打出每类的 **IoU**（面积交并比，100% = 完全重合）
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE.parent.parent / "src"))

import cv2  # noqa: E402

import seed as sd  # noqa: E402
from detect import find_windows, load_model  # noqa: E402
from rapid_read import OcrClient  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.window import find_eve_clients, restore_window  # noqa: E402

YOLO_DIR = _HERE.parent.parent / "ui_profiles" / "yolo"


def iou(a, b) -> float:
    """两个框的交并比（1.0 = 完全重合）。"""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix = max(0, min(ax2, bx2) - max(ax1, bx1))
    iy = max(0, min(ay2, by2) - max(ay1, by1))
    inter = ix * iy
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / union if union > 0 else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description="YOLO 认窗口 vs OCR 真值：算 IoU 出对比图")
    ap.add_argument("--image", default="", help="用这张图（默认抓当前画面）")
    ap.add_argument("--out", default="", help="输出图路径（默认 ui_profiles/yolo/check.png）")
    args = ap.parse_args()

    if args.image:
        img = cv2.imread(args.image)
        if img is None:
            print(f"读不了 {args.image}")
            return 1
        print(f"用图 {args.image}  {img.shape[1]}x{img.shape[0]}")
    else:
        clients = find_eve_clients()
        if not clients:
            print("没找到 EVE 客户端")
            return 1
        client = clients[0]
        if not client.capturable:
            restore_window(client.hwnd, activate=True)
            time.sleep(1.2)
            client = find_eve_clients()[0]
        img = grab_frame(client).image
        print(f"抓了一帧  {img.shape[1]}x{img.shape[0]}")

    # ---- YOLO 的答案 ----
    t0 = time.time()
    wins = find_windows(load_model(), img)
    t_yolo = time.time() - t0

    # ---- OCR 的答案（真值）----
    t0 = time.time()
    ocr = OcrClient()
    try:
        truth: dict = {}
        for rect, texts in sd.cluster(ocr.read(img)):
            name = sd.classify(texts)
            if name and name not in truth:
                truth[name] = rect
    finally:
        ocr.close()
    t_ocr = time.time() - t0

    # ---- 对比 ----
    out = img.copy()
    rows, rows_en = [], []          # 中文给终端，ASCII 给图（cv2 画不了中文 ✗）
    for name in sd.CLASSES:
        cn = sd.CLASS_CN[name]
        if name in wins and name in truth:
            v = iou(wins[name], truth[name])
            tag = "OK " if v >= 0.5 else ("~  " if v >= 0.3 else "BAD")
            rows.append(f"{tag} {cn:<10} IoU {v * 100:5.1f}%")
            rows_en.append(f"{tag} {name:<9} IoU {v * 100:5.1f}%")
        elif name in wins:
            rows.append(f"BAD {cn:<10} 只有 YOLO 认出来")
            rows_en.append(f"BAD {name:<9} only YOLO")
        elif name in truth:
            rows.append(f"BAD {cn:<10} 只有 OCR 认出来")
            rows_en.append(f"BAD {name:<9} only OCR")
        else:
            rows.append(f"--  {cn:<10} 两边都没有")
            rows_en.append(f"--  {name:<9} neither")

    for name, (x1, y1, x2, y2) in wins.items():
        col = sd.COLORS[sd.CLASSES.index(name)]
        cv2.rectangle(out, (x1, y1), (x2, y2), col, 3)
        cv2.putText(out, f"YOLO {name}", (x1 + 4, y1 + 24),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, col, 2, cv2.LINE_AA)
    for name, (x1, y1, x2, y2) in truth.items():
        cv2.rectangle(out, (x1, y1), (x2, y2), (255, 255, 255), 1)
        cv2.putText(out, f"OCR {name}", (x1 + 4, y2 - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)

    # 左上角糊一块底，把结果打上去
    cv2.rectangle(out, (0, 0), (400, 30 + 24 * len(rows_en)), (0, 0, 0), -1)
    cv2.putText(out, "thick=YOLO  thin=OCR truth", (10, 22),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (220, 220, 220), 1, cv2.LINE_AA)
    for i, line in enumerate(rows_en):
        col = (120, 255, 120) if line.startswith("OK") else (
            (120, 200, 255) if line.startswith("~") else (120, 120, 255))
        cv2.putText(out, line, (10, 46 + 24 * i),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.58, col, 1, cv2.LINE_AA)

    dst = Path(args.out) if args.out else YOLO_DIR / "check.png"
    cv2.imwrite(str(dst), out)

    print(f"YOLO {len(wins)} 个（{t_yolo:.2f}s，含模型加载） / "
          f"OCR {len(truth)} 个（{t_ocr:.2f}s）")
    for line in rows:
        print(f"  {line}")
    print(f"对比图：{dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
