"""图形客户端（面板）—— 按钮 + 状态，**手动测试用** ✓

    uv run python scripts/gui.py

面板上有什么
------------
    状态区   窗口(7类) / 扫描器与目标 / 装备(峰值绿+开关) / 本地红名
    按钮区   **只读按钮**（预检、读名单、看本地）随便点 ✓
             **⚠ 动作按钮**（开装备、放/收无人机、跃迁、跑路）真动键鼠 —— 默认要确认 ✓
             **流程按钮**（跑一轮 rat：演练 / 真做）
             **本地监视**开关（每 1 秒看一眼，有红名就报警 ✓）
    日志区   什么都会打在这儿（包了 stdout ✓ —— 连按键脚本的 "✓ alt+f1" 都看得到 ✓）

规矩（和命令行客户端完全一致 ✓）
--------------------------------
* 不 import torch/onnxruntime ✓（YOLO/OCR 都在子进程里 —— autobot.client 管着 ✓）
* 抓帧只读屏、**不抢焦点** ✓；按键/点击才自动置顶 ✓
* **同一时间只跑一个任务** ✓（HID 只有一台 —— 两个任务同时动会互相插队 ✗）
* 面板默认**置顶**，但动手时游戏会临时压上来（置顶后自动还原 ✓）
* 和命令行（bot.py / farm_loop.py）**别同时开** ✗ —— 两边会抢 HID 设备 ✓
"""

from __future__ import annotations

import argparse
import queue
import re
import sys
import threading
import time
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import messagebox
from tkinter.scrolledtext import ScrolledText

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import settings  # noqa: E402

from autobot.client import BotClient  # noqa: E402
from autobot.flows import FLOWS  # noqa: E402
from autobot.window_detect import CLASS_CN, CLASSES  # noqa: E402

TITLE = "EVE 机器人客户端"
FONT = ("Microsoft YaHei UI", 9)
LOG_FONT = ("Consolas", 9)
_RE_TS = re.compile(r"^\d{2}:\d{2}:\d{2}")


class _Tee:
    """把 print 出来的东西**同时**送去面板日志和原控制台 ✓"""

    def __init__(self, q: queue.Queue, orig):
        self.q = q
        self.orig = orig

    def write(self, s: str) -> int:
        if s.strip():
            self.q.put(("log", s.rstrip()))
        if self.orig is not None:
            try:
                self.orig.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self) -> None:
        pass


class Panel:
    def __init__(self, root: tk.Tk, *, smoke: float = 0.0):
        self.root = root
        self.smoke = smoke
        self.bot: BotClient | None = None
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        """同一时间只有一件事能碰机器人 ✓（HID 只有一台 ✗）"""
        self.monitor_on = False
        self._had_red = False
        self._buttons: list[tk.Button] = []
        self._orig_stdout = sys.stdout
        self._logfile = None
        try:                                   # **落盘** ✓ —— 出问题时有账可查 ✓
            p = Path(__file__).resolve().parent.parent / "ui_profiles" / "yolo"
            p.mkdir(parents=True, exist_ok=True)
            self._logfile = open(p / "panel_log.txt", "a", encoding="utf-8")
            self._logfile.write(f"\n===== 面板启动 {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
            self._logfile.flush()
        except OSError:
            pass
        self._build()
        sys.stdout = _Tee(self.q, self._orig_stdout)
        self.root.after(80, self._pump)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.log_ui(f"{TITLE} —— 先点「预检」看看状态 ✓")
        if smoke:
            self.root.after(400, lambda: self._run("预检", self.action_preflight))
            self.root.after(int(smoke * 1000), self._smoke_done)

    # ================= 界面 =================

    def _build(self) -> None:
        root = self.root
        root.title(TITLE)
        root.geometry("640x820+40+30")
        root.attributes("-topmost", True)
        root.configure(bg="#101418")

        pad = {"padx": 6, "pady": 3}

        # ---- 状态区 ----
        box = tk.LabelFrame(root, text=" 状态 ", font=FONT, fg="#7CFC9A",
                            bg="#101418", labelanchor="nw")
        box.pack(fill="x", **pad)
        box.columnconfigure(1, weight=1)
        self.var_windows = tk.StringVar(value="（没预检过）")
        self.var_scanner = tk.StringVar(value="—")
        self.var_target = tk.StringVar(value="—")
        self.var_modules = tk.StringVar(value="—")
        self.var_local = tk.StringVar(value="（没看过）")
        for row, (name, var) in enumerate([
            ("窗口", self.var_windows), ("扫描器", self.var_scanner),
            ("目标", self.var_target), ("装备", self.var_modules),
            ("本地", self.var_local),
        ]):
            tk.Label(box, text=name, font=FONT, fg="#9AB0C0", bg="#101418",
                     width=6, anchor="ne").grid(row=row, column=0, sticky="ne", padx=(6, 4))
            tk.Label(box, textvariable=var, font=FONT, fg="#E8F0F8", bg="#101418",
                     anchor="w", justify="left", wraplength=520).grid(
                row=row, column=1, sticky="w", padx=(0, 8))

        # ---- 按钮区 ----
        bar = tk.Frame(root, bg="#101418")
        bar.pack(fill="x", **pad)
        specs = [
            ("刷新状态（预检）", self.action_preflight, False),
            ("读扫描器名单", self.action_read_list, False),
            ("看一眼本地", self.action_local_once, False),
            ("开防御装备 ⚠", self.action_modules, True),
            ("放无人机 ⚠", self.action_launch, True),
            ("收无人机 ⚠", self.action_recall, True),
            ("跃迁到最近老巢 ⚠", self.action_warp, True),
            ("跑路（收机 + 安全点/友军建筑）⚠", self.action_escape, True),
            ("环绕目标（残骸/怪）⚠", self.action_orbit, True),
            ("跑一轮 rat（演练）", self.action_rat_dry, False),
            ("跑一轮 rat（真做）⚠", self.action_rat_real, True),
        ]
        for i, (label, fn, danger) in enumerate(specs):
            b = tk.Button(bar, text=label, font=FONT,
                          command=lambda l=label, f=fn, d=danger: self._click(l, f, danger=d))
            b.grid(row=i // 2, column=i % 2, sticky="ew", padx=3, pady=2)
            self._buttons.append(b)
        bar.columnconfigure(0, weight=1)
        bar.columnconfigure(1, weight=1)

        # ---- 开关行 ----
        row = tk.Frame(root, bg="#101418")
        row.pack(fill="x", **pad)
        self.monitor_btn = tk.Button(row, text="开始盯本地（每 1 秒）", font=FONT,
                                     command=self.toggle_monitor)
        self.monitor_btn.pack(side="left", padx=3)
        self.confirm_var = tk.BooleanVar(value=True)
        tk.Checkbutton(row, text="危险动作要确认", variable=self.confirm_var,
                       font=FONT, fg="#E8F0F8", bg="#101418",
                       selectcolor="#101418", activebackground="#101418",
                       activeforeground="#E8F0F8").pack(side="left", padx=8)
        self.topmost_var = tk.BooleanVar(value=True)
        tk.Checkbutton(row, text="面板置顶", variable=self.topmost_var,
                       command=lambda: self.root.attributes("-topmost", self.topmost_var.get()),
                       font=FONT, fg="#E8F0F8", bg="#101418",
                       selectcolor="#101418", activebackground="#101418",
                       activeforeground="#E8F0F8").pack(side="left", padx=8)
        self.stop_btn = tk.Button(row, text="停 ✗", font=FONT, fg="#FF8080",
                                  command=self.stop_all)
        self.stop_btn.pack(side="right", padx=3)

        # ---- 状态条 ----
        self.var_state = tk.StringVar(value="空闲 ✓")
        tk.Label(root, textvariable=self.var_state, font=FONT, fg="#FFD080",
                 bg="#101418", anchor="w").pack(fill="x", padx=8)

        # ---- 日志 ----
        box2 = tk.LabelFrame(root, text=" 日志 ", font=FONT, fg="#7CFC9A",
                             bg="#101418", labelanchor="nw")
        box2.pack(fill="both", expand=True, **pad)
        self.log = ScrolledText(box2, font=LOG_FONT, bg="#0A0D10", fg="#D8E8F0",
                                insertbackground="#D8E8F0", state="disabled",
                                wrap="none")
        self.log.pack(fill="both", expand=True, padx=4, pady=4)

    # ================= 日志 / 状态条 =================

    def log_ui(self, text: str) -> None:
        """（只从 UI 线程调 ✓）—— 自带时间戳的（客户端 say ✓）不重复加 ✓"""
        if not _RE_TS.match(text):
            text = f"{time.strftime('%H:%M:%S')}  {text}"
        if self._logfile is not None:                # 落盘（出问题时有账可查 ✓）
            try:
                self._logfile.write(f"{text}\n")
                self._logfile.flush()
            except OSError:
                pass
        self.log.configure(state="normal")
        self.log.insert("end", f"{text}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def post_log(self, text: str) -> None:
        """（工作线程用 —— 丢队列，UI 线程去写 ✓）"""
        self.q.put(("log", text))

    def _log_from_bot(self, text: str) -> None:
        self.q.put(("log", text))

    def _set_busy_ui(self, busy: bool) -> None:
        for b in self._buttons:
            b.configure(state="disabled" if busy else "normal")
        self.var_state.set("跑着呢…（要停就按「停」✗）" if busy else "空闲 ✓")

    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.log_ui(payload)
                elif kind == "status":
                    self._show_status(payload)
                elif kind == "local":
                    self._show_local(payload)
                elif kind == "modules":
                    self._show_modules(payload)
                elif kind == "done":
                    self.busy = False
                    self._set_busy_ui(False)
                    self.log_ui(f"⏹ {payload} —— 完成")
        except queue.Empty:
            pass
        except tk.TclError:
            return                      # 窗口已经关了 ✓
        try:
            self.root.after(80, self._pump)
        except tk.TclError:
            pass

    def _show_status(self, res: dict) -> None:
        wins = res.get("windows") or {}
        got = [CLASS_CN.get(c, c) for c in CLASSES if c in wins]
        miss = [CLASS_CN.get(c, c) for c in CLASSES if c not in wins]
        self.var_windows.set(f"{len(got)}/{len(CLASSES)}：" + "、".join(got)
                             + (f"    ✗ {'、'.join(miss)}" if miss else ""))
        rows = res.get("rows") or []
        keepers = res.get("keepers") or []
        self.var_scanner.set(f"{len(rows)} 条 / 要刷的 {len(keepers)} 个")
        if keepers:
            k = keepers[0]
            self.var_target.set(f"★ {k['距离']}  {k['ID']}  {k['名字']}")
        else:
            self.var_target.set("（没有废弃的古斯塔斯老巢 ✗）")
        self._show_modules(res.get("modules") or [])

    def _show_modules(self, st: list) -> None:
        self.var_modules.set("   ".join(
            f"{i + 1}.{d['key']} {'开着' if d['on'] else '关着'}"
            f"(峰值{d['peak']}/波动{d['spread']})"
            for i, d in enumerate(st)) or "—")

    def _show_local(self, rows: list) -> None:
        if rows:
            total = sum(b - a + 1 for a, b, _ in rows)
            self.var_local.set(f"⚠️ 红名！{len(rows)} 段（{total} 行）  "
                               f"{time.strftime('%H:%M:%S')}")
            if not self._had_red:
                self.log_ui(f"⚠️ 本地出现红名！{len(rows)} 段红色")
                self.root.bell()
            self._had_red = True
        else:
            self.var_local.set(f"干净 ✓  {time.strftime('%H:%M:%S')}")
            if self._had_red:
                self.log_ui("红名没了 —— 重新武装 ✓")
            self._had_red = False

    # ================= 任务调度 =================

    def _ensure_bot(self) -> bool:
        if self.bot is not None:
            return True
        try:
            self.bot = BotClient.connect(settings, log=self._log_from_bot)
        except Exception as exc:
            self.post_log(f"❌ 连不上游戏（{exc}）")
            messagebox.showerror(TITLE, f"连不上游戏：\n{exc}\n\n（游戏开了吗？）")
            return False
        self.bot.should_stop = self.stop_event.is_set     # 「停」按钮的钩子 ✓
        self.post_log("已连上游戏 ✓")
        return True

    def _click(self, label: str, fn, *, danger: bool) -> None:
        if self.busy:
            self.post_log("⚠️ 还有任务在跑 —— 等它完，或者按「停」✗")
            return
        if danger and self.confirm_var.get():
            if not messagebox.askyesno(
                    TITLE, f"{label}\n\n这是**真做**：会真的动键鼠 ✗\n\n确定吗？"):
                self.post_log(f"你取消了：{label}")
                return
        self._run(label, fn)

    def _run(self, title: str, fn) -> None:
        if not self._ensure_bot():
            return
        self.stop_event.clear()
        self.busy = True
        self._set_busy_ui(True)
        self.post_log(f"▶ {title}")

        def work() -> None:
            with self.lock:
                try:
                    fn()
                except Exception as exc:
                    self.post_log(f"❌ {title}：{type(exc).__name__}: {exc}")
                    self.post_log(traceback.format_exc(limit=3))
                finally:
                    self.q.put(("done", title))

        threading.Thread(target=work, daemon=True).start()

    def stop_all(self) -> None:
        if self.stop_event.is_set():
            return                       # 连按「停」不刷屏 ✓（实测连点会刷满日志 ✗）
        self.stop_event.set()
        if self.monitor_on:
            self.monitor_on = False
            self.monitor_btn.config(text="开始盯本地（每 1 秒）")
            self.post_log("本地监视：停 ✓")
        if self.busy:
            self.post_log("✗ 已请求停止 —— **等当前这一步走完**就退 ✓"
                          "（按了键或正在读屏那一下不可打断 ✗，最多几十秒 ✓）")
        else:
            self.post_log("✗ 已请求停止（当前没有任务在跑 ✓）")

    # ================= 各个动作（都跑在工作线程里 ✓）=================

    def action_preflight(self) -> None:
        res = self.bot.preflight()
        self.q.put(("status", res))
        try:                       # 顺手把「本地」也刷新 ✓（不再停在旧值上 ✗）
            self.q.put(("local", self.bot.enemies_in_local()))
        except Exception as exc:
            self.post_log(f"⚠️ 顺手读本地失败（{exc}）")

    def action_read_list(self) -> None:
        rows = self.bot.read_anomalies()
        keepers = [r for r in rows if r["keep"]]
        self.post_log(f"读到 {len(rows)} 条，要刷的 {len(keepers)} 个：")
        for r in rows:
            mark = "★" if r["keep"] else " "
            self.post_log(f"  {mark} {r['距离']:<10} {r['ID']:<8} {r['名字']}")

    def action_local_once(self) -> None:
        rows = self.bot.enemies_in_local()
        self.q.put(("local", rows))

    def _refresh_modules(self) -> None:
        """动过装备之后重新读一遍状态（免得面板停在旧值上 ✓ ~4 秒）"""
        try:
            st = self.bot.module_status()
        except Exception as exc:
            self.post_log(f"⚠️ 刷新装备状态失败（{exc}）")
            return
        self.q.put(("modules", st))

    def action_modules(self) -> None:
        keys = list(getattr(settings, "防御装备", ["alt+f1", "alt+f2"]))
        self.bot.ensure_modules(keys, what="防御装备")
        self._refresh_modules()          # 按完马上刷新显示 ✓

    def action_launch(self) -> None:
        self.bot.launch_drones()

    def action_recall(self) -> None:
        self.bot.recall_drones()

    def action_orbit(self) -> None:
        ok = self.bot.orbit_first()
        self.post_log("环绕指令已发 ✓" if ok else "环绕没成 ✗（看上面的原因）")

    def action_warp(self) -> None:
        target = self.bot.pick_anomaly()
        if not target:
            self.post_log("没有目标 —— 不跳 ✓")
            return
        ok = self.bot.warp_to_anomaly(target)
        if ok:
            self.post_log("✅ 跃迁指令已发 —— 别忘了「开防御装备」⚠")
        else:
            self.post_log("❌ 没点到「跃迁至…」项 —— 没跳 ✓")
        self._refresh_modules()

    def action_escape(self) -> None:
        ok = self.bot.escape(no_escape=False)
        self.post_log("✅ 跑路指令已发 ✓" if ok else "⚠️ 跑路没完全成功 —— 手动看一眼")

    def _rat_args(self):
        return argparse.Namespace(travel=None, farm=None, cycles=1,
                                  no_escape=False, no_attack=False,
                                  dry_run=False, yes=True)

    def action_rat_dry(self) -> None:
        flow = FLOWS["rat"]
        args = self._rat_args()
        flow.fill_defaults(self.bot, args)
        flow.dry_run(self.bot, args)

    def action_rat_real(self) -> None:
        flow = FLOWS["rat"]
        args = self._rat_args()
        flow.fill_defaults(self.bot, args)
        out = flow.cycle(self.bot, args)
        self.post_log(f"这一轮结果：{out}")

    # ================= 本地监视（只读 ✓ 不抢焦点 ✓）=================

    def toggle_monitor(self) -> None:
        if self.monitor_on:
            self.monitor_on = False
            self.monitor_btn.config(text="开始盯本地（每 1 秒）")
            self.post_log("本地监视：停 ✓")
            return
        if not self._ensure_bot():
            return
        self.monitor_on = True
        self.monitor_btn.config(text="停止盯本地")
        self.post_log("本地监视：开始 ✓（红名就报警 ✓ 不动键鼠 ✓）")
        threading.Thread(target=self._monitor_loop, daemon=True).start()

    def _monitor_loop(self) -> None:
        interval = float(getattr(settings, "红名检查间隔", 5.0))
        while self.monitor_on:
            if self.busy or not self.lock.acquire(blocking=False):
                time.sleep(0.5)
                continue
            try:
                rows = self.bot.enemies_in_local() if self.bot else []
            except Exception as exc:
                self.post_log(f"⚠️ 看本地失败（{exc}）")
                rows = []
            finally:
                self.lock.release()
            self.q.put(("local", rows))
            time.sleep(interval)

    # ================= 收尾 =================

    def _smoke_done(self) -> None:
        """（自检用）到点自己关 ✓"""
        out = self._orig_stdout
        print("[smoke] 窗口 :", self.var_windows.get(), file=out)
        print("[smoke] 扫描器:", self.var_scanner.get(), file=out)
        print("[smoke] 目标 :", self.var_target.get(), file=out)
        print("[smoke] 装备 :", self.var_modules.get(), file=out)
        print("[smoke] 本地 :", self.var_local.get(), file=out)
        lines = self.log.get("1.0", "end").strip().splitlines()
        print("[smoke] 日志尾 8 行：", file=out)
        for line in lines[-8:]:
            print("    ", line, file=out)
        self._on_close()

    def _on_close(self) -> None:
        self.monitor_on = False
        self.stop_event.set()
        sys.stdout = self._orig_stdout
        try:
            if self.bot is not None:
                self.bot.close()          # 顺手把 OCR 子进程也送走 ✓
        except Exception:
            pass
        try:
            if self._logfile is not None:
                self._logfile.write("===== 面板关闭 =====\n")
                self._logfile.close()
                self._logfile = None
        except OSError:
            pass
        self.root.destroy()


def main() -> int:
    ap = argparse.ArgumentParser(description="图形客户端（按钮 + 状态，手动测试用）")
    ap.add_argument("--smoke", type=float, default=0.0,
                    help="自检模式：启动后自动预检，N 秒后自己关（默认不用 ✓）")
    args = ap.parse_args()

    root = tk.Tk()
    Panel(root, smoke=args.smoke)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
