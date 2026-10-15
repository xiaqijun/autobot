"""总览页：**标定** + **切换**。

    uv run python scripts/overview_tabs.py --calibrate     # 一次性标定
    uv run python scripts/overview_tabs.py --list          # 看标定到了什么
    uv run python scripts/overview_tabs.py --go 友军        # 切到「友军」页

为什么能切
----------
用户备注：标签是**彩色**的，而且**顺序固定**（跃迁 / 作战 / 目标 / 生产 /
友军 / 跑蛋 / 特殊）。所以不用认字 —— 在标签栏里找出**一段段文字**，
从左到右数第几个就行 ✓（加页删页会让后面的号变，所以要重新标定一遍）。

怎么验"切成功了"
----------------
实测：**总览标题栏会显示当前页名** —— 切到友军页时标题是
``总览 (✦--- 友军: 所有)``。所以标定时把标题栏那一小块截图存下来，
切换时跟签名做像素比对就行 —— **不需要 OCR**，跟右键菜单用同一套模板匹配。

标定产出
--------
    ui_profiles/tabs/index.json     [{i, x, name, file}, ...]
    ui_profiles/tabs/NN.png         每页的标题栏签名

``name`` 一开始是空的（脚本不认字）—— 打开 ui_profiles/tabs/*.png 看一眼
标题上写的是什么，填进 index.json 就行（一次性的活）。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import numpy as np  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.human import human_click, human_move_to, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

TABS_DIR = Path("ui_profiles/tabs")

SX1, SX2, SY1, SY2 = 1440, 1915, 198, 228
"""**标签栏**区域（找文字段用）。"""

TX1, TY1, TX2, TY2 = 1440, 163, 1640, 184
"""**总览标题栏**区域（存签名、验结果用）。

实测：切到友军页时这里是 ``总览 (✦--- 友军: 所有)``。
"""

MIN_SEG_W = 20
"""一段文字至少这么宽才算一个标签。

实测：7 个标签的宽度是 41~57px，而标签栏末尾那个「+ 加号按钮」只有 12px ——
20 这个值把按钮滤掉、把标签全留下。
"""

GAP = 10
"""两段之间隔这么多像素才算**两个**标签。

实测的列空隙分布是**完美双峰**的::

    标签内部（图标 <-> 文字）   1, 2, 4, 5, 5, 5, 5, 6 px
    标签之间                    15, 15, 15, 15, 15, 16, 17, 22 px

中间空着 6~15 一整段，所以分界值取 10 怎么都不会错。
（一开始拍脑袋取 16，结果把相邻标签并成了组，7 个标签只切出 3 段。）
"""

MATCH_TOL = 12.0
"""标题签名比对：明显不同的像素占比小于它(%)就认为"是这一页"。"""


def grab(client):
    with input_focus(client.hwnd):
        time.sleep(0.35)
        return grab_frame(client).image


def tab_segments(img):
    """在标签栏里找出"一段段文字"，从左到右返回 ``[(x1, x2), ...]``。"""
    strip = img[SY1:SY2, SX1:SX2].astype(int)
    v = strip.max(axis=2)
    hot = (v > 60).sum(axis=0)
    cols = np.where(hot >= 2)[0]
    if len(cols) == 0:
        return []
    segs: list[tuple[int, int]] = []
    start = prev = int(cols[0])
    for x in cols[1:]:
        x = int(x)
        if x - prev > GAP:
            segs.append((start, prev))
            start = x
        prev = x
    segs.append((start, prev))
    return [(a, b) for a, b in segs if b - a + 1 >= MIN_SEG_W]


def title_sig(img):
    """标题栏那一小块（用于比对）。"""
    return img[TY1:TY2, TX1:TX2]


def text_mask(img):
    """标题那一小块 -> **文字掩膜**（亮的是字，暗的是底）。"""
    return img.max(axis=2) > 70


def sig_diff(a, b) -> float:
    """两张标题的**文字掩膜**差多少（%，0 = 一模一样）。

    .. important::
       前两版判据都不够用，原因是同一个：**标题是深底 + 细字**。

         * "灰度平均差"：不同标题平均下来也只差几个单位，跟同一页分不开
         * "明显不同的像素占比"（灰度阈值 60）：跃迁和目标都以 ``总览 (✦ ``
           开头，前十来个字一样，占比不到 1% —— 还是分不开

       **症结是拿"亮度"在比。** 文字真正携带信息的是**形状（哪些像素是字）**，
       不是它的灰度值。所以先二值化成掩膜，再比两副掩膜的差异：

         * 同一页：掩膜几乎重合 -> 接近 0%
         * 换了一页：标题的字不一样 -> 差掉一大截（实测几十个百分点）
    """
    ma, mb = text_mask(a), text_mask(b)
    union = int((ma | mb).sum())
    if union == 0:
        return 0.0
    return 100.0 * float((ma ^ mb).sum()) / float(union)


def load_index() -> list[dict]:
    p = TABS_DIR / "index.json"
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser(description="总览页标定 / 切换")
    ap.add_argument("--calibrate", action="store_true", help="逐个点一遍标签，存标题签名")
    ap.add_argument("--list", action="store_true", help="列出标定结果")
    ap.add_argument("--go", default="", help="切到哪一页（用标定表里的名字）")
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

    km = JDKeyDevice()
    rng = random.Random()

    # ---- 列表 ----
    if args.list:
        idx = load_index()
        if not idx:
            print("还没标定过 —— 先跑 --calibrate")
            return 1
        print(f"标定表里有 {len(idx)} 个标签：")
        for e in idx:
            print(f"  [{e['i']}] x={e['x']:<5} name={e.get('name') or '(未命名)'}"
                  f"   {e['file']}")
        print()
        print("名字是空的就把 ui_profiles/tabs/NN.png 打开看一眼标题写的是什么，"
              "填进 index.json")
        return 0

    # ---- 标定 ----
    if args.calibrate:
        TABS_DIR.mkdir(parents=True, exist_ok=True)
        img = grab(client)
        segs = tab_segments(img)
        if not segs:
            print("❌ 标签栏里一段文字都没找到 —— 区域标错了？")
            return 1
        print(f"找到 {len(segs)} 个标签：")
        for i, (a, b) in enumerate(segs):
            print(f"  [{i}] x {SX1 + a}~{SX1 + b}  宽 {b - a + 1}")
        print()
        index = []
        sigs: list = []
        for i, (a, b) in enumerate(segs):
            cx = SX1 + (a + b) // 2
            cy = (SY1 + SY2) // 2
            # **点一次，跟已经存下的签名比一比** —— 撞了就是没切成功，重试。
            # （实测有 1/7 的概率某一次点击不生效：存下来的标题跟上一页一样。
            #   自检能抓到，但那时候已经晚了 —— 不如当场重试。）
            sig = None
            # **扫描，不要算中心。** 实测：标签的**可点区域跟文字范围不是一回事** ——
            # 同一段文字 (1504~1548) 上，x=1510 点得动、1520~1548 全都点不动。
            # 所以"算出段中心再点"这条思路本身就不成立，得**扫过去**，
            # 哪个位置真的切了页就用哪个（判据是标题掩膜变了）。
            nudges = (0, -8, 8, -16, 16, -24, 24, -32, 32, -40, 40)
            for attempt, nudge in enumerate(nudges, 1):
                tx = cx + nudge
                print(f"  [{i}] 试 ({tx},{cy})" + (f" 挪{nudge:+d}" if nudge else "") + " …")
                with input_focus(client.hwnd):
                    human_move_to(km, tx, cy, tolerance=5, rng=rng)
                    human_click(km, rng=rng)
                    human_pause(rng, (0.45, 0.8))
                got = title_sig(grab(client))
                clash = [(j, sig_diff(got, e_sig))
                         for j, e_sig in enumerate(sigs) if e_sig is not None]
                bad = [c for c in clash if c[1] < 12.0]
                if bad:
                    print(f"        ⚠️ 跟 [{bad[0][0]}] 的签名一样（差 {bad[0][1]:.1f}%）"
                          f"—— 这一下没切成功，再点一次")
                    continue
                sig = got
                break
            if sig is None:
                print(f"        ❌ 点了 3 次都跟别的页撞签名 —— 这个跳过，"
                      f"name 留空别用")
                sig = got
            import cv2
            fname = f"{i:02d}.png"
            cv2.imwrite(str(TABS_DIR / fname), sig)
            sigs.append(sig)
            index.append({"i": i, "x": tx, "name": "", "file": fname})
            print(f"       标题签名已存 {fname}")

        (TABS_DIR / "index.json").write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

        # ---- 自检：两次点击拿到**同一个标题签名** == 有一次没切成功 ----
        #
        # 这就是上一轮"标签 6 的签名读出来是「目标」"的来源 —— 那一次点击
        # 没切过去，存下了上一页的签名。自动查一遍比事后肉眼看可靠。
        import cv2
        dup = []
        for a in range(len(sigs)):
            for b in range(a + 1, len(sigs)):
                if sig_diff(sigs[a], sigs[b]) < 12.0:
                    dup.append((a, b))
        print()
        if dup:
            print("⚠️ 有标签的标题签名**重复**（那一次点击多半没切成功）：")
            for a, b in dup:
                print(f"    [{a}] 和 [{b}] 的签名几乎一样（差 {sig_diff(sigs[a], sigs[b]):.1f}%）")
            print("    -> 重跑一次 --calibrate；还是重复就手动点一下那个标签再看看")
        else:
            print("✅ 自检通过：7 个标签的标题签名**两两都不同**"
                  "（说明每次点击都真的切过去了）")

        print()
        print(f"✅ 标定完成，{len(index)} 个标签 -> {TABS_DIR/'index.json'}")
        print()
        print("**下一步**：把 ui_profiles/tabs/NN.png 逐个打开看一眼，"
              "标题上写的就是页名（比如「友军」），填进 index.json 的 name 字段。")
        return 0

    # ---- 切换 ----
    if args.go:
        index = load_index()
        if not index:
            print("还没标定过 —— 先跑 --calibrate")
            return 1
        hit = [e for e in index if e.get("name") == args.go]
        if not hit:
            names = [e.get("name") for e in index if e.get("name")]
            print(f"标定表里没有「{args.go}」" + (f"（有的是：{'、'.join(names)}）"
                                              if names else "（一个都没命名呢）"))
            return 1
        entry = hit[0]
        want = None
        import cv2
        p = TABS_DIR / entry["file"]
        if p.exists():
            want = cv2.imread(str(p))
        for attempt in range(1, 4):
            print(f"  第 {attempt} 次：点 ({entry['x']}, {(SY1 + SY2) // 2})")
            with input_focus(client.hwnd):
                human_move_to(km, entry["x"], (SY1 + SY2) // 2, tolerance=5, rng=rng)
                human_click(km, rng=rng)
                human_pause(rng, (0.45, 0.8))
            got = title_sig(grab(client))
            if want is None:
                print("  （没有签名可比，点了就算）")
                return 0
            d = sig_diff(got, want)
            print(f"       标题签名差异 {d:.1f}%（容差 {MATCH_TOL}%）")
            if d <= MATCH_TOL:
                print(f"  ✅ 已切到「{args.go}」")
                return 0
        print(f"  ❌ 点了 3 次都没切到「{args.go}」—— 手动切吧")
        return 1

    print("要干什么？--calibrate 标定 / --list 看结果 / --go 页名 切换")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
