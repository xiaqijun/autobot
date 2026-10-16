"""给 YOLO 采数据：把游戏画面存成图片（**标签用 label.py 画**）。

    uv run python scripts/yolo/collect.py --n 5              # 手动：每张按回车
    uv run python scripts/yolo/collect.py --auto 20          # 自动：连采 20 张
    uv run python scripts/yolo/collect.py --n 5 --note moved   # 文件名带说明

采什么，直接决定模型好坏
------------------------
YOLO 学的是**你喂给它的样子** ✓ —— 所以要喂"平时真的会遇到的样子"：

    ✓ 窗口摆在你习惯的位置（这是主场景，多采）
    ✓ 把窗口挪一挪、改改大小，每样采几张
    ✓ **把某个窗口关掉**也采几张（教它"这儿没有窗口"）
    ✓ 总览切到不同页、dock 里 / 太空里，各来几张

.. note::
   采集**不抢焦点** ✓（不像别的脚本那样 input_focus）—— 因为你要一边摆窗口
   一边按回车，抢焦点就没法操作了。
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE.parent.parent / "src"))

from autobot.actions import grab_frame  # noqa: E402
from autobot.window import find_eve_clients, restore_window  # noqa: E402

IMAGES = _HERE.parent.parent / "ui_profiles" / "yolo" / "images"
"""图片存这儿（label.py 默认从这里读）。"""


def main() -> int:
    ap = argparse.ArgumentParser(description="给 YOLO 采数据（存画面）")
    ap.add_argument("--n", type=int, default=1, help="手动模式采几张（每张按回车）")
    ap.add_argument("--auto", type=int, default=0, help="自动模式采几张（不等回车）")
    ap.add_argument("--every", type=float, default=3.0, help="自动模式的间隔（秒）")
    ap.add_argument("--note", default="", help="文件名里加个说明，如 --note moved")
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

    import cv2

    IMAGES.mkdir(parents=True, exist_ok=True)
    total = args.auto or args.n
    manual = not args.auto
    print(f"存到 {IMAGES}")
    if manual:
        print("（摆好画面再按回车；采集不会抢焦点，你可以边摆边采）")

    got = 0
    for i in range(total):
        if manual:
            try:
                input(f"  [{i + 1}/{total}] 按回车采集… ")
            except EOFError:
                print("（没有交互终端 —— 转自动模式）")
                manual = False
        img = grab_frame(client).image
        tag = f"_{args.note}" if args.note else ""
        name = datetime.now().strftime("%Y%m%d_%H%M%S") + tag + ".png"
        cv2.imwrite(str(IMAGES / name), img)
        got += 1
        print(f"  ✓ {name}   {img.shape[1]}x{img.shape[0]}")
        if not manual and i + 1 < total:
            time.sleep(args.every)

    print(f"采了 {got} 张 -> {IMAGES}")
    print("下一步：uv run python scripts/yolo/label.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
