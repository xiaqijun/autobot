"""RapidOCR 读界面文字（CLI 壳子 ✓）—— 逻辑在 :mod:`autobot.ocr` ✓

    uv run python scripts/rapid_read.py              # 读总览区域
    uv run python scripts/rapid_read.py --full       # 读整个画面
    uv run python scripts/rapid_read.py --rows 3     # 只看前 3 行
    uv run python scripts/rapid_read.py --distances  # 只列距离 + 判"贴着/有距离"

其他地方怎么用 ✓：

    from autobot.client import BotClient          # 长跑主进程（OCR 走子进程 ✓）
    from autobot.ocr import OcrClient             # 短命脚本直接用也行 ✓

    ⚠️ **主进程里不要直接 ``ocr()``** ✗ —— onnxruntime 跑过一次之后抓帧必崩
    （访问违例 ✓，见 ``autobot/ocr_worker.py`` 的记录 ✓）
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from autobot.actions import grab_frame  # noqa: E402
from autobot.ocr import (  # noqa: E402,F401  —— 老名字全部转发 ✓
    DIST_RE,
    ROW_TOL,
    OcrClient,
    distances,
    first_distance,
    is_close,
    ocr,
    print_items,
)
from autobot.tint import DEFAULT_REGION, parse_region  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="RapidOCR 读界面文字（文字 + 位置一次拿到）")
    ap.add_argument("--region", type=parse_region, default=None,
                    help=f"要读的区域；默认总览 {DEFAULT_REGION}")
    ap.add_argument("--full", action="store_true", help="读整个画面（忽略 --region）")
    ap.add_argument("--rows", type=int, default=0, help="只看前几行（0 = 全看）")
    ap.add_argument("--distances", action="store_true",
                    help="只列距离（由上到下）并判\"贴着/有距离\" —— 判在不在建筑上用这个")
    ap.add_argument("--save", action="store_true", help="把读的区域存图（ui_profiles/ocr/）")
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

    region = None if args.full else (args.region or DEFAULT_REGION)
    with input_focus(client.hwnd):
        time.sleep(0.4)
        img = grab_frame(client).image

    if region:
        x1, y1, x2, y2 = region
        print(f"读区域 ({x1},{y1})-({x2},{y2})   {x2 - x1}x{y2 - y1}")
        if args.save:
            import cv2
            d = Path("ui_profiles/ocr")
            d.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(d / "region.png"), img[y1:y2, x1:x2])
            print("  区域图已存 ui_profiles/ocr/region.png")
        off_x, off_y = x1, y1
    else:
        print("读整个画面")
        if args.save:
            import cv2
            d = Path("ui_profiles/ocr")
            d.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(d / "full.png"), img)
            print("  全屏图已存 ui_profiles/ocr/full.png")
        off_x, off_y = 0, 0

    t0 = time.time()
    items = ocr(img, region=region)
    print(f"耗时 {time.time() - t0:.2f}s")
    print()

    if args.distances:
        ds = distances(items)
        if not ds:
            print("  没找到带单位的距离 ✗（区域对不对？）")
        else:
            print(f"距离（由上到下，共 {len(ds)} 个）：")
            for i, (text, score, box) in enumerate(ds):
                v = is_close(text)
                tag = "贴着" if v else ("还有距离" if v is False else "认不出")
                mark = "   ← **最近的**" if i == 0 else ""
                print(f"    {i + 1:>2}. [{score:.2f}] {text:<10} -> {tag}{mark}")
        print()
        fd = first_distance(items)
        if fd:
            v = is_close(fd[0])
            print(f"  最近的物体：{fd[0]!r}  (屏幕 y≈{fd[2][1] + off_y})"
                  f"  -> {'**贴着**' if v else ('还有距离' if v is False else '认不出')}")
            if v is True:
                print("  => 判定：**在建筑上** ✓")
            elif v is False:
                print("  => 判定：不在建筑上（最近的物体还有距离）")
            else:
                print("  => 判定：不确定 —— 距离文字读不出单位，别硬判")
        return 0

    print_items(items, off_x=off_x, off_y=off_y, rows=args.rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
