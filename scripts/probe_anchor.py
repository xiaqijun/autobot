"""验证：用 EVE 窗口标题栏的按钮组当锚点，能不能定位所有游戏内窗口。

思路
----
每个 EVE 窗口的标题栏右上角都有同一组按钮（``⋮ ▢ — ✕``）。
它**与客户端语言无关**，而且标记着窗口的右上角 —— 找到它就等于找到了窗口。

坑：第一版裁得太宽，把标题栏上方的**亮条**也裁进去了。
均匀亮条在横向滑动时处处高相关，于是匹配出 12 个假阳性（分数全在 0.85+，
y 坐标全是 26 —— 显然是那条亮条本身）。
**模板里绝不能包含长直边**，否则它匹配的是那条边，而不是你要的东西。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.vision import FrameView, Matcher  # noqa: E402

SHOT_DIR = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))

# 由 scripts/probe_view.py 的坐标网格读出
BTN_BOX = (696, 36, 790, 62)


def main() -> None:
    img = cv2.imread(str(SHOT_DIR / "full.png"), cv2.IMREAD_COLOR)
    if img is None:
        print("先跑 scripts/shot.py 抓一帧")
        return
    h, w = img.shape[:2]

    x1, y1, x2, y2 = BTN_BOX
    crop = img[y1:y2, x1:x2]
    cv2.imwrite(str(SHOT_DIR / "anchor.png"),
                cv2.resize(crop, None, fx=6, fy=6, interpolation=cv2.INTER_NEAREST))
    print(f"锚点模板 {BTN_BOX} -> {crop.shape[1]}x{crop.shape[0]} 像素")

    # 先看一眼模板本身"够不够独特"：它的梯度能量
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    print(f"  灰度 均值={g.mean():.1f} 标准差={g.std():.1f}")

    m = Matcher(scales=(1.0,), canny=(60, 160))
    tmpl = m.add("anchor", crop)
    frame = FrameView(img)

    hits = m.find(frame, tmpl, mode="gray", threshold=0.55, max_results=20)
    print(f"\n找到 {len(hits)} 处：")
    print(f"  {'位置':<16} {'分数':<8}  推测窗口右上角")
    print("  " + "-" * 56)
    for hit in hits:
        # 按钮组最右边那个 ✕ 的右缘大致就是窗口右边界
        right = hit.x + (788 - BTN_BOX[0])
        top = hit.y - (BTN_BOX[1] - 38)
        print(f"  ({hit.x:>5},{hit.y:>5})     {hit.score:.3f}   右边界≈{right} 顶边≈{top}")

    # 标到图上
    marked = img.copy()
    for i, hit in enumerate(hits):
        cv2.rectangle(marked, (hit.x - 4, hit.y - 4),
                      (hit.x + hit.w + 4, hit.y + hit.h + 4), (0, 255, 0), 2)
        cv2.putText(marked, f"{i}:{hit.score:.2f}", (hit.x - 4, hit.y - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1, cv2.LINE_AA)
    cv2.imwrite(str(SHOT_DIR / "anchor_hits.png"), marked)

    # 只为查看，缩放一份
    scale = 1400 / w
    cv2.imwrite(str(SHOT_DIR / "anchor_hits_view.png"),
                cv2.resize(marked, (1400, int(h * scale)), interpolation=cv2.INTER_AREA))
    print(f"\n标注图  {SHOT_DIR / 'anchor_hits_view.png'}")
    print(f"模板图  {SHOT_DIR / 'anchor.png'}")


if __name__ == "__main__":
    main()
