"""开装备 —— 键位是自定义的：**ALT+F1 / ALT+F2 是防御装备** ✓。

    uv run python scripts/modules.py                  # 开防御装备（ALT+F1、ALT+F2）
    uv run python scripts/modules.py --dry-run         # 只念键位，不真按
    uv run python scripts/modules.py --keys "alt+f1,alt+f2,alt+f3"
    uv run python scripts/modules.py --wait-ok         # 按之前先等你回车（对表用）

用户："装备开启还没弄" / 键位："ALT+F1和ALT+F2" / 时机："**防御装备提前开**"

为什么单独一个脚本 + 为什么要留"提前开"的钩子
----------------------------------------------
"提前开"是刷怪的老习惯 ✓：**跃迁途中就把抗性开上** ✓ ——
落地被反跳、被网住的时候才来得及反应 ✓。

所以别的流程可以直接调它（起跳后、落地前 ✓）：

    from modules import open_defense
    open_defense(km, rng=rng)          # 跳到一半时调用 ✓

拟人化
------
按 :func:`autobot.human.human_key` ✓ —— 修饰键**包住**主键
（Alt 先按下 -> F1 按下 -> F1 弹起 -> Alt 稍晚松开 ✓），
两个键之间还有人的间隔 ✓ 不是"啪啪"两下 ✗。
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import settings  # noqa: E402

from autobot.human import human_key, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

try:
    DEFENSE = tuple(settings.防御装备)          # 从 scripts/settings.py 读 ✓
except AttributeError:                          # 配置被删了也不至于崩 ✓
    DEFENSE = ("alt+f1", "alt+f2")
"""**防御装备**的键位（用户给的 ✓）。"""

_MODS = {
    "alt": Modifier.LALT, "lalt": Modifier.LALT, "ralt": Modifier.RALT,
    "ctrl": Modifier.LCTRL, "lctrl": Modifier.LCTRL, "rctrl": Modifier.RCTRL,
    "shift": Modifier.LSHIFT, "lshift": Modifier.LSHIFT, "rshift": Modifier.RSHIFT,
    "win": Modifier.LGUI, "gui": Modifier.LGUI,
}


def parse_hotkey(spec: str) -> tuple[int, str]:
    """``"alt+f1"`` -> ``(Modifier.LALT, "f1")``"""
    mods = 0
    key = ""
    for part in spec.lower().replace(" ", "").split("+"):
        if not part:
            continue
        if part in _MODS:
            mods |= int(_MODS[part])
        else:
            key = part
    if not key:
        raise ValueError(f"键位里没认到主键：{spec!r}")
    return mods, key


def press_keys(km: JDKeyDevice, keys, *, rng: random.Random | None = None,
               dry: bool = False) -> None:
    """按一串组合键（拟人 ✓）"""
    rng = rng or random.Random()
    for spec in keys:
        mods, key = parse_hotkey(spec)
        names = "+".join(m.name for m in Modifier if int(m) & mods) or "（无）"
        if dry:
            print(f"  （演练）{spec:<10} -> 修饰 {names} + 主键 {key}")
            continue
        human_key(km, key, mods, rng=rng)          # 修饰键包住主键 ✓
        print(f"  ✓ {spec}")
        human_pause(rng, (0.35, 0.85))             # 两个装备之间也有人味 ✓


def open_defense(km: JDKeyDevice, *, rng: random.Random | None = None,
                 keys=DEFENSE, dry: bool = False) -> None:
    """**开防御装备** —— 给别的流程调用（跃迁途中调用 ✓）

    .. note::
       **不带状态检查** ✗ —— 新流程请用 :func:`open_defense_checked` ✓
    """
    press_keys(km, keys, rng=rng, dry=dry)


def ensure_checked(client, km: JDKeyDevice, keys, *, rng: random.Random | None = None,
                   dry: bool = False) -> list:
    """**先看状态再按** ✓ —— 已经开着的**跳过** ✗（不然 toggle 反而把它关掉 ✓）

    这是刷怪主循环里唯一安全的开装备方式 ✓：

        开着  ->  跳过（不按 ✓）
        关着  ->  按 ✓
        （位置表里没有的键 -> 认不出状态 -> 照按 ✓）

    返回真正（会）按下去的键 ✓
    """
    keys = [k.strip() for k in keys if k.strip()]
    try:
        st = sample_status(client)
        on = {d["key"] for d in st if d["on"]}
    except Exception as exc:                    # 读状态失败 -> 宁可不动 ✗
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
    """**防御装备提前开**（带状态保护 ✓）—— 跃迁途中调用这个 ✓"""
    return ensure_checked(client, km, keys, rng=rng, dry=dry)


HUD_REGION = (900, 850, 1420, 1032)
"""HUD 底部中间一带（电容环 + 装备托盘 ✓）—— 只在这儿找绿光晕，免得扫到满屏 ✓"""


def _green_mask(img):
    """亮绿色（绿明显压过红蓝 ✓）—— 装备"在转"的光晕就是这个色 ✓"""
    import numpy as np
    b = img[:, :, 0].astype(int)
    g = img[:, :, 1].astype(int)
    r = img[:, :, 2].astype(int)
    return ((g - np.maximum(r, b) > 25) & (g > 70)).astype("uint8")


def find_modules(img, *, region=HUD_REGION) -> list:
    """找 HUD 上的装备图标 -> ``[{"box","cx","cy","ratio","on"}, ...]``

    **从上到下、行内从左到右** 排 ✓（和托盘的槽位顺序一致 ✓）

    判据（实测 ✓）：开着 = 整圈亮绿光晕（绿占比 6.38% ✓）；
                   关着 = 只剩顶上一小段静态绿弧（1.23% ✓）-> 阈值 3.5% ✓
    """
    import cv2
    import numpy as np

    x0, y0, x1, y1 = region
    sub = img[y0:y1, x0:x1]
    m = _green_mask(sub)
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
    out.sort(key=lambda d: (round(d["cy"] / 40.0), d["cx"]))      # 上->下，行内左->右 ✓
    return out


def sample_status(client, *, seconds=None) -> list:
    """采一会儿 -> 每个装备的**峰值绿像素数** + 开关状态 ✓

    .. important::
       为什么不能只采一帧 ✗：开着时绿光晕在**脉动**（实测 4 ~ 173，约 2 秒
       一个来回 ✓）—— 撞上谷底就会误判成"关着" ✗（第一次测试就是这么翻的 ✓）

       所以：连续采 ~2 秒，**取最大值** ✓
    """
    secs = settings.装备脉动秒数 if seconds is None else seconds
    boxes = list(settings.装备图标位置)
    peak = [0] * len(boxes)
    from autobot.actions import grab_frame

    t0 = time.time()
    got = 0
    while got == 0 or (time.time() - t0) < secs:
        m = _green_mask(grab_frame(client).image)
        for i, (x1, y1, x2, y2) in enumerate(boxes):
            peak[i] = max(peak[i], int(m[y1:y2, x1:x2].sum()))
        got += 1
        time.sleep(0.25)

    keys = list(settings.装备键位顺序)
    return [{"box": b, "peak": peak[i],
             "on": peak[i] > settings.绿光晕峰值阈值,
             "key": keys[i] if i < len(keys) else "?"}
            for i, b in enumerate(boxes)]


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
        import cv2

        from autobot.actions import grab_frame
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
            print(f"  #{i + 1}  ({d['box'][0]},{d['box'][1]})  峰值绿 {d['peak']:>4d} px  "
                  f"{'开着 ✓' if d['on'] else '关着'}   对应键 {d['key']}")
        print(f"  （采了约 {settings.装备脉动秒数} 秒取峰值 ✓ 阈值 {settings.绿光晕峰值阈值} ✓）")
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
