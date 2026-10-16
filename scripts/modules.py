"""开装备（CLI）—— 逻辑在 :mod:`autobot.hotkey` / :mod:`autobot.hud` ✓

    uv run python scripts/modules.py                 # 开防御装备（**先看状态** ✓ 已开的不按 ✓）
    uv run python scripts/modules.py --dry-run       # 只念键位，不真按
    uv run python scripts/modules.py --status        # 只看不动：峰值绿 + 开关状态 ✓
    uv run python scripts/modules.py --no-check      # 不看状态直接按 ✗（老行为）
    uv run python scripts/modules.py --keys "alt+f1,alt+f2"
    uv run python scripts/modules.py --wait-ok       # 按之前先等你回车（对表用）

别的代码怎么用 ✓：

    from autobot.client import BotClient
    bot.ensure_modules(settings.防御装备, what="防御装备")   # 先看状态再按 ✓（推荐 ✓）

    from modules import open_defense          # 老接口还在（不带状态检查 ✗）
    from modules import open_defense_checked  # 带状态检查 ✓

"先看状态"为什么必须（实测 ✓）
-----------------------------
    关着    峰值绿 7 ~ 26 像素       （只有顶上静态弧 ✓）
    开着    4 ~ 173 像素之间**脉动**   （约 2 秒一个来回 ✓）
    -> 采 2 秒取峰值 > 60 判"开着" ✓；已经开着的不按 ✗（防 toggle 误关 ✓）
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))
sys.path.insert(0, str(_HERE))

import settings  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.hotkey import MOD_MAP, parse_hotkey, press_keys  # noqa: E402,F401
from autobot.hud import (  # noqa: E402,F401
    HUD_REGION,
    green_mask,
    sample_status as _sample_status,
)
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

try:
    DEFENSE = tuple(settings.防御装备)
except AttributeError:                              # 配置被删了也不至于崩 ✓
    DEFENSE = ("alt+f1", "alt+f2")
"""**防御装备**的键位（用户给的 ✓）。"""


def sample_status(client, *, seconds=None) -> list:
    """（老接口 ✓）采一会儿看装备状态 —— 新代码用 ``BotClient.module_status`` ✓"""
    return _sample_status(
        lambda: grab_frame(client).image,
        boxes=list(settings.装备图标位置),
        seconds=settings.装备脉动秒数 if seconds is None else seconds,
        peak_threshold=settings.绿光晕峰值阈值,
        spread_threshold=settings.绿光晕波动阈值,
        keys=list(settings.装备键位顺序),
    )


def open_defense(km: JDKeyDevice, *, rng: random.Random | None = None,
                 keys=DEFENSE, dry: bool = False) -> None:
    """**开防御装备** —— 给别的流程调用（跃迁途中调用 ✓）

    .. note::
       **不带状态检查** ✗ —— 新流程请用 :func:`open_defense_checked` ✓
       （或者走客户端 ``bot.ensure_modules(...)`` ✓）
    """
    press_keys(km, keys, rng=rng, dry=dry)


def ensure_checked(client, km: JDKeyDevice, keys, *, rng: random.Random | None = None,
                   dry: bool = False) -> list:
    """**先看状态再按** ✓ —— 已经开着的**跳过** ✗（不然 toggle 反而把它关掉 ✓）

    返回真正（会）按下去的键 ✓
    """
    keys = [k.strip() for k in keys if k.strip()]
    try:
        st = sample_status(client)
        on = {d["key"] for d in st if d["on"]}
    except Exception as exc:                        # 读状态失败 -> 宁可不动 ✗
        print(f"  ⚠️ 读装备状态失败（{exc}）—— 一个都不按 ✗")
        return []
    for k in keys:
        if k in on:
            print(f"  ⏭️  {k} 已经开着 —— 跳过（防 toggle 误关 ✓）")
    todo = [k for k in keys if k not in on]
    if not todo:
        print("  （要开的都开着呢 ✓）")
    press_keys(km, todo, rng=rng, dry=dry)
    return todo


def open_defense_checked(client, km: JDKeyDevice, *, rng: random.Random | None = None,
                         keys=DEFENSE, dry: bool = False) -> list:
    """**防御装备提前开**（带状态保护 ✓）"""
    return ensure_checked(client, km, keys, rng=rng, dry=dry)


def find_modules(img, *, region=HUD_REGION) -> list:
    """找 HUD 上的装备图标 -> ``[{"box","cx","cy","ratio","on"}, ...]``（旧判据 ✗ 弃用 ✓）

    .. note::
       按"框内占比"判的**旧判据** —— 关着时顶上那条静态绿弧就占 3.8% ✗ 必误判 ✓。
       现在用 :func:`sample_status`（峰值判据 ✓）。这个函数留着给早期脚本用 ✓
    """
    import cv2
    import numpy as np

    x0, y0, x1, y1 = region
    sub = img[y0:y1, x0:x1]
    m = green_mask(sub)
    big = cv2.dilate(m * 255, np.ones((9, 9), np.uint8), iterations=1)
    n, _lab, st, _ce = cv2.connectedComponentsWithStats(big, 8)

    boxes = [(st[i][0] - 6, st[i][1] - 6, st[i][0] + st[i][2] + 6, st[i][1] + st[i][3] + 6)
             for i in range(1, n) if st[i][4] >= 120]

    merged: list = []
    for b in sorted(boxes, key=lambda t: (t[1], t[0])):
        for k, mb in enumerate(merged):
            if not (b[2] < mb[0] - 12 or b[0] > mb[2] + 12
                    or b[3] < mb[1] - 12 or b[1] > mb[3] + 12):
                merged[k] = (min(b[0], mb[0]), min(b[1], mb[1]),
                             max(b[2], mb[2]), max(b[3], mb[3]))
                break
        else:
            merged.append(b)

    out = []
    for bx1, by1, bx2, by2 in merged:
        seg = m[max(0, by1):by2, max(0, bx1):bx2]
        ratio = 100.0 * float(seg.mean()) if seg.size else 0.0
        out.append({"box": (bx1 + x0, by1 + y0, bx2 + x0, by2 + y0),
                    "cx": (bx1 + bx2) // 2 + x0, "cy": (by1 + by2) // 2 + y0,
                    "ratio": ratio, "on": ratio > settings.绿光晕阈值})
    out.sort(key=lambda d: (round(d["cy"] / 40.0), d["cx"]))     # 上->下，行内左->右 ✓
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="开装备（默认：防御装备 ALT+F1 / ALT+F2）")
    ap.add_argument("--keys", default=",".join(DEFENSE),
                    help="逗号分隔，如 alt+f1,alt+f2（默认就是防御装备 ✓）")
    ap.add_argument("--dry-run", action="store_true", help="只念，不真按")
    ap.add_argument("--status", action="store_true",
                    help="**只看不动** —— 读出每个装备图标的位置和开关状态 ✓")
    ap.add_argument("--no-check", action="store_true",
                    help="不看状态直接按 ✗（默认是**先看状态**，已经开着的不按 ✓）")
    ap.add_argument("--wait-ok", action="store_true", help="按之前先等你回车")
    args = ap.parse_args()

    if args.status:
        clients = find_eve_clients()
        if not clients:
            print("没找到 EVE 客户端")
            return 1
        client = clients[0]
        if not client.capturable:
            restore_window(client.hwnd, activate=True)
            time.sleep(1.2)
            client = find_eve_clients()[0]
        mods = sample_status(client)
        for i, d in enumerate(mods):
            print(f"  #{i + 1}  ({d['box'][0]},{d['box'][1]})  峰值 {d['peak']:>4d}px / "
                  f"波动 {d['spread']:>3d}px  "
                  f"{'开着 ✓' if d['on'] else '关着'}   对应键 {d['key']}")
        print(f"  （采了约 {settings.装备脉动秒数} 秒 ✓ "
              f"波动 {settings.绿光晕波动阈值}+ 或 峰值 {settings.绿光晕峰值阈值}+ = 开着 ✓）")
        return 0

    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    print("要按的键：", "、".join(keys))
    for spec in keys:
        mods, key = parse_hotkey(spec)
        if mods == 0:
            print(f"  ⚠️ {spec} 没有修饰键 —— 确认一下是不是漏了 Alt/Ctrl ✓")
    if args.dry_run:
        press_keys(JDKeyDevice(), keys, dry=True)
        return 0

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        client = find_eve_clients()[0]

    if args.wait_ok:
        input("  摆好之后按回车开装备… ")
    rng = random.Random()
    km = JDKeyDevice()
    with input_focus(client.hwnd, activate=True):    # 按键要送到游戏窗口 ✓
        time.sleep(0.35)
        if args.no_check:
            press_keys(km, keys, rng=rng)
        else:
            # **先看状态**：已经开着的跳过 ✓（不然 toggle 把它关掉 ✓）
            ensure_checked(client, km, keys, rng=rng)
    print("装备开好了 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
