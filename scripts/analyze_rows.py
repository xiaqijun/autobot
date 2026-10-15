"""分析：探针扫描器的**行**怎么可靠地切出来。

要做到"选出该刷的"，第一步是知道每一行的位置。三条候选路线：

  A. **左侧图标列**：每行左边有个绿色菱形图标，图标之间的间隔就是行距
  B. **横向分隔线**：行与行之间有细线
  C. **固定行距**：从列头往下按固定间距推

先看原始像素，用数据决定用哪条。文字内容暂时不解析 —— 先解决"行在哪"。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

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

    # 存下来供反复分析
    cv2.imwrite(str(SHOTS / "scan_full.png"), frame)
    crop = frame[win.y:win.bottom, win.x:win.right]
    cv2.imwrite(str(SHOTS / "scan_win.png"), crop)
    print(f"已存 scan_win.png ({crop.shape[1]}x{crop.shape[0]})")

    # ---- A. 左侧图标列：逐行的"内容量" ----
    # 图标列大致在窗口左边 8~34 像素
    strip = crop[:, 6:36]
    gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    # 与列内中位背景的差异 = 内容量
    bg = np.median(gray)
    content = (np.abs(gray.astype(np.int16) - bg) > 25).mean(axis=1)

    print()
    print("= A. 左侧图标列的内容量（每行一个值，y 是窗口内坐标）=")
    print("   y : 内容量   （>0.05 视作有图标）")
    rows_hit: list[int] = []
    for y in range(60, min(crop.shape[0] - 20, 400)):
        bar = "#" * int(content[y] * 60)
        mark = ""
        if content[y] > 0.05:
            rows_hit.append(y)
            mark = "  <"
        if y % 1 == 0 and (content[y] > 0.05 or y % 10 == 0):
            print(f"  {y:>4} : {content[y]:5.3f} {bar}{mark}")

    # 把连续的 y 归并成"图标块"
    blocks: list[tuple[int, int]] = []
    for y in rows_hit:
        if blocks and y - blocks[-1][1] <= 2:
            blocks[-1] = (blocks[-1][0], y)
        else:
            blocks.append((y, y))
    print()
    print(f"  归并出 {len(blocks)} 个图标块：")
    centers = [(a + b) // 2 for a, b in blocks]
    for i, ((a, b), c) in enumerate(zip(blocks, centers)):
        print(f"    第 {i:>2} 块  y {a}~{b}  中心 {c}")
    if len(centers) >= 3:
        pitches = [centers[i] - centers[i - 1] for i in range(1, len(centers))]
        print(f"  行距: {pitches}")
        print(f"  行距中位 {int(np.median(pitches))}  最小 {min(pitches)}  最大 {max(pitches)}")

    # ---- B. 横向分隔线 ----
    print()
    print("= B. 横向变化量（找分隔线）=")
    row_diff = np.abs(np.diff(gray.astype(np.int16), axis=0)).mean(axis=1)
    top = np.argsort(row_diff)[::-1][:20]
    for y in sorted(top.tolist()):
        print(f"  y={y:>4}  行间差 {row_diff[y]:6.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
