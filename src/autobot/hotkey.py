"""组合键：解析（``"alt+f1"``）和**拟人地按下去** ✓。

从 ``scripts/modules.py`` 搬进来的 ✓（那边现在只剩 CLI 壳子 ✓）。

拟人的关键：修饰键**包住**主键 —— Alt 先按下 -> F1 按下 -> F1 弹起 ->
Alt 稍晚松开 ✓（``autobot.human.human_key`` ✓），而且两个键之间有人的间隔 ✓。
"""

from __future__ import annotations

import random

from .human import human_key, human_pause
from .jdkey import JDKeyDevice, Modifier

__all__ = ["MOD_MAP", "parse_hotkey", "press_keys"]

MOD_MAP = {
    "alt": Modifier.LALT, "lalt": Modifier.LALT, "ralt": Modifier.RALT,
    "ctrl": Modifier.LCTRL, "lctrl": Modifier.LCTRL, "rctrl": Modifier.RCTRL,
    "shift": Modifier.LSHIFT, "lshift": Modifier.LSHIFT, "rshift": Modifier.RSHIFT,
    "win": Modifier.LGUI, "gui": Modifier.LGUI,
}
"""键位名 -> 修饰键位掩码 ✓"""


def parse_hotkey(spec: str) -> tuple[int, str]:
    """``"alt+f1"`` -> ``(Modifier.LALT, "f1")`` ✓"""
    mods = 0
    key = ""
    for part in spec.lower().replace(" ", "").split("+"):
        if not part:
            continue
        if part in MOD_MAP:
            mods |= int(MOD_MAP[part])
        else:
            key = part
    if not key:
        raise ValueError(f"键位里没认到主键：{spec!r}")
    return mods, key


def press_keys(km: JDKeyDevice, keys, *, rng: random.Random | None = None,
               dry: bool = False) -> None:
    """按一串组合键（拟人 ✓）—— 修饰键包住主键，两个键之间有人的间隔 ✓"""
    rng = rng or random.Random()
    for spec in keys:
        mods, key = parse_hotkey(spec)
        names = "+".join(m.name for m in Modifier if int(m) & mods) or "（无）"
        if dry:
            print(f"  （演练）{spec:<10} -> 修饰 {names} + 主键 {key}")
            continue
        human_key(km, key, mods, rng=rng)          # 修饰键包住主键 ✓
        print(f"  ✓ {spec}")
        human_pause(rng, (0.35, 0.85))             # 两个键之间也有人味 ✓
