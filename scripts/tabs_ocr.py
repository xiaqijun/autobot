"""用 OCR 找总览的页标签并切页 —— **不再手工标定**（标定会过期）。

    uv run python scripts/tabs_ocr.py --list          # 有哪些标签、在哪、哪个是活动的
    uv run python scripts/tabs_ocr.py --go 生产        # 切到「生产」页

用户："还是要用图像识别，使用 RapidOCR 和 yolo"

为什么换掉 overview_tabs.py
---------------------------
那套是**手工标定**：量出每个标签的 x 存进 ``ui_profiles/tabs/index.json``。
实测**会过期** ✗ —— 而且过期时的表现是**假通过**：

    用户的总览标签栏现在是
        ★作战(红星) ✦目标(黄) 生产(青) 友军(蓝) 跑蛋(绿) 特殊(红)
    —— **根本没有「跃迁」标签** ✗，而旧表里还写着 跃迁@1461。
    点 x=1461 会落在窗口外面（点空），但当时的"签名校验"却通过了 ——
    因为**界面上本来就显示着那一页** ✗✗

RapidOCR 把标签**文字 + 位置**一起读出来 ✓ —— 现场找、现场点，
不存在"过期"这回事 ✓。

怎么知道切过去了
----------------
**下划线**：活动标签底下有一条亮线（实测在文字下方 y≈168~178）。
每个标签前面的彩色图标（★✦●）只是图标 ✗，不是选中标记 —— 别拿它当判据。
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import rapid_read as rr  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.human import human_click, human_move_to, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

TABS_REGION = (1400, 135, 1910, 175)
"""总览标签栏所在的横条。"""

TAB_NAMES = ("跃迁", "作战", "目标", "生产", "友军", "跑蛋", "特殊")
"""认得的标签名（当前只有 6 个，先留着"跃迁"以备它回来）。"""

UNDERLINE_Y = (166, 180)
"""活动标签的**下划线**在这个 y 范围（文字在 y≈145~165，下划线实测在 y=171 ✓）。"""

UNDERLINE_V = 70
"""下划线的亮度阈值（比背景亮得多：实测线 176 / 背景 34）。"""

UNDERLINE_MIN_W = 25
"""下划线至少这么宽才算（滤掉零散亮点）。实测「作战」下面是 44px ✓。"""

UNDERLINE_ROWS = 1
"""每列至少要有几个亮像素。

.. important::
   **必须是 1，不能是 2** ✗ —— 实测下划线只有 **1 个像素高**（y=171，
   上下一行都是背景亮度 34）。当初按"至少 2 行"写，结果一条线都认不出来，
   切页验证全变"?"。
"""


def active_tab(img, *, region=TABS_REGION) -> tuple[int, int] | None:
    """找**活动标签的下划线**，返回 ``(x1, x2)``（屏幕坐标）。找不到返回 ``None``。

    这是唯一能可靠判断"现在在哪一页"的东西 ✓
    """
    x0 = region[0]
    band = img[UNDERLINE_Y[0]:UNDERLINE_Y[1], x0:region[2]]
    if band.size == 0:
        return None
    hot = (band.max(axis=2) > UNDERLINE_V).sum(axis=0) >= UNDERLINE_ROWS
    idx = [i for i, v in enumerate(hot) if v]
    if not idx:
        return None
    runs, start = [], idx[0]
    for a, b in zip(idx, idx[1:]):
        if b - a > 3:
            runs.append((start, a))
            start = b
    runs.append((start, idx[-1]))
    a, b = max(runs, key=lambda r: r[1] - r[0])
    if b - a + 1 < UNDERLINE_MIN_W:
        return None
    return x0 + a, x0 + b


_CLIENT = None


def _ocr(img, *, region=None):
    """走**独立进程** OCR。

    .. important::
       不能在本进程直接调 ``rr.ocr`` ✗ —— 同进程里 onnxruntime 跑过一次之后，
       抓帧必崩（访问违例）。原因和实测记录见 ``ocr_worker.py``。
    """
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = rr.OcrClient()
    return _CLIENT.read(img, region=region)


def find_tabs(img, *, region=TABS_REGION) -> dict:
    """OCR 标签栏 -> ``{名字: (x1, y1, x2, y2)}``（屏幕坐标）。

    OCR 会把图标一起读进来（例如 ``★作战``）—— 所以按**子串**认，不做全等 ✓。
    """
    x0, y0 = region[0], region[1]
    out: dict = {}
    for text, _score, box in _ocr(img, region=region):
        t = text.replace(" ", "").strip()
        for name in TAB_NAMES:
            if name in t:
                out.setdefault(name, (box[0] + x0, box[1] + y0,
                                      box[2] + x0, box[3] + y0))
                break
    return out


def which(img, tabs: dict | None = None, *, region=TABS_REGION) -> str:
    """现在在哪一页（按活动标签的下划线认）。"""
    a = active_tab(img, region=region)
    if not a:
        return "?"
    tabs = tabs if tabs is not None else find_tabs(img, region=region)
    best, best_d = "?", None
    for name, (x1, _y1, x2, _y2) in tabs.items():
        d = max(x1 - a[1], a[0] - x2, 0)          # 重叠时不罚分
        if best_d is None or d < best_d:
            best, best_d = name, d
    return best if (best_d or 0) <= 25 else "?"


def goto(client, name: str, *, rng=None, km=None, tries: int = 2) -> bool:
    """切到某一页：**OCR 找标签 -> 点它 -> 看下划线有没有挪过去** ✓。

    .. important::
       **调用者必须自己拿着焦点**（``with input_focus(client.hwnd):``）——
       这里**不能**再套一层 ✗。实测：嵌套 ``input_focus`` 之后再
       ``grab_frame`` 会**访问违例**（``exit=-1073741819``），
       因为内层退出时会把外层还需要的"总在最前"提前撤掉 ✗✗

    点哪儿有讲究：**标签的可点区域 ≠ 文字范围** ✗ —— 实测同一段文字上
    ``x=1510`` 点得动、``1520~1548`` 点不动。所以从文字左边缘往右扫几个点。
    """
    rng = rng or random.Random()
    km = km or JDKeyDevice()
    for _ in range(tries):
        img = grab_frame(client).image
        tabs = find_tabs(img)
        hit = tabs.get(name)
        if not hit:
            print(f"  ✗ 标签栏里没找到「{name}」"
                  f"（现在有：{' '.join(tabs) or '一个都没认出来'}）")
            return False
        x1, y1, x2, y2 = hit
        cy = (y1 + y2) // 2
        for dx in (4, 8, 14, 22, 0):
            print(f"    试 x={x1 + dx} y={cy} …", flush=True)
            human_move_to(km, x1 + dx, cy, tolerance=3, rng=rng)
            human_click(km, rng=rng)
            human_pause(rng, (0.5, 0.9))
            img2 = grab_frame(client).image
            now = which(img2)
            print(f"      -> 现在 {now}", flush=True)
            if now == name:
                return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="OCR 找总览标签 / 切页")
    ap.add_argument("--list", action="store_true", help="列出标签和当前位置")
    ap.add_argument("--go", metavar="名字", default="", help="切到某一页")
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

    rng = random.Random()
    with input_focus(client.hwnd):
        time.sleep(0.3)
        img = grab_frame(client).image
        tabs = find_tabs(img)
        a = active_tab(img)
        print(f"标签（{len(tabs)} 个）：")
        for name, (x1, y1, x2, y2) in sorted(tabs.items(), key=lambda kv: kv[1][0]):
            mark = " ← **当前**" if a and not (x2 < a[0] - 25 or x1 > a[1] + 25) else ""
            print(f"    {name:<4} x {x1:>4d}~{x2:<4d}  y {y1:>3d}~{y2:<3d}{mark}")
        print(f"  下划线 x {a[0]}~{a[1]}" if a else "  ⚠️ 没找到下划线（切页就没法验证了）")
        print(f"  当前位置：{which(img, tabs)}")

        if args.go:
            print(f"\n切到「{args.go}」…", flush=True)
            try:
                ok = goto(client, args.go, rng=rng)
                img2 = grab_frame(client).image
                print(f"  {'OK 切过去了' if ok else 'X 没切过去'}"
                      f"（现在：{which(img2)}）", flush=True)
            except BaseException:
                import traceback
                traceback.print_exc()
                raise
            return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
