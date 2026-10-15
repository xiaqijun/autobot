"""刷怪流程：跃迁到废弃老巢 -> 放无人机 -> 打一阵 -> 收回来。

    uv run python scripts/rat.py                     # 演练（只演跃迁那一步）
    uv run python scripts/rat.py --yes               # 真做
    uv run python scripts/rat.py --yes --travel 45 --farm 300

流程::

    1  跃迁到最近的废弃老巢（调 warp_to_den：读名单 -> 清理 -> 跃迁）
    2  等 --travel 秒（跃迁在途 + 落地的时间）
    3  释放无人机（Shift+F）
    4  等 --farm 秒（打怪）
    5  回收无人机（Shift+R）

为什么是**固定等待**，而不是"自动判断打完了"
--------------------------------------------
判断"这个点打完了"至少要看得懂三样东西：总览里异常还在不在、无人机还剩几架、
怪是不是都死了 —— 全是认画面的事，**而且判错的代价不小**：提前收无人机就是
怪没打完、白跑一趟；该走不走就是干等着。

所以这一版**老老实实用固定时长**，两个时长都做成参数（``--travel`` /
``--farm``），让人按自己的船、无人机和打怪速度调。等这几个动作稳定跑顺了、
也知道各自实际要多久了，再谈"自动判断"。

为什么用 run_script 而不是把两个脚本重构成函数
----------------------------------------------
``warp_to_den`` / ``drones`` 都还是"脚本"（逻辑写在 ``main()`` 里），
没有可以直接调的 ``warp_to(...)`` / ``launch()``。这一版**先把链路串起来**，
用 ``run_script`` 临时替换 ``sys.argv`` 去调它们的 ``main()`` ——
不改动那两个已经跑通的东西，风险最低。

**下一步该做的重构**：把 ``warpen()`` / ``launch()`` / ``recall()`` 暴露成
函数，这个 ``run_script`` 就能删掉。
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

import drones  # noqa: E402
import warp_to_den  # noqa: E402

from autobot.human import human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402


def run_script(mod, argv: list[str]) -> int:
    """调另一个脚本的 ``main()``（用 ``sys.argv`` 喂参数）。

    ``argparse`` 只认 ``sys.argv``，所以这里临时换掉再换回来 —— 用完一定还原，
    免得影响后面（比如 ``drones`` 里再调一次 ``parse_args``）。
    """
    old = sys.argv
    sys.argv = [mod.__name__, *argv]
    try:
        return mod.main()
    finally:
        sys.argv = old


def wait(seconds: float, what: str, *, rng: random.Random) -> None:
    """等 ``seconds`` 秒，**每 30 秒报一次进度**（不然看着像卡死）。"""
    if seconds <= 0:
        print(f"  （{what}：不等待）")
        return
    print(f"  等待 {seconds:g} 秒（{what}）…")
    t0 = time.perf_counter()
    while True:
        left = seconds - (time.perf_counter() - t0)
        if left <= 0:
            break
        time.sleep(min(30.0, left))
        left = seconds - (time.perf_counter() - t0)
        if left > 0:
            print(f"    还剩 {left:.0f} 秒（{what}）")
    print(f"  {what}结束")


def main() -> int:
    ap = argparse.ArgumentParser(description="刷怪流程：跃迁 -> 放无人机 -> 打 -> 收")
    ap.add_argument("--warp", default=warp_to_den.DEFAULT_TARGET,
                    help=f"去哪种刷怪点（完整名称，默认 {warp_to_den.DEFAULT_TARGET!r}）")
    ap.add_argument("--travel", type=float, default=45.0,
                    help="跃迁后等多久再放无人机（默认 45 秒：在途 + 落地 + 怪刷出来）")
    ap.add_argument("--farm", type=float, default=300.0,
                    help="放完无人机打多久（默认 300 秒）")
    ap.add_argument("--no-clear", action="store_true",
                    help="跃迁那一步**不动列表**（透传给 warp_to_den）")
    ap.add_argument("--yes", action="store_true", help="真做（不加就只演跃迁那一步）")
    args = ap.parse_args()

    print("=" * 78)
    print("刷怪流程")
    print("=" * 78)
    print(f"  1. 跃迁到最近的「{args.warp}」")
    print(f"  2. 等 {args.travel:g} 秒（在途 + 落地）")
    print(f"  3. 释放无人机   Shift+F")
    print(f"  4. 打 {args.farm:g} 秒")
    print(f"  5. 回收无人机   Shift+R")
    print(f"  合计大约 {args.travel + args.farm + 60:.0f} 秒（含读名单和跃迁那几步）")

    # ---- 1. 跃迁 ----
    print()
    print("=" * 78)
    print("第 1 步：跃迁")
    print("=" * 78)
    argv = ["--warp", args.warp]
    if args.no_clear:
        argv.append("--no-clear")
    if args.yes:
        argv.append("--yes")
    rc = run_script(warp_to_den, argv)
    if rc != 0:
        print()
        print("跃迁这一步没成 —— 中止（后面几步都不做）")
        return rc

    if not args.yes:
        print()
        print("=" * 78)
        print("演练结束（只演了跃迁那一步，没动游戏）")
        print("=" * 78)
        print(f"  真做时会接着：等 {args.travel:g} 秒 -> Shift+F 放无人机 -> "
              f"打 {args.farm:g} 秒 -> Shift+R 收回来")
        print("  确认无误后加 --yes 真做。")
        return 0

    # ---- 2. 等落地 ----
    rng = random.Random()
    print()
    print("=" * 78)
    print("第 2 步：等落地")
    print("=" * 78)
    wait(args.travel, "跃迁在途 + 落地", rng=rng)

    # ---- 3. 放无人机 ----
    print()
    print("=" * 78)
    print("第 3 步：释放无人机")
    print("=" * 78)
    rc = run_script(drones, ["--launch", "--yes"])
    if rc != 0:
        print("  ⚠️ 释放无人机没成 —— 继续（人还在点里，值得手动看一眼）")

    # ---- 4. 打 ----
    print()
    print("=" * 78)
    print(f"第 4 步：打怪（{args.farm:g} 秒）")
    print("=" * 78)
    wait(args.farm, "打怪", rng=rng)

    # ---- 5. 收无人机 ----
    print()
    print("=" * 78)
    print("第 5 步：回收无人机")
    print("=" * 78)
    rc = run_script(drones, ["--recall", "--yes"])
    if rc != 0:
        print("  ⚠️ 回收无人机没成 —— 手动看一眼，别把无人机丢在外面")

    print()
    print("=" * 78)
    print("这一轮结束")
    print("=" * 78)
    print("  想接着去下一个点，再跑一次本脚本就行（列表已经被清成只剩老巢了）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
