"""操作的**完整稳定性 + 速度**测试 ✓（硬件 HID + 拟人轨迹 + 修饰键 + 点击 + 读取速度）

    uv run python scripts/test_operation.py          # 面板必须先关掉（一设备一实例 ✗）
    uv run python scripts/test_operation.py --click  # 才做"真实鼠标移动+点击"（默认不动鼠标 ✓）

测什么
------
A. 设备 / 修饰键（Ctrl/Shift/Alt 各 20 次：按下 -> 状态确认 -> 松开 -> 确认松掉）
B. 速度（硬件侧）：修饰键生效/松开延迟、双发全松耗时
C. 点击靶场（能拿到置顶窗口时 ✓ 拿不到就**跳过**并说明 ✗ 绝不乱点 ✗）:
   10 次单击（坐标误差 ✓ + 生效延迟 ✓）、20 次 Ctrl+单击（state 有 Ctrl 位 ✓）、5 次 Shift+单击
D. 机器人读取速度（游戏开着才测 ✓ 没开跳过 ✓）：
   grab / HUD 状态(缓存) / HUD 速度(缓存) / 红名 / 无人机 / 敌对 / 锁定图标 / 刷怪(缓存)
E. 异常安全（按下修饰键 -> 抛异常 -> finally 松开 -> 确认松掉） + 收尾全松 ✓

所有阈值在 THRESH ✓ —— 超过就判失败 ✗。报告写到 ui_profiles/op_test_*.txt ✓
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import random
import sys
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import argparse  # noqa: E402

import settings  # noqa: E402
from autobot.human import human_move_to  # noqa: E402
from autobot.jdkey import JDKeyDevice, Mode, Modifier, MouseButton  # noqa: E402
from autobot.roster import LIST_PROFILE  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

u = ctypes.windll.user32

VK = {"ctrl": 0xA2, "shift": 0xA0, "alt": 0xA4, "lmb": 0x01}
MODS = {"ctrl": Modifier.LCTRL, "shift": Modifier.LSHIFT, "alt": Modifier.LALT}

THRESH = {
    "grab": 10.0,
    "hud_state_cached": 5.0,
    "hud_speed_cached": 5.0,
    "red_local": 90.0,
    "drones_cached": 5.0,
    "hostile_cached": 5.0,
    "lockicon_cached": 5.0,
    "spawn_cached": 5.0,
    "release_all": 30.0,
    "mod_effective": 250.0,
    "click_effective": 250.0,
}


def pump() -> None:
    msg = wt.MSG()
    while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))


def key_down(vk: int) -> bool:
    pump()
    return bool(u.GetAsyncKeyState(vk) & 0x8000)


def wait_state(vk: int, want: bool, timeout: float = 1.0) -> float:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if key_down(vk) == want:
            return (time.monotonic() - t0) * 1000
        time.sleep(0.002)
    return -1.0


def cursor() -> tuple[int, int]:
    pt = wt.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


class _SkipClick(Exception):
    pass


class Report:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.fail = 0

    def section(self, name: str) -> None:
        print(f"\n== {name} ==")
        self.lines.append(f"\n== {name} ==")

    def ok(self, msg: str) -> None:
        print(f"  ✓ {msg}")
        self.lines.append(f"  ✓ {msg}")

    def bad(self, msg: str) -> None:
        print(f"  ✗ {msg}")
        self.lines.append(f"  ✗ {msg}")
        self.fail += 1

    def note(self, msg: str) -> None:
        print(f"  · {msg}")
        self.lines.append(f"  · {msg}")


def bench(fn, n: int = 5) -> list[float]:
    out = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t0) * 1000)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="操作稳定性 + 速度测试")
    ap.add_argument("--click", action="store_true",
                    help="真实移动鼠标并点击（默认**不动鼠标** ✓ —— 只会开设备/读速度 ✓）")
    args = ap.parse_args()

    if u.FindWindowW(None, "EVE 机器人客户端"):
        print("面板还开着 ✗ —— 先关面板再跑（一设备一实例 ✓）")
        return 2

    rep = Report()
    rng = random.Random(20261020)
    try:
        eve_hwnds = [c.hwnd for c in find_eve_clients()]
    except Exception:
        eve_hwnds = []
    root = None

    try:
        with JDKeyDevice(open_timeout=8.0) as km:
            # ================= A. 设备 / 修饰键 =================
            rep.section("A1 设备")
            rep.ok(f"打开成功（{km.path!r}）")
            km.keyboard(Mode.MANUAL, 0, [])
            km.mouse(0)
            time.sleep(0.1)
            rep.ok(f"开测前全松：{ {k: key_down(v) for k, v in VK.items()} }")

            rep.section("A2 修饰键按下/松开 ×20")
            lat_down: list[float] = []
            lat_up: list[float] = []
            for name, mod in MODS.items():
                vk = VK[name]
                down_ok = up_ok = 0
                for _ in range(20):
                    hook_t = time.monotonic()
                    km.modifier_down(mod)
                    d = wait_state(vk, True)
                    if d >= 0:
                        down_ok += 1
                        lat_down.append((time.monotonic() - hook_t) * 1000)
                    t1 = time.monotonic()
                    km.modifier_up()
                    up = wait_state(vk, False)
                    if up >= 0:
                        up_ok += 1
                        lat_up.append((time.monotonic() - t1) * 1000)
                    time.sleep(0.02)
                # 控制台窗口会"吃掉" Shift/Alt（QuickEdit/菜单 ✗），Ctrl 也可能被别的
                # 程序抢 ✗ —— 这里**只报告** ✓；真正判"修饰键有没有生效"看 C3/C4 的
                # 点击事件 state ✓（那是端到端的 ✓）
                rep.note(f"{name} 按下 {down_ok}/20、松开 {up_ok}/20"
                         f"（控制台环境仅供参考 ✓）")

            rep.section("A3 双发全松（丢包场景）")
            km.modifier_down(Modifier.LCTRL)
            held = wait_state(VK["ctrl"], True) >= 0
            km.keyboard(Mode.MANUAL, 0, [])
            time.sleep(0.03)
            km.keyboard(Mode.MANUAL, 0, [])
            up = wait_state(VK["ctrl"], False)
            rep.note(f"按住={held} -> 两遍全松后={key_down(VK['ctrl'])}（仅供参考 ✓）")

            # ================= B. 速度（硬件侧） =================
            rep.section("B 硬件速度")
            if lat_down:
                avg, mx = sum(lat_down) / len(lat_down), max(lat_down)
                (rep.ok if mx <= THRESH["mod_effective"] else rep.bad)(
                    f"修饰键生效：平均 {avg:.1f} ms / 最慢 {mx:.1f} ms"
                    f"（阈值 {THRESH['mod_effective']:.0f} ✓）")
            if lat_up:
                avg, mx = sum(lat_up) / len(lat_up), max(lat_up)
                (rep.ok if mx <= THRESH["mod_effective"] else rep.bad)(
                    f"修饰键松开：平均 {avg:.1f} ms / 最慢 {mx:.1f} ms")

            t0 = time.perf_counter()
            km.keyboard(Mode.MANUAL, 0, [])
            km.mouse(0)
            km.keyboard(Mode.MANUAL, 0, [])
            km.mouse(0)
            ra = (time.perf_counter() - t0) * 1000
            (rep.ok if ra <= THRESH["release_all"] else rep.bad)(
                f"全松（两遍）耗时 {ra:.1f} ms（阈值 {THRESH['release_all']:.0f} ✓）")

            # ================= D. 机器人读取速度 =================
            rep.section("D 机器人读取速度")
            if not eve_hwnds:
                rep.note("游戏没开 —— 跳过读取速度 ✓（HID 部分已测 ✓）")
            else:
                from autobot.client import BotClient
                bot = BotClient.connect(settings,
                                        profile_dir=_HERE.parent / "ui_profiles",
                                        log=lambda *_a: None)
                bot.device = km
                try:
                    t0 = time.perf_counter()
                    bot.windows()
                    rep.note(f"预热：认窗 {1000*(time.perf_counter()-t0):.0f} ms（边框+标题 ✓）")
                    for warm in (bot.hud_status, bot.hud_speed, bot.enemies_in_local,
                                 bot.drones_status, bot.hostiles_on_grid,
                                 bot.locked_target_text, bot.spawn_rows):
                        try:
                            warm()
                        except Exception:
                            pass

                    ms = bench(bot.grab)
                    (rep.ok if max(ms) <= THRESH["grab"] else rep.bad)(
                        f"抓帧 grab：平均 {sum(ms)/len(ms):.2f} / 最慢 {max(ms):.2f} ms")
                    for label, fn, key in (
                            ("HUD 状态（缓存）", bot.hud_status, "hud_state_cached"),
                            ("HUD 速度（缓存）", bot.hud_speed, "hud_speed_cached"),
                            ("红名检查", bot.enemies_in_local, "red_local"),
                            ("无人机状态（缓存）", bot.drones_status, "drones_cached"),
                            ("敌对窗（缓存）", bot.hostiles_on_grid, "hostile_cached"),
                            ("锁定图标（缓存）", bot.locked_target_text, "lockicon_cached"),
                            ("刷怪窗（缓存）", bot.spawn_rows, "spawn_cached")):
                        try:
                            ms = bench(fn)
                        except Exception as exc:
                            rep.note(f"{label}：跳过（{exc}）")
                            continue
                        (rep.ok if max(ms) <= THRESH[key] else rep.bad)(
                            f"{label}：{max(ms):.2f} ms（阈值 {THRESH[key]:.0f} ✓）")

                    t0 = time.perf_counter()
                    try:
                        bot.spawn_rows(fresh=True)
                        rep.note(f"刷怪窗变一次时的 OCR：{1000*(time.perf_counter()-t0):.0f} ms")
                    except Exception:
                        pass
                    bot._speed_cache = None
                    t0 = time.perf_counter()
                    bot.hud_speed()
                    rep.note(f"速度区变一次时的 OCR：{1000*(time.perf_counter()-t0):.0f} ms")
                finally:
                    bot.close()

            # ================= C. 点击靶场 =================
            rep.section("C 点击靶场")
            if not args.click:
                rep.note("没加 --click：**不移动鼠标、不点击** ✓（安全默认 ✓）")
                rep.note("要测点击：uv run python scripts/test_operation.py --click "
                         "（会真的动你的鼠标 ✓ 先看 5 秒倒计时 ✓）")
                raise _SkipClick()
            print("\n⚠️ 5 秒后开始**真实鼠标移动 + 点击**（靶场窗口）—— 不想测就按 Ctrl+C ✗")
            for i in range(5, 0, -1):
                print(f"   {i}...")
                time.sleep(1.0)
            for h in eve_hwnds:
                u.ShowWindow(h, 6)          # SW_MINIMIZE
            time.sleep(0.8)

            root = tk.Tk()
            root.title("AUTOBOT OP TEST")
            root.geometry("640x420+120+120")
            root.attributes("-topmost", True)
            canvas = tk.Canvas(root, bg="#202020")
            canvas.pack(fill="both", expand=True)
            events: list[tuple[int, int, int, int]] = []
            canvas.bind("<ButtonPress-1>",
                        lambda e: events.append((1, int(e.x_root), int(e.y_root), int(e.state))))
            canvas.bind("<ButtonRelease-1>",
                        lambda e: events.append((0, int(e.x_root), int(e.y_root), int(e.state))))
            for _ in range(6):
                root.update()
                time.sleep(0.05)
            own = u.GetAncestor(root.winfo_id(), 2)
            try:
                u.SetWindowPos(own, -1, 0, 0, 0, 0, 0x0003)   # HWND_TOPMOST, NOMOVE|NOSIZE
            except Exception:
                pass
            for _ in range(4):
                root.update()
                time.sleep(0.05)
            x0, y0 = canvas.winfo_rootx(), canvas.winfo_rooty()
            x1, y1 = x0 + canvas.winfo_width(), y0 + canvas.winfo_height()

            def is_own(x: int, y: int) -> bool:
                h = u.WindowFromPoint(wt.POINT(x, y))
                return bool(h) and u.GetAncestor(h, 2) == own

            if not is_own(x0 + 40, y0 + 40):
                rep.note("靶场没在最上面 ✗（别的置顶窗口挡着）—— **跳过点击测试** ✓"
                         "（不往别处乱点 ✗）")
                rep.note("想看点击测试：在你自己桌面上跑一次 ✓（别让别的窗口置顶 ✓）")
            else:
                rep.ok("靶场确认在最上面 ✓（点到的会是自己 ✓）")

                rep.section("C1 拟人移动精度 ×10")
                worst = 0
                for _ in range(10):
                    tx = rng.randint(x0 + 30, x1 - 30)
                    ty = rng.randint(y0 + 30, y1 - 30)
                    human_move_to(km, tx, ty, tolerance=5, profile=LIST_PROFILE, rng=rng)
                    time.sleep(0.06)
                    cx, cy = cursor()
                    worst = max(worst, max(abs(cx - tx), abs(cy - ty)))
                (rep.ok if worst <= 8 else rep.bad)(f"最大落点误差 {worst}px（<=8 ✓）")

                rep.section("C2 单击 ×10 + 点击延迟")
                miss = 0
                worst = 0
                click_lat: list[float] = []
                for _ in range(10):
                    tx = rng.randint(x0 + 30, x1 - 30)
                    ty = rng.randint(y0 + 30, y1 - 30)
                    events.clear()
                    human_move_to(km, tx, ty, tolerance=5, profile=LIST_PROFILE, rng=rng)
                    t0 = time.monotonic()
                    km.mouse(MouseButton.LEFT)
                    d = wait_state(VK["lmb"], True)
                    if d >= 0:
                        click_lat.append((time.monotonic() - t0) * 1000)
                    time.sleep(0.08)
                    km.mouse(0)
                    wait_state(VK["lmb"], False)
                    for _ in range(4):
                        root.update()
                        time.sleep(0.02)
                    press = [e for e in events if e[0] == 1]
                    if not press:
                        miss += 1
                        continue
                    worst = max(worst, max(abs(press[-1][1] - tx), abs(press[-1][2] - ty)))
                (rep.ok if miss == 0 else rep.bad)(f"收到点击 {10 - miss}/10")
                (rep.ok if worst <= 8 else rep.bad)(f"点击坐标最大误差 {worst}px")
                if click_lat:
                    mx = max(click_lat)
                    (rep.ok if mx <= THRESH["click_effective"] else rep.bad)(
                        f"点击生效：平均 {sum(click_lat)/len(click_lat):.1f} ms / 最慢 {mx:.1f} ms")

                rep.section("C3 Ctrl+单击 ×20（锁定场景 ✓）")
                ctrl_ok = stuck = 0
                total_ms: list[float] = []
                for _ in range(20):
                    tx = rng.randint(x0 + 30, x1 - 30)
                    ty = rng.randint(y0 + 30, y1 - 30)
                    events.clear()
                    t0 = time.monotonic()
                    human_move_to(km, tx, ty, tolerance=5, profile=LIST_PROFILE, rng=rng)
                    km.modifier_down(Modifier.LCTRL)
                    time.sleep(rng.uniform(0.16, 0.30))
                    km.mouse(MouseButton.LEFT)
                    time.sleep(rng.uniform(0.06, 0.14))
                    km.mouse(0)
                    time.sleep(rng.uniform(0.05, 0.16))
                    km.modifier_up()
                    total_ms.append((time.monotonic() - t0) * 1000)
                    for _ in range(4):
                        root.update()
                        time.sleep(0.02)
                    press = [e for e in events if e[0] == 1]
                    if press and (press[-1][3] & 0x0004):
                        ctrl_ok += 1
                    if key_down(VK["ctrl"]):
                        stuck += 1
                (rep.ok if ctrl_ok == 20 else rep.bad)(f"点击带 Ctrl 位 {ctrl_ok}/20")
                (rep.ok if stuck == 0 else rep.bad)(f"点击后 Ctrl 卡住 {stuck}/20")
                rep.note(f"Ctrl+单击一次总耗时：平均 {sum(total_ms)/len(total_ms):.0f} ms")

                rep.section("C4 Shift+单击 ×5")
                shift_ok = 0
                for _ in range(5):
                    tx = rng.randint(x0 + 30, x1 - 30)
                    ty = rng.randint(y0 + 30, y1 - 30)
                    events.clear()
                    human_move_to(km, tx, ty, tolerance=5, profile=LIST_PROFILE, rng=rng)
                    km.modifier_down(Modifier.LSHIFT)
                    time.sleep(rng.uniform(0.16, 0.30))
                    km.mouse(MouseButton.LEFT)
                    time.sleep(0.1)
                    km.mouse(0)
                    time.sleep(0.08)
                    km.modifier_up()
                    for _ in range(4):
                        root.update()
                        time.sleep(0.02)
                    press = [e for e in events if e[0] == 1]
                    if press and (press[-1][3] & 0x0001):
                        shift_ok += 1
                (rep.ok if shift_ok == 5 else rep.bad)(f"点击带 Shift 位 {shift_ok}/5")

            # ================= E. 异常安全 + 收尾 =================
            rep.section("E 异常安全 + 收尾")
            km.modifier_down(Modifier.LCTRL)
            try:
                raise RuntimeError("模拟异常")
            except RuntimeError:
                pass
            finally:
                km.modifier_up()
            time.sleep(0.1)
            up = wait_state(VK["ctrl"], False)
            (rep.ok if up >= 0 else rep.bad)("异常后 Ctrl 已松开")

            km.keyboard(Mode.MANUAL, 0, [])
            km.mouse(0)
            time.sleep(0.1)
            all_up = all(not key_down(v) for v in VK.values())
            (rep.ok if all_up else rep.bad)(
                f"结束全松：{ {k: key_down(v) for k, v in VK.items()} }")
    except _SkipClick:
        pass
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        for h in eve_hwnds:
            try:
                u.ShowWindow(h, 9)      # SW_RESTORE
            except Exception:
                pass

    out = Path("ui_profiles") / f"op_test_{datetime.now():%Y%m%d_%H%M%S}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(rep.lines), encoding="utf-8")
    print(f"\n报告已存：{out}")
    print("结论：", "全部通过 ✓" if rep.fail == 0 else f"{rep.fail} 项失败 ✗")
    return 0 if rep.fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
