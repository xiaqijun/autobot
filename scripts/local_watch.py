"""盯本地(Local)名单：出现红名就**收无人机 + 报警**。

    uv run python scripts/local_watch.py                  # 默认每 1 秒看一次
    uv run python scripts/local_watch.py --interval 3
    uv run python scripts/local_watch.py --once           # 只看一次就退出
    uv run python scripts/local_watch.py --no-recall      # 只报警，不动游戏

流程::

    循环:
        抓一帧 -> 看本地名单里有没有**红色底纹的行**（== 红名敌人）
            有  ->  ① Shift+R 收无人机   ② 大声报警
            没有 ->  等 --interval 秒再看

只报警一次
----------
从"没有"变成"有"的那一刻报一次，**之后不再重复刷屏**（否则每 5 秒喊一次，
人就不看了）。红名消失后重新武装。

跃迁那一步为什么还没接
----------------------
用户选的是"跃迁到保存的安全点书签"，而那些书签在
**「地点」窗口 -> 共享地点 -> 荣耀海军共享位文件夹** 里（``个人地点`` 是空的 [0]）。

点它需要：打开「地点」窗口 -> 展开文件夹 -> 右键某一行 -> 点「跃迁」。
每一步都要认位置，而且窗口的滚动状态会变 —— **没标定过就是瞎点**，
在"有人在门口等着"这种时刻瞎点，比不动还危险。

所以这一版把**检测 + 收无人机 + 报警**做扎实（这三样不依赖任何新标定），
跃迁那一步等把落点的点法定下来再接。

为什么只认红名
--------------
本地名单按声望上色。**红/橙 = 声望负，认得出；白 = 中性，认不出。**
用户确认过："红色，有敌对跃迁到友军建筑" —— 所以目标是红名，够用。
（白名的过路海盗认不出来是已知局限，写在 friendly_check 的 docstring 里。）

用法（当模块）
--------------
    from local_watch import enemies_in_local
    rows = enemies_in_local(client)      # [] = 没红名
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

import friendly_check as fc  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402


def enemies_in_local(client, region=fc.LOCAL_REGION) -> list[tuple[int, int, float]]:
    """本地名单里"红名"的行（判据见 fc.enemy_rows：红的是**名字前面的图标**）。``[]`` = 没有红名。

    返回 ``[(y1, y2, 最宽占比), ...]`` —— 每一段是一条（或几条挨着的）红名行。
    """
    img = grab_frame(client).image
    tint, (x1, y1, x2, y2) = fc.tint_of(img, region, "red")
    return fc.enemy_rows(tint, y1)


def alarm(text: str) -> None:
    """报警：控制台加框 + ``\\a`` 响铃（Windows 终端会响）。"""
    line = "!" * 78
    print()
    print(line)
    print(f"  {text}")
    print(line)
    print("\a", end="", flush=True)
    print()


def main() -> int:
    ap = argparse.ArgumentParser(description="盯本地名单，出现红名就收无人机 + 报警")
    ap.add_argument("--interval", type=float, default=1.0,
                    help="每几秒看一次（默认 5）")
    ap.add_argument("--region", type=fc.parse_region, default=fc.LOCAL_REGION,
                    help=f"本地名单区域 x1,y1,x2,y2（默认 {fc.LOCAL_REGION}）")
    ap.add_argument("--no-recall", action="store_true",
                    help="只报警，**不动游戏**（不收无人机）")
    ap.add_argument("--no-escape", action="store_true",
                    help="不收无人机之后**不跃迁**（只报警 + 收无人机）")
    ap.add_argument("--escape-region", type=fc.parse_region, default=fc.DEFAULT_REGION,
                    help=f"跃迁目标所在的总览区域（默认 {fc.DEFAULT_REGION}）")
    ap.add_argument("--once", action="store_true", help="只看一次就退出")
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
        if not client.capturable:
            print("  ❌ 还原后还是抓不到画面")
            return 1

    rng = random.Random()
    print(f"盯本地名单（区域 {args.region}，每 {args.interval:g} 秒一次）")
    print("  Ctrl+C 退出")
    if args.no_recall:
        print("  ⚠️ --no-recall：只报警，不收无人机")

    armed = True          # 只在"没有 -> 有"的那一刻报警
    while True:
        with input_focus(client.hwnd):
            time.sleep(0.3)
            rows = enemies_in_local(client, args.region)

        if rows:
            if armed:
                total = sum(b - a + 1 for a, b, _ in rows)
                alarm(f"本地出现红名！{len(rows)} 条红色底纹的行（共 {total} 条扫描线）")
                for a, b, f in rows:
                    print(f"    y {a}~{b}   {f:.0f} 个红像素")
                if not args.no_recall:
                    print()
                    print("  收无人机…")
                    import drones          # 延迟导入：不用它就不碰
                    from rat import run_script
                    rc = run_script(drones, ["--recall", "--yes"])
                    print("  ✅ 收无人机指令已发" if rc == 0
                          else "  ⚠️ 收无人机没成 —— 手动看一眼")
                if not args.no_escape:
                    print()
                    print("  跃迁到总览里蓝色的那一条（安全建筑）…")
                    import warp_safe       # 延迟导入
                    from rat import run_script
                    rc = run_script(warp_safe, ["--region", ",".join(map(str, args.escape_region)),
                                                "--yes"])
                    print("  ✅ 跃迁指令已发" if rc == 0
                          else "  ⚠️ 没跳成 —— **手动跳**")
                print()
                if args.no_escape:
                    print("  ⚠️ --no-escape：没跳走，自己判断")
                armed = False
            else:
                print(f"  （红名还在：{len(rows)} 条）")
        else:
            if not armed:
                print("  红名没了 —— 重新武装")
            armed = True
            print(f"  本地干净（{time.strftime('%H:%M:%S')}）")

        if args.once:
            return 0 if rows else 0
        time.sleep(max(0.5, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
