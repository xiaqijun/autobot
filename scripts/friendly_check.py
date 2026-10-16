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

DEFAULT_REGION = (1400, 170, 1910, 700)
"""总览列表区域 ``(x1, y1, x2, y2)``。

.. important::
   上边界原来写的 **235，把前两行整个切掉了** ✗ —— 实测：

        y≈148  标签栏（跃迁/作战/…）
        y≈181  **列标题**（距离 | 名字 | 类型 | 速度 | 联盟）
        y≈200  **第一行数据**（0m | 空堡 | [FRT]）  ← 被切掉的就是它

   后果是**假阴性**：最上面那一行读不到，于是"最近的物体"变成了第二行
   （0.4AU），判成"不在建筑上" ✗ —— 而实际上就挂在那个空堡上 ✓。

   RapidOCR 之所以能发现，是因为它读到了列标题「距离/名字/类型/速度/联盟」，
   一眼看出上面还有内容 —— 手工拍坐标永远发现不了这种事 ✗。
"""
"""默认判定区域 ``(x1, y1, x2, y2)`` —— **只框总览的行列表**。

.. important::
   上边界不能太高。实测：``y 163~174`` 是标题、``y 200~214`` 是标签栏上
   「友军」那个字的蓝色图标 —— 两处都是 **UI 自己的蓝**，框进去会一直误报。
   ``y >= 235`` 往下才是数据行。

   下边界也别压到最底 —— 总览下沿之外是太空背景（纯灰），虽然不会误报，
   但会把区域摊大、拖慢一点。
"""

MIN_ROW_FRAC = 0.45
"""一条扫描线上，偏蓝像素占比超过它就认为**这一行是友军底纹**（总览用）。"""

MIN_ENEMY_PIXELS = 20
"""本地名单里，一条横带上至少这么多**红像素**才算一个红名。
   **本地名单和总览的判据不一样 —— 这一点是实测撞出来的。**

   * 总览里的友军是**整行蓝色底纹**（占比 93%）-> 用"整行占比"
   * 本地里的红名是**字是红的**，底纹还是深灰 -> 占比只有 6~7%，
     用"整行占比"**永远认不出来**（实测：有红名时最高一条线才 7.0%）

   所以本地要用"**这一带上红像素够多**"。实测两组数据把阈值分得很开：

       有红名：337 个红像素集中在 y 436~447（约 12 条线，每线约 28 个）
       没红名：全区只有 44 个，散在各处，单线最多 8 个
"""

MIN_ROW_LINES = 4
"""连续这么多条扫描线都偏蓝，才算**一条友军行**。

.. important::
   实测标定过：友军那条蓝色底纹**只有 4~5 条扫描线高**，但**宽度占比 92.5%**
   （横跨整个总览）。一开始按"一行该有 20 像素高"定成 10，整条被滤掉了。

   教训：**别拿行高当依据，拿宽度占比当依据** —— 文字边缘、图标碎块不可能
   占满整行宽度，但很容易占掉好几条线。
"""

BLUE_MIN_B = 24
"""偏蓝像素的蓝通道下限 —— 总览背景是 ``RGB(12,12,12)``，比它亮一点才算底纹。"""


LOCAL_REGION = (50, 330, 250, 700)
"""本地(Local)名单的区域 —— 屏幕**左侧**那一栏，标题「本地 (N)」下面。

实测（2026-10-15，1920x1032）：本地名单从 y≈370 起，每行约 16px，
x 从 60 到 230 左右。上下都留了余量，免得界面挪一点就框空。
"""

RED_MIN_R = 24
"""偏红像素的红通道下限（和 :data:`BLUE_MIN_B` 对称）。"""


def tint_of(img, region, kind: str = "blue"):
    """``region`` 里"偏蓝"或"偏红"的像素（布尔矩阵）+ 实际用的区域。

    判据刻意做得**很宽**：只要目标通道压过另外两个一点就算。因为这些标记是
    **整行的底纹**（不是文字），而且可能很暗；而列表背景是纯灰的
    ``RGB(12,12,12)``（三通道相等），所以"略偏色"就已经是信号了。

    :param kind: ``"blue"`` = 友军（总览里蓝色底纹的行）；
                 ``"red"`` = 敌人（本地名单里红色底纹的行）。
    """
    x1, y1, x2, y2 = region
    h, w = img.shape[:2]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    roi = img[y1:y2, x1:x2].astype(int)
    if roi.size == 0:
        return np.zeros((0, 0), dtype=bool), (x1, y1, x2, y2)
    b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
    if kind == "red":
        tint = (r - b > 8) & (r - g > 4) & (r > RED_MIN_R)
    else:
        tint = (b - r > 8) & (b - g > 4) & (b > BLUE_MIN_B)
    return tint, (x1, y1, x2, y2)


def blue_tint(img, region):
    """``region`` 里"偏蓝底纹"的像素（友军）。保留旧名字，等价于 ``tint_of(..., 'blue')``。"""
    return tint_of(img, region, "blue")


def blue_rows(tint, offset_y: int, region_w: int, *, gap: int = 2):
    """把"整行偏蓝"的扫描线归拢成行，返回 ``[(y1, y2, 占比), ...]``。"""
    frac = tint.mean(axis=1) if tint.size else np.zeros(0)
    ys = [i for i, f in enumerate(frac) if f >= MIN_ROW_FRAC]
    if not ys:
        return []
    out: list[tuple[int, int, float]] = []
    start = prev = ys[0]
    for y in ys[1:]:
        if y - prev > gap:
            seg = frac[start:prev + 1]
            out.append((offset_y + start, offset_y + prev, float(seg.max())))
            start = y
        prev = y
    seg = frac[start:prev + 1]
    out.append((offset_y + start, offset_y + prev, float(seg.max())))
    return [r for r in out if r[1] - r[0] + 1 >= MIN_ROW_LINES]


def enemy_rows(tint, offset_y: int, *, gap: int = 3,
               minimum: int = MIN_ENEMY_PIXELS) -> list[tuple[int, int, int]]:
    """本地名单里"红名"的行 —— 返回 ``[(y1, y2, 红像素数), ...]``。

    .. important::
       **判据和总览那边不一样，而且差别是实测撞出来的。**

       用户："是前面图标是红色的" —— 红的是**名字前面那个小图标**，
       不是字、也不是整行底纹。所以：

         总览友军 = 整行蓝色底纹   -> 用"整行占比 >= 45%"
         本地红名 = 一个红色小图标 -> 用"**这一带上红像素够多**"

       实测两组数据分得很开：

           有红名：337 个红像素集中在 y 436~447（约 12 条线、每线约 28 个）
                   —— 就是那个约 20x16 的图标
           没红名：全区只有 44 个，散在各处，单线最多 8 个

       一开始拿总览那套"整行占比"来验本地，有红名时最高一条线才 **7.0%**
       （阈值 45%），**永远认不出来**。判据搞错了，不是阈值调调就行。
    """
    counts = tint.sum(axis=1)
    ys = [i for i, c in enumerate(counts) if c > 0]
    if not ys:
        return []
    out: list[tuple[int, int, int]] = []
    start = prev = ys[0]
    for y in ys[1:]:
        if y - prev > gap:
            n = int(counts[start:prev + 1].sum())
            if n >= minimum:
                out.append((offset_y + start, offset_y + prev, n))
            start = y
        prev = y
    n = int(counts[start:prev + 1].sum())
    if n >= minimum:
        out.append((offset_y + start, offset_y + prev, n))
    return out


def _fmt(f: float) -> str:
    """两个判据返回的第三个数含义不同，格式化也要分开。

    * 友军（blue_rows）返回的是**占比** 0~1
    * 敌人（enemy_rows）返回的是**像素数** >= 20

    一开始统一按占比打印，敌人那边就打出了 `13300%` 这种鬼东西。
    """
    return f"占比 {f:.0%}" if f <= 1 else f"{f:.0f} 像素"


def has_friendly(client, region=DEFAULT_REGION):
    """抓一帧看总览里有没有**蓝色底纹的整行**。返回 ``([行...], 帧)``。"""
    img = grab_frame(client).image
    tint, (x1, y1, x2, y2) = blue_tint(img, region)
    rows = blue_rows(tint, y1, x2 - x1)
    return rows, img


def parse_region(s: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in s.replace("，", ",").split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("区域要写成 x1,y1,x2,y2 四个整数")
    return tuple(int(p) for p in parts)  # type: ignore[return-value]


def main() -> int:
    ap = argparse.ArgumentParser(description="看总览里有没有友军（按蓝色底纹认）")
    ap.add_argument("--region", type=parse_region, default=DEFAULT_REGION,
                    help=f"判定区域 x1,y1,x2,y2（默认 {DEFAULT_REGION}）")
    ap.add_argument("--enemy", action="store_true",
                    help="改查**本地名单里的敌人**（偏红底纹），区域自动换成 Local")
    ap.add_argument("--calibrate", action="store_true",
                    help="标定：把每一行的偏色占比打出来，方便看阈值合不合适")
    args = ap.parse_args()
    if args.enemy and args.region == DEFAULT_REGION:
        args.region = LOCAL_REGION          # 没显式给 --region 就按用途挑区域
    kind = "red" if args.enemy else "blue"
    what = "敌人（本地名单）" if args.enemy else "友军（总览）"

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

    tint, (x1, y1, x2, y2) = tint_of(img, args.region, kind)
    rows = enemy_rows(tint, y1) if args.enemy else blue_rows(tint, y1, x2 - x1)
    frac = tint.mean(axis=1) if tint.size else np.zeros(0)

    print(f"区域 ({x1},{y1})-({x2},{y2})  {x2 - x1}x{y2 - y1}")
    print(f"  偏色像素 {int(tint.sum())} 个（{100 * tint.mean() if tint.size else 0:.2f}%）"
          f"   整行阈值：占比 >= {MIN_ROW_FRAC:.0%} 且连续 >= {MIN_ROW_LINES} 条线")

    if args.calibrate:
        if len(frac) == 0:
            print("  ⚠️ 区域是空的 —— 框错了")
        else:
            top = sorted(range(len(frac)), key=lambda i: -frac[i])[:8]
            print("  偏色占比最高的 8 条扫描线：")
            for i in top:
                if frac[i] <= 0:
                    break
                bar = "█" * int(frac[i] * 30)
                print(f"    y {y1 + i:>4}   {frac[i]:>5.1%}  {bar}")
            print()
            print("  怎么读：")
            print("    · 如果**一整条连续的带**（>= 10 条线）占比都过半 —— 那就是友军行")
            print("    · 只有零星几条线占比高 —— 那是文字/图标边缘，不算")
            print("    · 全是 0 —— 总览上确实没有友军（或者你在站里，总览是空的）")
        print()
        if rows:
            print(f"  → 判定：有{what} ✅（{len(rows)} 条偏色底纹的行）")
            for a, b, f in rows:
                print(f"      y {a}~{b}（{b - a + 1} 条线，最宽占比 {_fmt(f)}）")
            return 0
        print(f"  → 判定：没有{what}")
        return 2

    if rows:
        print(f"  → 有{what} ✅（{len(rows)} 条偏色底纹的行）")
        for a, b, f in rows:
            print(f"      y {a}~{b}（{b - a + 1} 条线，最宽占比 {_fmt(f)}）")
        return 0
    print(f"  → 没有{what}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
