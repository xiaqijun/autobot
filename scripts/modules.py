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
    """**开防御装备** —— 给别的流程调用（跃迁途中调用 ✓）"""
    press_keys(km, keys, rng=rng, dry=dry)


def main() -> int:
    ap = argparse.ArgumentParser(description="开装备（默认：防御装备 ALT+F1 / ALT+F2）")
    ap.add_argument("--keys", default=",".join(DEFENSE),
                    help="逗号分隔，如 alt+f1,alt+f2（默认就是防御装备 ✓）")
    ap.add_argument("--dry-run", action="store_true", help="只念，不真按")
    ap.add_argument("--wait-ok", action="store_true", help="按之前先等你回车")
    args = ap.parse_args()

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
    with input_focus(client.hwnd):        # 按键要送到游戏窗口 ✓
        time.sleep(0.35)
        press_keys(km, keys, rng=rng)
    print("装备开好了 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
