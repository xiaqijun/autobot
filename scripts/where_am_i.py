"""确认飞船现在的状态：**在不在建筑上** + **有没有残骸**。

    uv run python scripts/where_am_i.py             # 查一次
    uv run python scripts/where_am_i.py --stay 跃迁  # 查完切到指定页

用户："跃迁页确认是否在建筑、生产也确认是否有残骸" + "需要判断距离"

判据（两页各自带过滤，所以能简化到极致）
----------------------------------------
    「跃迁」页  只有航行目标（建筑/星门）
        -> **第一行是蓝的**（友军建筑＝蓝底纹，已实测）+ **距离约等于 0**
           = 我们就挂在它上面 ✓

    「生产」页  只有打捞/残骸
        -> **有内容** = 有残骸（不认字，数亮像素就够）

为什么要判距离，而不只看"第一行蓝"
----------------------------------
总览按**距离**排序，所以第一行确实是最近的 —— 但"最近的友军建筑"不一定
"就在你脚下"：你可能在刷怪点，而 5 AU 外有个友军建筑 ✗ 那也蓝 ✗ 会误判。

**不认字也能比宽度**：``0 m``（3 字符）只有 ``12.4 AU``（7 字符）的一半宽。
所以量第一行"距离"那一栏的**亮像素横向跨度**，窄的就是贴着。

局限
----
* 挂在**非友军建筑**上（白名）：第一行不蓝 -> 会判成"不在建筑上"
* ``DIST_WIDTH_ZERO`` 是按实测调的，换分辨率/字体要重新量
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

import numpy as np  # noqa: E402

import friendly_check as fc  # noqa: E402
import overview_tabs as ot  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.human import human_click, human_move_to, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

FIRST_ROW_DEPTH = 70
"""第一条数据行离区域顶不超过这么多像素（实测：区域顶 235、第一行 ≈270）。"""

DIST_X1, DIST_X2 = 38, 78
"""总览"距离"列相对区域左边的横向范围。

实测（区域左边 x=1400）：距离文字在 x 1445~1459 左右，名字列从 1477 起 ——
所以取 38~78（屏幕 x 1438~1478）刚好框住距离、不碰名字。
"""

DIST_WIDTH_ZERO = 24
"""距离文字跨度 <= 它 -> 认为贴着（0 m）。实测：``0 m`` ≈15px、``12.4 AU`` ≈35px。"""

RELIEF = 25
"""偏离本行底色多少才算"文字"（相对判据，见 :func:`first_row_distance_width`）。"""

CONTENT_FRAC = 0.5
"""这一页"有内容"的判据：亮像素占比超过它（%）。"""


def goto(client, name: str, *, rng) -> bool:
    """切到总览的某一页（用标定表 + 标题签名验证）。

    这段逻辑 `overview_tabs.py` 里写在 ``main()`` 里，没法直接调 —— 所以照它
    重写了一遍（**改那边记得看这边**）。验证用同一套掩膜判据。
    """
    import cv2

    km = JDKeyDevice()
    hit = [e for e in ot.load_index() if e.get("name") == name]
    if not hit:
        return False
    entry = hit[0]
    p = ot.TABS_DIR / entry["file"]
    want = cv2.imread(str(p)) if p.exists() else None
    cy = (ot.SY1 + ot.SY2) // 2
    for nudge in (0, -8, 8, -16, 16, -24, 24):
        with input_focus(client.hwnd):
            human_move_to(km, entry["x"] + nudge, cy, tolerance=5, rng=rng)
            human_click(km, rng=rng)
            human_pause(rng, (0.45, 0.8))
        got = ot.title_sig(grab_frame(client).image)
        if want is None or ot.sig_diff(got, want) <= ot.MATCH_TOL:
            return True
    return False


def content_frac(img, region) -> float:
    """这一页有多少百分比的像素是"文字"（比背景亮得多）。"""
    x1, y1, x2, y2 = region
    roi = img[y1:y2, x1:x2]
    if roi.size == 0:
        return 0.0
    return 100.0 * float((roi.max(axis=2) > 70).mean())


def first_row_distance_width(img, region) -> tuple[int, int]:
    """第一行"距离"文字的**横向跨度**（像素）+ 本行底色亮度。用来判它是不是贴着。

    .. important::
       **判据必须相对本行底色，不能绝对。**

       踩过的坑：第一行往往正是那条**蓝色底纹**的友军建筑行 ✗ ——
       用"亮度 > 70"当文字判据时，**整行底色都超过阈值**，量出来 472px
       （= 整个总览宽），完全没法用。

       所以：拿本行的**中位亮度当底色**，找"偏离底色超过 :data:`RELIEF`
       的像素" —— 蓝底纹会被当成底色，而文字（比蓝底亮）会突出来 ✓
    """
    x1, y1, _, _ = region
    band = img[y1 + 30: y1 + 52, x1 + DIST_X1: x1 + DIST_X2]
    if band.size == 0:
        return 0, 0
    v = band.max(axis=2).astype(int)
    bg = int(np.median(v))
    mask = np.abs(v - bg) > RELIEF
    cols = mask.sum(axis=0) > 0
    idx = [i for i, ok in enumerate(cols) if ok]
    return ((idx[-1] - idx[0] + 1) if idx else 0), bg


def check(client, *, region=fc.DEFAULT_REGION, rng=None) -> dict:
    """切到跃迁页查建筑、切到生产页查残骸。

    返回 ``{"at_structure": bool|None, "wrecks": bool|None, "log": [...]}``
    （``None`` = 那一页切不过去，**不下结论**）
    """
    rng = rng or random.Random()
    out: dict = {"at_structure": None, "wrecks": None, "log": []}

    def page(name: str) -> bool:
        if not goto(client, name, rng=rng):
            out["log"].append(f"  ⚠️ 切不到「{name}」页 —— 不判这一项")
            return False
        out["log"].append(f"  ✅ 已切到「{name}」页")
        return True

    # ---- 跃迁页：第一行蓝 + 贴着 = 挂在友军建筑上 ----
    if page("跃迁"):
        img = grab_frame(client).image
        tint, (x1, y1, x2, y2) = fc.tint_of(img, region, "blue")
        bands = fc.blue_rows(tint, y1, x2 - x1)
        top = [b for b in bands if b[0] <= y1 + FIRST_ROW_DEPTH]
        w, bg = first_row_distance_width(img, region)
        near = bool(w) and w <= DIST_WIDTH_ZERO
        out["at_structure"] = bool(top) and near
        out["log"].append(f"     第一行{'是' if top else '不是'}蓝的；"
                          f"距离列跨度 {w}px(底色 {bg}) -> {'0m/极近' if near else '还有距离'}")
        if top and not near:
            out["log"].append("     （最近的是友军建筑，但不在它上面 —— 不算挂着）")

    # ---- 生产页：有内容 = 有残骸 ----
    if page("生产"):
        f = content_frac(grab_frame(client).image, region)
        out["wrecks"] = f >= CONTENT_FRAC
        out["log"].append(f"     亮像素占比 {f:.2f}% -> "
                          f"{'有残骸' if out['wrecks'] else '没有残骸'}")

    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="确认在不在建筑上 / 有没有残骸")
    ap.add_argument("--region", type=fc.parse_region, default=fc.DEFAULT_REGION,
                    help=f"总览区域（默认 {fc.DEFAULT_REGION}）")
    ap.add_argument("--stay", default="", help="查完切到哪一页（默认停在生产页）")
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
        time.sleep(0.4)
        res = check(client, region=args.region, rng=rng)
        if args.stay:
            goto(client, args.stay, rng=rng)

    for line in res["log"]:
        print(line)
    print()
    if res["at_structure"] is not None:
        print(f"  在建筑上：{'是' if res['at_structure'] else '否'}")
    if res["wrecks"] is not None:
        print(f"  有残骸：  {'是' if res['wrecks'] else '否'}")
    if res["at_structure"] is None and res["wrecks"] is None:
        print("  ❌ 两页都切不到 —— 先跑 overview_tabs.py --calibrate")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
