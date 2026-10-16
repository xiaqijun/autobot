"""可持续刷怪主循环 —— 从扫描到打完一架，**一个进程一直转** ✓

    uv run python scripts/farm_loop.py --check      # 预检（只读）：窗口 / 扫描器 / 装备
    uv run python scripts/farm_loop.py --dry-run    # 演练一整轮（只读 + 念动作 ✗ 不按键）
    uv run python scripts/farm_loop.py --yes        # 真跑（Ctrl+C 停 ✓）

    --cycles 5        跑 5 轮就停（默认 0 = 一直转 ✓）
    --travel 45       跃迁后等多少秒（默认 settings.跃迁等待秒数）
    --farm 300        打多少秒（默认 settings.打怪秒数）
    --no-escape       红名只**收无人机 + 报警**，不跑路（手动玩时用 ✓）
    --no-attack       不开攻击装备（临时关掉 ✓）

一轮（cycle）是什么
-------------------
    ① 读扫描器（OCR ✓ 不动键鼠）-> 挑**最近的废弃古斯塔斯老巢**
    ② 单击那一行 -> 右键 -> 跃迁至 0 m 内
    ③ 途中：开防御装备（**先看状态**，已开的不按 ✓ —— 防 toggle 误关 ✓）
    ④ 等落地（--travel 秒）—— 期间每 5 秒看一眼本地（红名 -> 应急 ✓）
    ⑤ 放无人机（Shift+F）
    ⑥ 攻击装备（settings.攻击装备 填了才开 ✓）
    ⑦ 打（--farm 秒）—— 期间每 5 秒看本地、每 60 秒复查防御装备
    ⑧ 收无人机（Shift+R）-> 回 ①

应急（红名）
------------
    收无人机 -> 跃迁到「安全点」窗口那一行（没点到就退到总览里蓝色那条 ✓）
    -> 回主循环（列表还在，接着挑下一个 ✓）

为什么这样搭（三条硬约束）
--------------------------
1 **一个进程调度全部** ✓
    HID 设备只有一台，两套流程同时在发命令会互相插队 ✗ ——
    所以 local_watch 那套"盯本地"是**并进来的**，不是另开一个脚本 ✓

2 **重活进子进程** ✓
    torch / onnxruntime 和抓帧在同一个进程里会打架（访问违例 ✗，见 ocr_worker.py）：
        YOLO  -> 子进程跑 detect.py（开跑时一次，坐标存 windows.json ✓）
        OCR   -> 常驻 OcrClient（一个进程反复用，模型只加载一次 ✓）
    主进程只用 cv2/numpy + 子进程 -> **可以一直抓帧** ✓（local_watch 早证明了 ✓）

3 **不可逆的动作先核对** ✓
    跃迁之前先确认：窗口认得到（YOLO 整框）✓ 名单读得出 ✓ 名字对得上 ✓ 点得到 ✓
    —— 有一条不满足就**不跳**（宁可空一轮 ✗）

每一步失败了怎么办（可持续的关键）
----------------------------------
    读名单失败 / 没有目标  -> 重扫（配了快捷键才按 ✓）-> 等一会再读 ✓ 不退出 ✓
    没点到「跃迁至 0 m 内」-> 报警 + 这轮不跳，下一轮重选 ✓
    防御装备掉了          -> 报警 + 自动重开 ✓
    本地出现红名          -> 应急：收无人机 + 跑路 ✓
    任何异常              -> 打印 + 睡 15 秒 + 接着转 ✓（不整个崩掉 ✓）
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
import traceback
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "yolo"))
sys.path.insert(0, str(_REPO / "src"))

import friendly_check as fc  # noqa: E402
import local_watch as lw  # noqa: E402
import modules as mod  # noqa: E402
import scan_anomalies as sa  # noqa: E402
import settings  # noqa: E402
import warp_safe as ws  # noqa: E402

from autobot.actions import grab_frame, warp_to_row  # noqa: E402
from autobot.human import human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import click_row  # noqa: E402
from autobot.scanner import ScanRow  # noqa: E402
from autobot.vision import Matcher  # noqa: E402
from autobot.window import (  # noqa: E402
    find_eve_clients,
    input_focus,
    is_clickable,
    restore_window,
)

PROFILE_DIR = _REPO / "ui_profiles"
WINDOWS_JSON = PROFILE_DIR / "yolo" / "windows.json"
"""窗口坐标缓存（YOLO 给的 ✓）—— 主循环不自己跑 torch ✗，读这个 ✓"""

ROW_HALF = 6
"""行框上下各留这么多 ✓（行高 20px、名字字高约 12px -> 取 6 稳在行内 ✓）"""

CLICK_X1, CLICK_X2 = 100, 380
"""窗口内横向落点范围 = **名字列** ✓（避开最右边的「信号」箭头 ✓）

和 keep_and_clear 的 COL_X1/COL_X2 一致 ✓ —— 同一套坐标在 v3 流程里实测过 ✓
"""


def log(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {text}", flush=True)


def banner(text: str) -> None:
    print()
    print("=" * 72)
    print(f"  {text}")
    print("=" * 72)


def load_windows(*, refresh: bool) -> dict:
    """拿 7 个窗口的矩形 ✓ —— **YOLO 跑在子进程里** ✓（主进程不碰 torch ✓）

    开跑时 refresh 一次（现场量 ✓）；之后读缓存（窗口不动就不用再跑 ✓）
    """
    if not refresh and WINDOWS_JSON.exists():
        try:
            data = json.loads(WINDOWS_JSON.read_text(encoding="utf-8"))
            if data:
                return data
        except (OSError, ValueError):
            pass
    script = _HERE / "yolo" / "detect.py"
    r = subprocess.run(
        [sys.executable, str(script), "--json"],
        cwd=str(_REPO), capture_output=True, text=True, encoding="utf-8",
    )
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError("窗口检测失败：" + (tail[-1] if tail else f"exit={r.returncode}"))
    wins = json.loads(r.stdout.strip().splitlines()[-1])
    WINDOWS_JSON.parent.mkdir(parents=True, exist_ok=True)
    WINDOWS_JSON.write_text(json.dumps(wins, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    return wins


def show_windows(wins: dict) -> None:
    from detect import CLASS_CN, CLASSES

    got = [CLASS_CN.get(c, c) for c in CLASSES if c in wins]
    missing = [CLASS_CN.get(c, c) for c in CLASSES if c not in wins]
    log(f"窗口 {len(got)}/7：" + "、".join(got))
    if missing:
        log(f"⚠️ 没认到：{'、'.join(missing)}（关着？被压住？布局变了要重跑训练 ✓）")


def scanner_rows(client, ocr, box) -> list:
    """抓一帧 + OCR 读扫描器 ✓（**一帧只抓一次** ✓ 这帧只给 OCR 用 ✓）"""
    return sa.read_list(client=client, img=grab_frame(client).image, box=box, ocr=ocr)


def pick_target(client, ocr, box, km, rng, *, press_allowed: bool = True) -> dict | None:
    """读扫描器 -> 挑**最近的**废弃古斯塔斯老巢 ✓

    没有就重扫（**配了快捷键才按** ✓）-> 等一会再读；最多 3 轮 ✓
    返回 ``None`` = 这轮没得打（主循环会等一会再来 ✓）

    :param press_allowed: ``False`` = 演练模式，**不按重扫键** ✗
    """
    x1, y1, x2, y2 = box
    for attempt in range(1, 4):
        rows = scanner_rows(client, ocr, box)
        keepers = sorted((r for r in rows if r["keep"]),
                         key=lambda r: sa.distance_au(r["距离"]))
        if keepers:
            t = keepers[0]
            nb = t.get("名字框")
            cy = (nb[1] + nb[3]) // 2 if nb else t["y"] + 7
            row = ScanRow(index=0, top=cy - ROW_HALF, bottom=cy + ROW_HALF,
                          x1=x1 + CLICK_X1, x2=x1 + CLICK_X2)
            log(f"目标：{t['距离']:<10} {t['ID']:<8} {t['名字']}"
                f"    （读到 {len(rows)} 条 / 老巢 {len(keepers)} 个）")
            return {"row": row, "名字": t["名字"], "距离": t["距离"], "ID": t["ID"]}

        log(f"扫描器里没有废弃的古斯塔斯老巢（读到 {len(rows)} 条）")
        if attempt >= 3:
            break
        if settings.重扫热键 and press_allowed:
            log(f"→ 重扫：按 {settings.重扫热键}")
            with input_focus(client.hwnd, activate=True):
                time.sleep(0.4)
                mod.press_keys(km, [settings.重扫热键], rng=rng)
            time.sleep(8.0)
        else:
            wait = settings.没有目标等待秒数
            why = "演练：不按键" if not press_allowed else "没配「重扫热键」"
            log(f"→ {why} —— 等 {wait:g} 秒再读一遍"
                f"{'（真跑会按 settings.重扫热键 重扫 ✓）' if not press_allowed else ''}")
            time.sleep(wait if press_allowed else 0.1)
            if not press_allowed:
                break
    return None


def wait_watch(client, seconds: float, *, what: str, red_interval: float,
               mod_check=None, on_mod_off=None, mod_interval: float = 60.0) -> str:
    """等 ``seconds`` 秒，**顺便一直盯着** ✓

    返回 ``"done"``（等到了）或 ``"red"``（本地出现红名，立刻返回 ✓）

    * 每 ``red_interval`` 秒看一次本地 ✓（不动键鼠 ✓ 抓屏能穿透遮挡 ✓）
    * 给了 ``mod_check`` 就每 ``mod_interval`` 秒复查一次装备 ——
      掉了的话报警 + 调 ``on_mod_off()`` 重开 ✓（然后接着等 ✓）
    """
    t0 = time.monotonic()
    t_red = t0
    t_mod = t0 + mod_interval
    t_log = t0 + 30
    log(f"等 {seconds:g} 秒（{what}）—— 期间每 {red_interval:g} 秒看一眼本地 ✓")
    while True:
        now = time.monotonic()
        left = t0 + seconds - now
        if left <= 0:
            return "done"
        if mod_check is not None and now >= t_mod:
            t_mod = now + mod_interval
            try:
                off = mod_check()
            except Exception as exc:
                log(f"⚠️ 复查装备失败（{exc}）")
                off = []
            if off and on_mod_off is not None:
                lw.alarm(f"防御装备掉了（{'、'.join(off)}）—— 重开 ✗")
                on_mod_off()
            continue
        if now >= t_red:
            t_red = now + red_interval
            try:
                rows = reds_now(client)
            except Exception as exc:
                log(f"⚠️ 看本地失败（{exc}）—— 稍后再看")
                rows = []
            if rows:
                total = sum(b - a + 1 for a, b, _ in rows)
                lw.alarm(f"本地出现红名！{len(rows)} 段红色（共 {total} 行扫描线）")
                return "red"
        if now >= t_log:
            log(f"  （{what}还剩 {max(0.0, left):.0f} 秒）")
            t_log = now + 60
        time.sleep(0.25)


def reds_now(client) -> list:
    """看一眼本地名单有没有红名 ✓ —— 用的是 local_watch 那套实测过的判据 ✓"""
    return lw.enemies_in_local(client)


def escape(client, km, matcher, rng, *, no_escape: bool) -> None:
    """应急：**收无人机 -> 跑路** ✓

    跑路两级（和 warp_safe.py 一致 ✓）：
        ① 「安全点」窗口那一行（位置固定 ✓）
        ② 总览里**蓝色底纹**那条（跃迁页 ✓ 取最上面 = 最近 ✓）
    """
    with input_focus(client.hwnd, activate=True):
        time.sleep(0.3)
        log(f"收无人机（{settings.收无人机}）…")
        mod.press_keys(km, [settings.收无人机], rng=rng)

    if no_escape:
        lw.alarm("--no-escape：没跑路 —— 自己判断 ✗")
        return

    with input_focus(client.hwnd, activate=True):
        human_pause(rng, (0.2, 0.4))
        log("跑路①：试「安全点」窗口那一行…")
        if ws.warp_safe_spot(client, km, matcher, region=ws.SAFE_ROW, rng=rng):
            log("✅ 跃迁指令已发（安全点）")
            return
        # 没点到 -> 按一下 Esc 关掉可能弹出来的菜单 ✓ -> 退到总览那条
        mod.press_keys(km, ["esc"], rng=rng)
        human_pause(rng, (0.3, 0.6))
        log("跑路②：退到总览，找蓝色底纹那条…")
        try:
            rows, (x1, y1, x2, y2) = ws.blue_rows_now(client, fc.DEFAULT_REGION)
        except Exception as exc:
            lw.alarm(f"读总览失败（{exc}）—— **手动跳** ✗")
            return
        if not rows:
            lw.alarm("总览里没有蓝色底纹的行 —— **手动跳** ✗")
            return
        a, b, _ = rows[0]
        mid = (a + b) // 2
        row = ScanRow(index=0, top=mid - 11, bottom=mid + 11,
                      x1=x1 + 20, x2=x2 - 20)
        if warp_to_row(client, km, matcher, row):
            log("✅ 跃迁指令已发（总览蓝条）")
        else:
            lw.alarm("总览那条也没点到 —— **手动跳** ✗")


def press_checked(client, km, keys, rng, *, what: str) -> None:
    """开装备（**带状态保护** ✓）—— 已经开着的不按 ✓"""
    log(f"开{what}…")
    mod.ensure_checked(client, km, keys, rng=rng)


def one_cycle(client, km, matcher, ocr, wins, rng, args) -> str:
    """跑完整一轮 ✓ 返回结局：``done`` / ``skipped`` / ``escaped``"""
    box = wins.get("scanner")
    if box is None:
        log("⚠️ 没认到扫描器窗口 —— 现场重跑一次窗口检测…")
        wins = load_windows(refresh=True)
        box = wins.get("scanner")
        if box is None:
            raise RuntimeError("还是没认到扫描器窗口（它关着？被压住了？）")

    # ---- ① 挑目标 ----
    target = pick_target(client, ocr, box, km, rng)
    if target is None:
        return "skipped"

    # ---- ② 跃迁（+ ③ 途中开防御）----
    row = target["row"]
    with input_focus(client.hwnd, activate=True):
        time.sleep(0.35)
        if not is_clickable(client, (row.x1 + row.x2) // 2, (row.top + row.bottom) // 2):
            raise RuntimeError("目标那一行点不到（被别的窗口挡了？）—— 这轮不跳 ✗")
        log("单击目标那一行（选中 ✓）…")
        click_row(client, km, row, rng=rng)
        human_pause(rng, (0.25, 0.5))
        log("右键 -> 跃迁至 0 m 内…")
        if not warp_to_row(client, km, matcher, row):
            lw.alarm("没点到「跃迁至 0 m 内」—— 这轮不跳，下一轮重选 ✗")
            return "skipped"
        press_checked(client, km, settings.防御装备, rng,
                      what="防御装备（跃迁途中提前开 ★）")

    # ---- ④ 等落地（盯本地 ✓）----
    if wait_watch(client, args.travel, what="跃迁在途 + 落地", rng=rng,
                  red_interval=settings.红名检查间隔) == "red":
        escape(client, km, matcher, rng, no_escape=args.no_escape)
        return "escaped"

    # ---- ⑤ 放无人机（+ ⑥ 攻击装备）----
    with input_focus(client.hwnd, activate=True):
        time.sleep(0.3)
        log(f"放无人机（{settings.放无人机}）…")
        mod.press_keys(km, [settings.放无人机], rng=rng)
        human_pause(rng, (0.4, 0.9))
        if settings.攻击装备 and not args.no_attack:
            press_checked(client, km, settings.攻击装备, rng, what="攻击装备")

    # ---- ⑦ 打（盯本地 + 复查装备 ✓）----
    def defense_off() -> list:
        st = mod.sample_status(client)
        want = set(settings.防御装备)
        return [d["key"] for d in st if (not d["on"]) and d["key"] in want]

    def reopen() -> None:
        with input_focus(client.hwnd, activate=True):
            press_checked(client, km, settings.防御装备, rng, what="防御装备（掉了重开）")

    if wait_watch(client, args.farm, what="打怪", rng=rng,
                  red_interval=settings.红名检查间隔,
                  mod_check=defense_off, on_mod_off=reopen,
                  mod_interval=settings.装备复查秒数) == "red":
        escape(client, km, matcher, rng, no_escape=args.no_escape)
        return "escaped"

    # ---- ⑧ 收无人机 ----
    with input_focus(client.hwnd, activate=True):
        time.sleep(0.3)
        log(f"收无人机（{settings.收无人机}）…")
        mod.press_keys(km, [settings.收无人机], rng=rng)
        human_pause(rng, (0.3, 0.7))
    return "done"


def main() -> int:
    ap = argparse.ArgumentParser(description="可持续刷怪主循环（一轮：读名单 -> 跃迁 -> 放机 -> 打 -> 收机）")
    ap.add_argument("--check", action="store_true",
                    help="预检（只读）：窗口 / 扫描器 / 装备状态")
    ap.add_argument("--dry-run", action="store_true",
                    help="演练一整轮：只读 + 念动作，**不按键、不点鼠标** ✗")
    ap.add_argument("--yes", action="store_true", help="真跑（一直转，Ctrl+C 停 ✓）")
    ap.add_argument("--cycles", type=int, default=0, help="跑几轮就停（0 = 一直转 ✓）")
    ap.add_argument("--travel", type=float, default=None, help="跃迁后等多少秒（默认 settings ✓）")
    ap.add_argument("--farm", type=float, default=None, help="打多少秒（默认 settings ✓）")
    ap.add_argument("--no-escape", action="store_true",
                    help="红名只收无人机 + 报警，**不跑路**")
    ap.add_argument("--no-attack", action="store_true", help="不开攻击装备（临时关掉 ✓）")
    args = ap.parse_args()

    args.travel = settings.跃迁等待秒数 if args.travel is None else args.travel
    args.farm = settings.打怪秒数 if args.farm is None else args.farm

    if not (args.check or args.dry_run or args.yes):
        print("三选一：--check（预检）/ --dry-run（演练）/ --yes（真跑）")
        return 1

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
    km = JDKeyDevice()
    matcher = Matcher(str(PROFILE_DIR), scales=(1.0,))
    ocr = sa.OcrClient()          # 常驻 ✓ 模型只加载一次 ✓
    try:
        banner("预检（只读 ✓）")
        wins = load_windows(refresh=True)
        show_windows(wins)

        box = wins.get("scanner")
        if box is None:
            log("❌ 没认到扫描器窗口 —— 先把「探针扫描器」打开 ✗")
            return 1
        rows = scanner_rows(client, ocr, box)
        keepers = sorted((r for r in rows if r["keep"]),
                         key=lambda r: sa.distance_au(r["距离"]))
        log(f"扫描器读到 {len(rows)} 条，废弃的古斯塔斯老巢 {len(keepers)} 个：")
        for i, r in enumerate(keepers[:5]):
            log(f"   {'★最近' if i == 0 else '     '} {r['距离']:<10} "
                f"{r['ID']:<8} {r['名字']}")
        if len(keepers) > 5:
            log(f"   …… 还有 {len(keepers) - 5} 个")

        st = mod.sample_status(client)
        for i, d in enumerate(st):
            log(f"   装备#{i + 1}  峰值绿 {d['peak']:>4d}px  "
                f"{'开着 ✓' if d['on'] else '关着'}   对应键 {d['key']}")

        if args.check:
            log("预检完 ✓（想演练加 --dry-run，想真跑加 --yes）")
            return 0

        if args.dry_run:
            banner("演练（只读 + 念动作 —— 不按键、不点鼠标 ✗）")
            target = pick_target(client, ocr, box, km, rng, press_allowed=False)
            if target:
                row = target["row"]
                log(f"演练：会单击 ({row.x1},{row.top})-({row.x2},{row.bottom}) 那一行，"
                    f"再右键 -> 跃迁至 0 m 内")
                log(f"演练：跃迁途中开防御装备 {settings.防御装备}（先看状态 ✓）")
                log(f"演练：等 {args.travel:g} 秒（期间每 {settings.红名检查间隔:g} 秒盯本地 ✓）")
                log(f"演练：放无人机（{settings.放无人机}）")
                if settings.攻击装备 and not args.no_attack:
                    log(f"演练：开攻击装备 {settings.攻击装备}")
                log(f"演练：打 {args.farm:g} 秒（每 {settings.装备复查秒数:g} 秒复查防御 ✓）")
                log(f"演练：收无人机（{settings.收无人机}）")
                log("演练到此为止 ✓ —— 上面这些真做会**真的按下去** ✓ 确认无误再加 --yes")
            else:
                log("演练：当前没有目标 —— 真跑会重扫/等待，然后继续 ✓")
            return 0

        # ---- 真跑 ----
        banner("主循环开跑 ✓（Ctrl+C 停）"
               + (f"   —— 跑 {args.cycles} 轮" if args.cycles else "   —— 一直转"))
        done = 0
        while True:
            done += 1
            banner(f"第 {done} 轮")
            try:
                outcome = one_cycle(client, km, matcher, ocr, wins, rng, args)
                log(f"这一轮：{outcome}")
                if outcome == "skipped":
                    time.sleep(10.0)
                elif outcome == "escaped":
                    time.sleep(10.0)
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                lw.alarm(f"这一轮出岔子（{type(exc).__name__}: {exc}）—— 睡 15 秒接着转 ✓")
                traceback.print_exc()
                time.sleep(15.0)
            if args.cycles and done >= args.cycles:
                banner("跑满轮数，收工 ✓")
                return 0
    except KeyboardInterrupt:
        banner("Ctrl+C —— 收工 ✓（游戏里的状态保持原样 ✓）")
        return 0
    finally:
        ocr.close()


if __name__ == "__main__":
    raise SystemExit(main())
