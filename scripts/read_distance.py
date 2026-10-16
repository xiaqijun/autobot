"""读总览第一行的**距离**（OCR）—— 用来判断"是不是贴着建筑"。

    uv run python scripts/read_distance.py            # 读第一行
    uv run python scripts/read_distance.py --rows 3   # 读前三行
    uv run python scripts/read_distance.py --save      # 把裁片存下来看

为什么这里可以用 OCR（而认异常名字那条路被否决了）
--------------------------------------------------
两者难度差着量级：

    异常名字   中文长串、12px、游戏自己截断   -> 认不准（已实测否决）
    距离       0 m / 12.4 AU / 1,121 k       -> **短、纯数字+字母、格式固定**
                                                而且英文/数字是 OCR 的主场 ✓

而且我们**不需要读得很准** —— 只要分清两类：

    "0 m" / 很小的米数   -> 贴着（挂在建筑上）
    "几个 AU" / "几千 k" -> 还有距离

所以就算偶尔把 8 认成 3，只要单位（m / AU / k）读对就够了。

怎么读得准一点
--------------
* **放大**：12px 的字直接喂 tesseract 基本没戏，先放大 4 倍（用最近邻，
  别用插值 —— 插值会把笔画糊掉）
* **psm 7**：当"单行文字"处理
* **白名单**：只允许 ``0123456789.,kmAU `` —— 排除掉一切无关字符
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import numpy as np  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

X1, Y1 = 1400, 235
"""总览区域左上角（和 friendly_check.DEFAULT_REGION 一致）。"""

ROW_H = 25
"""总览行高（实测：行 y≈265、290、315…）。"""

DIST_X1, DIST_X2 = 72, 150
"""距离列相对区域左边的范围。

.. important::
   左边要**跳过那个图标**。实测裁片 1438~1482 里拍到的是一整块图标 +
   半个数字（"3" 被切掉），所以往右挪到 72~150（屏幕 x 1472~1550）。
"""

TESS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
"""tesseract 的位置。"""

SCALE = 4
"""放大倍数。12px 的字不放大，tesseract 基本读不出来。"""

WHITELIST = "0123456789.,kmAU "
"""只允许这些字符 —— 排除一切无关字符，能显著提高准确率。"""


def read_cell(img, x1: int, y1: int, x2: int, y2: int, *, scale: int = SCALE) -> str:
    """把一小块裁片喂给 tesseract，返回识别出的文字。"""
    import cv2

    cell = img[y1:y2, x1:x2]
    if cell.size == 0:
        return ""
    # 放大 + 转灰度 + 二值化（背景很暗、字很亮，用固定阈值就够）
    big = cv2.resize(cell, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
    _, thr = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)
    # tesseract 喜欢"黑字白底"，我们正好相反（亮字暗底）—— 反一下
    thr = 255 - thr
    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    cv2.imwrite(tmp, thr)
    try:
        out = subprocess.run(
            [TESS, tmp, "stdout", "--psm", "7",
             "-c", f"tessedit_char_whitelist={WHITELIST}"],
            capture_output=True, text=True, timeout=20,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        return f"<tesseract 失败: {e}>"
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def is_close(text: str) -> bool | None:
    """读出来的距离算不算"贴着"。

    返回 ``True`` = 贴着（0 m / 很小的米数）、``False`` = 还有距离、
    ``None`` = 读不出来。
    """
    # OCR 出来要**容错地**解析：实测会读到 ``35.5AU``（缺空格）、
    # ``208 AU.``（多个尾巴句点）、``516 AU``(正常) —— 空格和多余标点都得吃掉。
    t = re.sub(r"[^0-9.a-z]", "", text.strip().lower().replace(",", "")).rstrip(".")
    if not t:
        return None
    m = re.match(r"^([\d.]+)(au|km|k|m)?$", t)
    if not m:
        return None
    try:
        n = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2) or ""
    if unit == "au" or unit == "k":
        return n <= 0.001          # AU / 千公里 = 有距离
    return n <= 5000               # 米：几千以内算贴着（建筑体量就这么大）
    # 单位读不出来时按"米"处理 —— 保守（宁可判成"有距离"）


def main() -> int:
    ap = argparse.ArgumentParser(description="OCR 读总览的距离")
    ap.add_argument("--rows", type=int, default=1, help="读前几行（默认 1）")
    ap.add_argument("--save", action="store_true", help="把裁片存下来看")
    args = ap.parse_args()

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了 —— 自动还原…")
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        client = find_eve_clients()[0]

    with input_focus(client.hwnd):
        time.sleep(0.4)
        img = grab_frame(client).image

    print(f"总览区域 ({X1},{Y1})   距离列 x {X1 + DIST_X1}~{X1 + DIST_X2}")
    for i in range(args.rows):
        top = Y1 + 30 + i * ROW_H
        text = read_cell(img, X1 + DIST_X1, top, X1 + DIST_X2, top + 20)
        close = is_close(text)
        tag = "贴着" if close else ("还有距离" if close is False else "读不出来")
        print(f"  第 {i + 1} 行: 读到 {text!r:<14} -> {tag}")
        if args.save:
            import cv2
            d = Path("ui_profiles/ocr")
            d.mkdir(parents=True, exist_ok=True)
            cell = img[top:top + 20, X1 + DIST_X1:X1 + DIST_X2]
            cv2.imwrite(str(d / f"row{i}.png"),
                        cv2.resize(cell, None, fx=6, fy=6,
                                   interpolation=cv2.INTER_NEAREST))
    if args.save:
        print("  裁片已存 ui_profiles/ocr/row*.png（放大 6 倍，可以看看字清不清楚）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
