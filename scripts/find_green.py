"""找「异常中间那个绿点」✓ —— 只读抓帧 + 颜色统计（不动键鼠 ✓）

用户（2026-10-21 22:1x）："**异常中间都有一个绿点是否可以识别**" ✓ ——
先回答"能不能"：把现场帧里的**亮绿色块**全找出来 ✓，看有几个、多大、在哪 ✓。

    uv run python scripts/find_green.py            # 统计 + 存标注图
    uv run python scripts/find_green.py --show     # 同时存原图
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import settings  # noqa: E402

from autobot.client import BotClient  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="只读：找画面里的亮绿色块（绿点）")
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args(argv)

    bot = BotClient.connect(settings)
    try:
        img = bot.grab()
        out = Path("ui_profiles/yolo")
        out.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out / "green_src.png"), img)

        b, g, r = (img[:, :, i].astype(np.int16) for i in range(3))
        # **亮绿**：G 高、且明显压过 R/B ✓（EVE 的绿色标记都是这种纯绿 ✓）
        mask = ((g > 140) & (g - r > 60) & (g - b > 60)).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        n, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
        blobs = []
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if area < 6:
                continue
            blobs.append((area, x, y, w, h, centroids[i]))
        blobs.sort(reverse=True)
        print(f"亮绿色块：{len(blobs)} 个（面积 >= 6px）")
        for area, x, y, w, h, (cx, cy) in blobs[:12]:
            print(f"   面积 {area:5d}px  框 ({x:4d},{y:4d}) {w:3d}x{h:3d}  "
                  f"中心 ({cx:.0f},{cy:.0f})")

        vis = img.copy()
        for area, x, y, w, h, _c in blobs:
            cv2.rectangle(vis, (x - 3, y - 3), (x + w + 3, y + h + 3), (0, 255, 255), 2)
        cv2.imwrite(str(out / "green_marked.png"), vis)
        print(f"标注图：{out / 'green_marked.png'}")
        print(f"原图：{out / 'green_src.png'}")
        return 0
    finally:
        bot.close()


if __name__ == "__main__":
    raise SystemExit(main())
