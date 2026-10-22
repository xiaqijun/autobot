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
             **每行都带 `[标签]`** ✓（面板按动作打：`[跑路] [跃迁] [打怪] …` ✓，
             机器人自己打的带 `[菜单] [落地] …` ✓，规范见 `docs/log.md` ✓）

规矩（和命令行客户端完全一致 ✓）
--------------------------------
* 不 import torch/onnxruntime ✓（认窗=边框+标题 ✓；OCR 在子进程里 —— autobot.client 管着 ✓）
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
from contextlib import contextmanager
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
from autobot.logfmt import ensure_tag, format_prefix  # noqa: E402
from autobot.winfind import CLASS_CN, CLASSES  # noqa: E402

TITLE = "EVE 机器人客户端"
FONT = ("Microsoft YaHei UI", 9)
LOG_FONT = ("Consolas", 9)
_RE_TS = re.compile(r"^\d{2}:\d{2}:\d{2}")

BUTTONS = (
    # 按钮文案, 方法名, 危险动作?, 日志标签 ✓
    # 标签全部来自 `autobot.logfmt.TAGS` ✓ —— 测试会盯住（`tests/test_logfmt.py` ✓）
    ("刷新状态（预检）", "action_preflight", False, "初始化"),
    ("读扫描器名单", "action_read_list", False, "扫描器"),
    ("看一眼本地", "action_local_once", False, "面板"),
    ("开防御装备 ⚠", "action_modules", True, "初始化"),
    ("放无人机 ⚠", "action_launch", True, "无人机"),
    ("收无人机 ⚠", "action_recall", True, "无人机"),
    ("跃迁到最近老巢 ⚠", "action_warp", True, "跃迁"),
    ("跑路（收机 + 安全点/友军建筑）⚠", "action_escape", True, "跑路"),
    ("环绕目标（残骸/怪）⚠", "action_orbit", True, "环绕"),
    ("跑一轮 rat（演练）", "action_rat_dry", False, "打怪"),
    ("跑一轮 rat（真做）⚠", "action_rat_real", True, "打怪"),
    ("连续刷（刷完自动下一个点）⚠", "action_rat_loop", True, "打怪"),
)
"""按钮 -> 标签对照 ✓（用户 2026-10-21 19:20："**面板中的日志也标准化**" ✓）

挂在这里而不是散在 `_build` 里，是为了**能被测试导入检查** ✓ ——
按钮文案改了、标签写错了，`tests/test_logfmt.py` 当场报 ✗。
"""

NO_CONFIRM = {"跃迁到最近老巢 ⚠"}
"""这些按钮**不弹确认框** ✓（用户 2026-10-21 22:5x："**把这个跳异常弹窗删了**" ✓）

只管"跳异常"这一颗 ✓ —— 它只是**把船开过去**（不动 Fighter、不进战斗 ✓），
每次点都弹一下纯属添乱 ✗；真会闯祸的那几颗（开装备 / 放收机 / 跑路 / 预警环绕 /
连续刷）**照样要确认** ✓（别一起删掉 ✗）。
"""


class _Tee:
    """把 print 出来的东西**同时**送去面板日志和原控制台 ✓"""

    def __init__(self, q: queue.Queue, orig):
        self.q = q
        self.orig = orig

    def write(self, s: str) -> int:
        if s.strip():
            # **兜底标签 `[输出]`** ✓ —— 走 stdout 的 print（脚本 / 告警框 ✓）
            # 不归面板也不归某个动作 ✓，单开一个标签才不冤枉 ✗
            self.q.put(("log", ensure_tag(s.rstrip(), "输出")))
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
        self._warm_ocr = None
        self._log_local = threading.local()
        """**每线程一份**日志标签栈 ✓ —— 动作在 worker 线程跑 ✓、监视线程同时在打日志 ✓，
        共用一份栈必然串标签 ✗（`BotClient.log_ctx` 是单线程的，面板不能照抄 ✗）"""
        self._switch_spec = str(getattr(settings, "切屏热键",
                                        "ctrl+shift+f9") or "").strip()
        """切屏热键写法 ✓（`_build` 里按钮要显示它 ✓ 所以先算好 ✓）"""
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
        # **先把 OCR 子进程起起来、再后台预热模型** ✓（2026-10-20）：
        # 冷启动时第一次 OCR 要 ~2.5 秒（模型加载 + onnxruntime 首次推理 ✗），
        # 热了以后只要 ~0.9 秒 ✓。起进程很快（几十毫秒 ✓），模型加载丢后台 ✓ ——
        # 等会儿 `_ensure_bot` 会把这个**同一个**客户端接给 bot ✓（不重复加载 ✗）。
        try:
            from autobot.client import make_ocr_client

            self._warm_ocr = make_ocr_client()
            self._warm_ocr.prewarm()
        except Exception as exc:
            self._warm_ocr = None
            self.post_log(f"（OCR 预热没起：{exc} —— 第一次读会慢一点 ✓）", tag="OCR")
        # **全局切屏热键** ✓（2026-10-20，照 EVE-O Preview 的做法 ✓）：
        # 按一下就把游戏切到前台 ✓ —— 自动化在跑、或者你切去看攻略了 ✓ 都用得上 ✓
        self._switchkey = None
        self._start_switchkey()
        if smoke:
            self.root.after(400, lambda: self._run("预检", self.action_preflight,
                                                   tag="初始化"))
            self.root.after(int(smoke * 1000), self._smoke_done)

    def _start_switchkey(self) -> None:
        """注册**全局切屏热键** ✓（`settings.切屏热键` ✓ 空 = 不要 ✓）

        做法和 EVE-O Preview 一样 ✓：``RegisterHotKey`` + ``WM_HOTKEY`` ✓
        （不用键盘钩子 ✓ 不要管理员 ✓）。按一下 -> 把 EVE 客户端切到前台 ✓。
        注册失败（组合键被占了）只打日志 ✓ 不崩 ✗。
        """
        spec = self._switch_spec
        if not spec:
            self.post_log("切屏热键没配（settings.切屏热键 空的）—— 只用面板上的按钮 ✓")
            return
        try:
            from autobot.switchkey import GlobalHotkey
            from autobot.window import activate_client

            def on_key() -> None:
                ok = activate_client()
                self.q.put(("log", f"⌨️ {spec} -> 切屏"
                                   + ("✓ 游戏到前台了 ✓" if ok else "失败 ✗（前台被别的程序占着？）")))

            hk = GlobalHotkey(spec, on_key)
            if hk.start():
                self._switchkey = hk
                self.post_log(f"切屏热键 {spec} 已注册 ✓（按一下就切回游戏 ✓）")
            else:
                self.post_log(f"切屏热键 {spec} 没注册上 ✗（可能被别的程序占了 —— "
                              f"换一个 `settings.切屏热键` ✓）")
        except Exception as exc:
            self.post_log(f"切屏热键没起（{exc}）—— 不影响别的功能 ✓")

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
        # 文案 / 危险动作 / **日志标签**都在模块级 `BUTTONS` 里 ✓（测试能查 ✓）
        for i, (label, meth, danger, tag) in enumerate(BUTTONS):
            fn = getattr(self, meth)
            b = tk.Button(bar, text=label, font=FONT,
                          command=lambda l=label, f=fn, d=danger, t=tag:
                          self._click(l, f, danger=d, tag=t))
            b.grid(row=i // 2, column=i % 2, sticky="ew", padx=3, pady=2)
            self._buttons.append(b)
        bar.columnconfigure(0, weight=1)
        bar.columnconfigure(1, weight=1)

        # ---- 开关行 ----
        row = tk.Frame(root, bg="#101418")
        row.pack(fill="x", **pad)
        # **切到游戏** ✓ —— 和全局热键一个动作 ✓（热键注册失败时这是兜底 ✓）
        self.switch_btn = tk.Button(
            row, font=FONT, command=self.action_switch,
            text=(f"切到游戏（{self._switch_spec}）✓" if self._switch_spec
                  else "切到游戏 ✓"))
        self.switch_btn.pack(side="left", padx=3)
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
        """（只从 UI 线程调 ✓）—— 自带时间戳的（客户端 say ✓）不重复加 ✓

        **兜底加 `[面板]`** ✓：大部分行在 `post_log` 里就带上了 ✓，
        但启动横幅 / 监视线程那几处是**直接调** `log_ui` 的 ✓ —— 统一在这里收口 ✓
        （已经带 `[` 的一律不动 ✓ —— 机器人说的 `[菜单]` 绝不改成 `[面板]` ✗）。
        """
        if not _RE_TS.match(text):
            text = f"{time.strftime('%H:%M:%S')}  {text}"
        text = ensure_tag(text)                      # 没标签 -> [面板] ✓（已带的不动 ✓）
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

    def _tags(self) -> list:
        """当前线程的标签栈 ✓（没有就现建 ✓）"""
        st = getattr(self._log_local, "tags", None)
        if st is None:
            st = []
            self._log_local.tags = st
        return st

    @contextmanager
    def log_ctx(self, tag: str):
        """面板自己的动作 -> 块里的日志自动挂 `[标签]` ✓（`BotClient.log_ctx` 的同款 ✓）

        **每线程一份栈** ✓：动作在 worker 线程跑 ✓，监视 / 看门狗在别的线程打日志 ✓ ——
        共用一份栈会串标签 ✗✗（这正是面板和 `BotClient` 最大的不同 ✓）。
        """
        st = self._tags()
        st.append(tag)
        try:
            yield
        finally:
            try:
                st.pop()
            except IndexError:
                pass

    def post_log(self, text: str, *, tag: str | None = None) -> None:
        """（工作线程用 —— 丢队列，UI 线程去写 ✓）

        **面板和机器人的每一行都带标签** ✓（用户 2026-10-21 19:20："面板中的日志也标准化" ✓）：

        * 已经有标签（`[菜单]` ✓ / `HH:MM:SS  [认窗] …` ✓）-> **原样放过** ✗ 不重复加
        * 在 `log_ctx` 块里 -> 自动带那个标签 ✓（`[跑路] ▶ 跑路（…）`）
        * `tag="跃迁"` 显式给 -> 用它 ✓
        * 都没有 -> `[面板]` ✓（真·面板级别的话：启动、按停、切窗口 ✓）

        机器人 `say()` 出来的行自带 `[标签]` ✓，走这里不会被套两层 ✗ ——
        这一点很关键：`[初始化][菜单] 候选 ✓` 会同时毁掉两层 grep ✓
        """
        tags = [tag] if tag else self._tags()
        for line in str(text).splitlines() or [""]:
            m = _RE_TS.match(line)
            body = (line[m.end():] if m else line).strip()   # `_RE_TS` 只匹配到秒 ✓
            if body.startswith("["):                 # 机器人已经标好了 ✓
                self.q.put(("log", line))
            elif tags:
                self.q.put(("log", format_prefix(tags) + body))
            else:
                self.q.put(("log", ensure_tag(line)))

    def _log_from_bot(self, text: str) -> None:
        """机器人的日志回调 ✓ —— 走 `post_log`，好蹭上当前动作的标签 ✓"""
        self.post_log(text)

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
                    # 带动作标签收尾 ✓（`[跑路] ⏹ 跑路（…） —— 完成` ✓）
                    title, dtag = payload if isinstance(payload, tuple) else (payload, "面板")
                    self.log_ui(ensure_tag(f"⏹ {title} —— 完成", dtag))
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
            self.post_log(f"❌ 连不上游戏（{exc}）", tag="认窗")
            # **自检模式不弹框** ✗ —— 模态框会把 mainloop 卡住，`--smoke` 就永远退不出来 ✓
            # （2026-10-21 实测：游戏关着跑自检，窗口就杵在那儿 ✗）
            if not self.smoke:
                messagebox.showerror(TITLE, f"连不上游戏：\n{exc}\n\n（游戏开了吗？）")
            return False
        # 把启动时预热好的 OCR 接过来 ✓（省掉第一次那 1~2 秒模型加载 ✓）
        # 预热还没跑完也不要紧 ✓：`OcrClient.read` 会先等它 ✓（在**工作线程**里等 ✓，
        # 不卡界面 ✓）—— 所以这里不用 join ✗（join 会把面板冻住 ✗）。
        if self._warm_ocr is not None and self.bot._ocr is None:
            self.bot._ocr = self._warm_ocr
            self.post_log("OCR 客户端：用启动时预热好的那个 ✓", tag="OCR")
        self.bot.should_stop = self.stop_event.is_set     # 「停」按钮的钩子 ✓
        self.post_log("已连上游戏 ✓", tag="认窗")
        # **看门狗** ✓（OCR worker 挂了 30 秒内自动修好 ✓ 见 _watchdog_loop ✓）
        if getattr(self, "_watchdog", None) is None:
            self._watchdog = threading.Thread(target=self._watchdog_loop,
                                              daemon=True)
            self._watchdog.start()
            self.post_log("看门狗：已启动 ✓（每 30 秒探一次 OCR worker ✓）", tag="看门狗")
        return True

    def _click(self, label: str, fn, *, danger: bool, tag: str = "面板") -> None:
        if self.busy:
            self.post_log("⚠️ 还有任务在跑 —— 等它完，或者按「停」✗", tag=tag)
            return
        if danger and label not in NO_CONFIRM and self.confirm_var.get():
            if not messagebox.askyesno(
                    TITLE, f"{label}\n\n这是**真做**：会真的动键鼠 ✗\n\n确定吗？"):
                self.post_log(f"你取消了：{label}", tag=tag)
                return
        self._run(label, fn, tag=tag)

    def _run(self, title: str, fn, *, tag: str = "面板") -> None:
        if not self._ensure_bot():
            return
        self.stop_event.clear()
        self.busy = True
        self._set_busy_ui(True)
        self.post_log(f"▶ {title}", tag=tag)

        def work() -> None:
            with self.lock:
                # 整块都在 `[标签]` 下 ✓ —— 动作里所有 `post_log` 自动带前缀 ✓
                with self.log_ctx(tag):
                    try:
                        fn()
                    except Exception as exc:
                        self.post_log(f"❌ {title}：{type(exc).__name__}: {exc}")
                        self.post_log(traceback.format_exc(limit=3))
                    finally:
                        self.q.put(("done", (title, tag)))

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
        # **菜单预热** ✓（用户 2026-10-22 17:4x："逃跑跃迁识别速度" ✓）——
        # 右键一行、把菜单文字学成模板（**一个菜单项都不点** ✗），
        # 之后跑路里的 朝向 / 跃迁至0m 就是 glyph 快路 ~0.3 秒 ✓
        # （原来"第一次见"要 OCR 4~13 秒 ✗）。
        try:
            self.post_log("菜单预热：学一遍右键菜单（只读字，不点任何项）✓", tag="菜单")
            self.bot.warm_menu_cache()
        except Exception as exc:
            self.post_log(f"⚠️ 菜单预热失败（{exc}）—— 不影响跑 ✓", tag="菜单")
        # **稳定性看板** ✓（用户 2026-10-21："需要极高的稳定性" ✓）——
        # 每个动作的成功率打在预检里 ✓ 一眼看出有没有在退化 ✓
        try:
            self.post_log(f"稳定性：{self.bot.health_line()}")
        except Exception:
            pass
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
            self.post_log(f"⚠️ 刷新装备状态失败（{exc}）", tag="初始化")
            return
        self.q.put(("modules", st))

    def action_switch(self) -> None:
        """**切到游戏** ✓ —— 和全局热键一个动作 ✓（不碰键鼠 ✓ 只切窗口 ✓）

        热键注册失败（组合被占）时这个是兜底 ✓；面板没连游戏也能用 ✓
        （它自己现场找 EVE 窗口 ✓）。
        """
        from autobot.window import activate_client

        self.post_log(f"⌨️ 切到游戏（{self._switch_spec or '按钮'}）…")
        ok = activate_client()
        self.post_log("   ✓ 游戏到前台了 ✓" if ok
                      else "   ✗ 没拿到前台（最小化了？被别的程序占着？）")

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
                                  no_friendly=False,
                                  no_resume=False,      # 现场已经在刷 -> **接着刷** ✓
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

    def action_rat_loop(self) -> None:
        """**整个流程** ✓：刷完一个点 -> 收机 -> 自动挑下一个点 -> 跃迁 -> 打…一直转 ✓

        用户（2026-10-20）："接下来做整个流程吧" ✓ ——
        「跑一轮」只跑**一个点**就停 ✗（刷完就杵在那儿 ✓），
        这一颗按钮走 :meth:`RatFlow.run` 的主循环 ✓（``cycles=0`` = 一直转 ✓）。
        要停就按「停」✗ —— ``bot.should_stop`` 会在下一个检查点退出 ✓
        （正在按键/读屏的那一下不打断 ✓ 最多几十秒 ✓）。
        """
        flow = FLOWS["rat"]
        args = self._rat_args()
        args.cycles = 0                  # 一直转 ✓（刷完自动下一个点 ✓）
        flow.fill_defaults(self.bot, args)
        out = flow.run(self.bot, args)
        self.post_log(f"连续刷结束：{out} ✓")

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

    def _watchdog_loop(self) -> None:
        """**OCR 心跳看门狗** ✓ —— 每 30 秒探一次 worker，挂了当场重启 ✓

        用户（2026-10-21）："需要**极高的稳定性**" ✓ ——
        worker 偶发会挂（实测踩过 ✓），以前要等**下一次读**才发现 ✗、
        还要白等一个超时 ✗；现在 30 秒内就修好 ✓，界面上会记一行 ✓。
        """
        while not self.stop_event.is_set():
            time.sleep(30.0)
            bot = self.bot
            if bot is None:
                continue
            with self.log_ctx("看门狗"):          # 这一线程说的话都归看门狗 ✓
                try:
                    alive = bot.ocr.ping()
                except Exception as exc:
                    self.post_log(f"⚠️ OCR 心跳异常（{exc}）—— 已尝试重启 ✓")
                    continue
                if not alive:
                    self.post_log("⚠️ OCR worker 挂了 —— **已自动重启** ✓ "
                                  "（下一次读会用新进程 ✓）")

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
        if self._switchkey is not None:          # 注销全局热键 ✓（不留尾巴 ✓）
            try:
                self._switchkey.stop()
            except Exception:
                pass
            self._switchkey = None
        # 等手上的动作做完 ✗ —— 2026-10-20 用户反馈"alt 没松开" ✓：
        # 后台线程可能正卡在"按下 -> 松开"之间 ✗，这时直接 close 会先松、
        # 线程随后又按下 ✗ -> 进程一退，修饰键就留在设备上了 ✗。
        deadline = time.time() + 3.0
        while self.busy and time.time() < deadline:
            time.sleep(0.1)
        try:
            if self.bot is not None:
                self.bot.close()          # 顺手把 OCR 子进程也送走 ✓（内含 3 遍全松 ✓）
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
