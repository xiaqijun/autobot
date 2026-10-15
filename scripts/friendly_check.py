"""看总览里有没有**友军**（按颜色认，不认字）。

    uv run python scripts/friendly_check.py --calibrate    # 标定：看看现在有几块蓝
    uv run python scripts/friendly_check.py                # 判定：有友军 / 没友军

为什么按颜色认
--------------
用户："识别颜色就行了都是蓝色的"。

比认字稳得多：不用 OCR、不用模板、不依赖字体和分辨率 —— 只数"这一片区域里
有多少个友军蓝的像素"。而且总览里**蓝色就是友军**（EVE 按声望上色），
规则本身就很干净。

实测到的颜色（2026-10-15）
--------------------------
    友军蓝 = RGB(102, 204, 255)   ← 天蓝，BGR 顺序是 (255, 204, 102)

判定区域
--------
默认取**屏幕右上角那一块**（总览的默认位置），可用 ``--region x1,y1,x2,y2``
改成你界面里总览的实际位置。**先跑 --calibrate 看一眼**：

* 如果"蓝像素"全是 0 或者只有几百个、还都挤在标题栏 —— 多半是区域没框对，
  或者「友军」标签页没切过来
* 正常有友军在图上时，行列表那一带会出现几十上百个像素的蓝带

用法（当模块）
--------------
    from friendly_check import has_friendly
    if has_friendly(client): ...      # 有友军

.. note::
   **这一版只判定，不做任何点击** —— 切标签页（切到「友军」）留给你手动，
  或者以后单独做。因为切标签页要认标签的位置，那是另一件事。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import numpy as np  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

FRIEND_BGR = (255, 204, 102)
"""友军蓝（BGR）。实测值。"""

DEFAULT_REGION = (1400, 235, 1910, 700)
"""默认判定区域 ``(x1, y1, x2, y2)`` —— **只框总览的行列表**。

.. important::
   上边界不能太高。实测：``y 163~174`` 是标题「总览（航行：空阔）」、
   ``y 200~214`` 是标签栏上「友军」那个字的蓝色图标 —— 两处都是 **UI 自己的蓝**，
   框进去就会**一直误报"有友军"**（实测 586 个像素、远超阈值 40）。

   ``y >= 235`` 往下才是数据行。区域顶部那 120px 全是 UI 装饰。
"""

TOL = 60
"""颜色容差：|通道差| 都在这个范围内就算同一个颜色。"""

MIN_PIXELS = 40
"""蓝像素少于这么多就认为**没有友军**（挡掉抗锯齿边缘那一两个像素）。"""


def blue_mask(img, region, *, tol: int = TOL):
    """在 ``region`` 里找出"友军蓝"的像素，返回布尔矩阵。"""
    x1, y1, x2, y2 = region
    h, w = img.shape[:2]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    roi = img[y1:y2, x1:x2].astype(int)
    if roi.size == 0:
        return np.zeros((0, 0), dtype=bool), (x1, y1, x2, y2)
    ref = np.array(FRIEND_BGR, dtype=int)
    diff = np.abs(roi - ref).max(axis=2)
    return diff <= tol, (x1, y1, x2, y2)


def count_friendly(img, region=DEFAULT_REGION, *, tol: int = TOL) -> int:
    """这一片区域里有多少个友军蓝的像素。"""
    mask, _ = blue_mask(img, region, tol=tol)
    return int(mask.sum())


def bands_of(mask, offset_y: int, *, gap: int = 3) -> list[tuple[int, int, int]]:
    """把蓝像素按横带归拢，返回 ``[(屏幕 y1, y2, 像素数), ...]``。"""
    ys = np.where(mask.any(axis=1))[0]
    if len(ys) == 0:
        return []
    out: list[tuple[int, int, int]] = []
    start = prev = int(ys[0])
    for y in ys[1:]:
        y = int(y)
        if y - prev > gap:
            out.append((offset_y + start, offset_y + prev, int(mask[start:prev + 1].sum())))
            start = y
        prev = y
    out.append((offset_y + start, offset_y + prev, int(mask[start:prev + 1].sum())))
    return out


def has_friendly(client, region=DEFAULT_REGION, *, tol: int = TOL,
                 minimum: int = MIN_PIXELS) -> tuple[bool, int]:
    """抓一帧看总览里有没有友军。返回 ``(有没有, 蓝像素数)``。"""
    img = grab_frame(client).image
    n = count_friendly(img, region, tol=tol)
    return n >= minimum, n


def parse_region(s: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in s.replace("，", ",").split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("区域要写成 x1,y1,x2,y2 四个整数")
    return tuple(int(p) for p in parts)  # type: ignore[return-value]


def main() -> int:
    ap = argparse.ArgumentParser(description="看总览里有没有友军（按颜色认）")
    ap.add_argument("--region", type=parse_region, default=DEFAULT_REGION,
                    help=f"判定区域 x1,y1,x2,y2（默认 {DEFAULT_REGION}）")
    ap.add_argument("--tol", type=int, default=TOL, help=f"颜色容差（默认 {TOL}）")
    ap.add_argument("--min", dest="minimum", type=int, default=MIN_PIXELS,
                    help=f"少于此像素数就认为没有友军（默认 {MIN_PIXELS}）")
    ap.add_argument("--calibrate", action="store_true",
                    help="标定：把蓝像素按横带打出来，方便调区域和阈值")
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
        if not client.capturable:
            print("  ❌ 还原后还是抓不到画面")
            return 1

    with input_focus(client.hwnd):
        time.sleep(0.5)
        img = grab_frame(client).image

    mask, (x1, y1, x2, y2) = blue_mask(img, args.region, tol=args.tol)
    n = int(mask.sum())
    total = max(1, mask.size)
    print(f"区域 ({x1},{y1})-({x2},{y2})  {x2 - x1}x{y2 - y1}")
    print(f"  友军蓝 {n} 像素（{100 * n / total:.2f}%）"
          f"   容差 ±{args.tol}   判定阈值 {args.minimum}")

    if args.calibrate:
        bands = bands_of(mask, y1)
        if not bands:
            print("  ⚠️ 一个蓝像素都没有 —— 区域没框对，或者总览没切到「友军」页")
        else:
            print(f"  分布在 {len(bands)} 条横带（屏幕 y 坐标）：")
            for a, b, cnt in bands[:20]:
                mark = "  ← 在行列表区" if a > y1 + 120 else ""
                print(f"    y {a:>4}~{b:<4}  {cnt:>5} 像素{mark}")
            if len(bands) > 20:
                print(f"    …… 还有 {len(bands) - 20} 条")
        print()
        print("  怎么读这个结果：")
        print("    · 蓝带都在**标题/标签栏**那一带（区域顶部 120px 内）")
        print("      -> 那是 UI 自己的蓝色，不算友军；行列表区应当是空的")
        print("    · 行列表区出现蓝带 -> 那才是有友军")
        print(f"    · 觉得敏感就调 --tol（现在 ±{args.tol}）或 --min（现在 {args.minimum}）")
        return 0

    ok = n >= args.minimum
    print(f"  → {'有友军 ✅' if ok else '没有友军'}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
