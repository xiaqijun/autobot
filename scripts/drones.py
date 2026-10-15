"""释放 / 回收无人机（走**硬件键盘**，拟人节奏）。

    uv run python scripts/drones.py --launch            # 演练：只说会按什么
    uv run python scripts/drones.py --launch --yes      # 真按
    uv run python scripts/drones.py --recall --yes      # 回收
    uv run python scripts/drones.py --cycle --wait 45 --yes   # 放 -> 停 45s -> 收

快捷键
------
EVE 默认::

    释放无人机    Shift + F
    回收无人机    Shift + R

**这是可以自己改的** —— 游戏里「快捷键 → 无人机」那一栏。所以这两个键都做成
参数（``--launch-key`` / ``--recall-key``），默认值只是 EVE 的**出厂设置**。
按错了不会出大事（顶多没反应），但如果你的键位改过、按了没反应，
先用默认值演练看一眼，再改参数。

为什么不做"验证有没有放出来"
----------------------------
要确认无人机真的出来了，只能看画面（无人机数量在无人机舱 UI 里）——
那又要认图标、认数字，脆得很，而且这一步**没有不可逆的后果**（放了再收就行）。

所以这里**只负责按键**，并且把"按了什么、什么时候按的"如实打出来。
真要判断成功与否，交给看得见的人（或者以后有需要再加视觉校验）。

安全检查
--------
* 默认**演练**，要真按必须显式加 ``--yes``
* 先确认 EVE 客户端在、没最小化，并把窗口置顶后才按
* 打完键**不碰鼠标**（这一版只管键盘，避免误点到太空里的东西）
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from autobot.human import human_key, human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice, Modifier  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

LAUNCH_KEY = "f"
"""释放无人机（EVE 默认 ``Shift+F``）。"""

RECALL_KEY = "r"
"""回收无人机（EVE 默认 ``Shift+R``）。"""


def press(km: JDKeyDevice, key: str, *, rng: random.Random) -> None:
    """按 ``Shift`` + ``key`` 一次。

    用 :func:`~autobot.human.human_key` 而不是 ``km.hotkey`` —— 后者是
    ``AUTO_10MS``（10ms 内按下弹起、修饰键和主键**同时**松开），一眼是机器。
    真人按组合键时修饰键是**包住**主键的：Shift 先按下、主键按下、主键弹起、
    Shift 稍晚松开。
    """
    human_key(km, key, Modifier.LSHIFT, rng=rng)


def main() -> int:
    ap = argparse.ArgumentParser(description="释放 / 回收无人机（硬件键盘）")
    ap.add_argument("--launch", action="store_true", help="释放无人机")
    ap.add_argument("--recall", action="store_true", help="回收无人机")
    ap.add_argument("--cycle", action="store_true",
                    help="释放 -> 停一会 -> 回收（时长看 --wait）")
    ap.add_argument("--wait", type=float, default=45.0,
                    help="--cycle 里释放之后停多少秒再回收（默认 45）")
    ap.add_argument("--launch-key", default=LAUNCH_KEY,
                    help=f"释放用的主键（默认 {LAUNCH_KEY!r}，EVE 出厂是 Shift+F）")
    ap.add_argument("--recall-key", default=RECALL_KEY,
                    help=f"回收用的主键（默认 {RECALL_KEY!r}，EVE 出厂是 Shift+R）")
    ap.add_argument("--yes", action="store_true", help="真按（不加就是演练）")
    args = ap.parse_args()

    if not (args.launch or args.recall or args.cycle):
        print("要做什么？ --launch 释放 / --recall 回收 / --cycle 放完再收")
        return 1

    # 要按的动作排成一条时间线：[(等多久, 按什么), ...]
    plan: list[tuple[float, str, str]] = []
    if args.launch or args.cycle:
        plan.append((0.0, args.launch_key, "释放"))
    if args.recall or args.cycle:
        if args.cycle:
            plan.append((args.wait, args.recall_key, "回收"))
        else:
            plan.append((0.0, args.recall_key, "回收"))

    print("要按的组合键：")
    for delay, key, what in plan:
        when = "立刻" if delay == 0 else f"等 {delay:g} 秒后"
        print(f"  {when:<14} Shift+{key.upper()}   {what}无人机")

    if not args.yes:
        print()
        print("演练结束（没碰键盘）。确认无误后加 --yes 真按。")
        print("  如果游戏里改过快捷键，用 --launch-key / --recall-key 指定主键。")
        return 0

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]

    if not client.capturable:
        print("客户端最小化了 —— 自动还原…")
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        clients = find_eve_clients()
        client = clients[0]
        if not client.capturable:
            print("  ❌ 还原后还是抓不到画面 —— 手动把游戏窗口点出来再重跑")
            return 1

    km = JDKeyDevice()
    rng = random.Random()

    with input_focus(client.hwnd):
        time.sleep(rng.uniform(0.5, 0.9))
        t0 = time.perf_counter()
        for delay, key, what in plan:
            if delay > 0:
                print(f"  等 {delay:g} 秒（{what}之前）…")
                time.sleep(delay)
            print(f"  Shift+{key.upper()}   {what}无人机   "
                  f"(t+{time.perf_counter() - t0:.1f}s)")
            press(km, key, rng=rng)
            human_pause(rng, (0.25, 0.6))
        print(f"  完成（总 {time.perf_counter() - t0:.1f}s）")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
