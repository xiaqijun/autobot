"""客户端 —— **一个游戏会话的全部基础能力**都挂在这上面 ✓

    from autobot.client import BotClient

    with BotClient.connect(settings) as bot:      # settings = scripts/settings.py ✓
        target = bot.pick_anomaly()               # OCR 读扫描器，挑最近的 ✓（不动键鼠 ✓）
        bot.warp_to_anomaly(target)               # 点行 + 右键 + 跃迁至 0 m 内 ✓
        bot.ensure_modules(settings.防御装备)       # 先看状态再按 ✓
        bot.watch(45, what="落地")                 # 等 45 秒，期间盯本地 ✓

分工
----
    autobot.client      **会话与能力**：窗口、画面、OCR、键鼠、监视、报警 ✓
    autobot.flows.*     **流程**：怎么按顺序用这些能力（刷怪 / 以后别的 ✓）

三条硬约束都封在客户端里（流程代码不用管 ✓）
--------------------------------------------
1 **HID 只有一台** —— 所有输入都从这里发 ✓（一个进程调度全部 ✓）
2 **OCR 走常驻子进程**（:class:`autobot.ocr.OcrClient` ✓），抓帧留在本进程 ✓。
   （认窗 = **边框+标题**（:mod:`autobot.winfind` ✓）—— 不再需要 torch/YOLO ✓）
3 **抓屏能穿透遮挡、鼠标不能** ✗ ——
   观察（:meth:`BotClient.grab` / 各种 read_*）**不抢焦点** ✓；
   动手（:meth:`BotClient.press` 等）自动 ``focus()``（置顶 + 激活）包住 ✓
"""

from __future__ import annotations

import cv2
import json
import random
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import anomalies, hotkey, hud, ocr as ocr_mod, tint, winfind
from .actions import grab_frame
from .human import human_pause
from .jdkey import JDKeyDevice
from .screen_profile import PROFILE_VERSION, ScreenProfile, profile_path
from .roster import click_row, ctrl_click_row
from .scanner import ScanRow
from .vision import Matcher
from .window import find_eve_clients, input_focus, is_clickable, restore_window
from .window import ensure_foreground

def _drone_attacking(in_space: int, text: str, red: float, thresh: float) -> bool:
    """无人机在不在攻击 ✓（文字优先 ✓，红色标记兜底 ✓）

    实测窗文（2026-10-19 真打）::

        太空中的无人机（2/4）… 加达里海军金星*>空闲 加达里海军金星*>空闲

    -> ``空闲`` 出现 = 有无人机没在打 ✗（这时要补锁 ✓）
    """
    if in_space <= 0:
        return False
    if "空闲" in text:
        return False
    if "攻击" in text or "战斗中" in text:
        return True
    return red >= thresh


def name_keys(text: str) -> list[str]:
    """从总览行/目标名里抽"能对上锁定图标名字"的键 ✓

    实测（2026-10-20）：锁定图标在**右上角** ✓ 显示目标名字 + 距离::

        5-O8B1- / Glory Navy We / 0 m       <- 锁着的是站点 ✓

    名字会被换行/截断 ✗ —— 所以取**中文前 3 字** / **英文数字 3+ 位**做键 ✓
    （去 ``*`` ✓ 去空格 ✓ 小写 ✓）
    """
    t = (text or "").replace("*", "").replace(" ", "")
    keys: list[str] = []
    for m in re.finditer(r"[\u4e00-\u9fff]{2,}", t):
        keys.append(m.group(0)[:3])
    for m in re.finditer(r"[A-Za-z0-9]{3,}", t):
        keys.append(m.group(0).lower())
    return keys


def parse_speed_items(items) -> tuple[float | None, str]:
    """从速度区的 OCR 块里解析 ``(数值, 单位)`` ✓ —— **按几何位置**，不拼字符串 ✗

    实测（2026-10-20）::

        201 m/s   -> OCR 切成 "201" + "1m/s" ✗（单位块里还多一个 1 ✗）
        直接拼 = "2011m/s" ✗ -> 速度读成 2011 ✗✗（用户："跃迁速度识别还是不对" ✓）

    规则：取**贴着单位块左边**的纯数字块 ✓；没有纯数字块才从单位块自身抠数字 ✓。
    """
    unit_item = None
    for t, _s, b in items:
        tl = t.replace(" ", "").lower()
        if "au/s" in tl or "m/s" in tl:
            unit_item = (t, b)
            break
    if unit_item is not None:
        ut, ub = unit_item
        ul = ut.replace(" ", "").lower()
        unit = "au/s" if "au/s" in ul else "m/s"
        nums = []
        for t, _s, b in items:
            tt = t.replace(" ", "")
            if re.fullmatch(r"\d+(?:\.\d+)?", tt):
                nums.append((tt, b))
        pick = None
        for tt, b in nums:
            gap = abs(int(b[2]) - int(ub[0]))           # 数字块右沿 -> 单位块左沿 ✓
            if gap <= 14 and (pick is None or gap < pick[0]):
                pick = (gap, tt)
        if pick is not None:
            try:
                return float(pick[1]), unit
            except ValueError:
                return None, unit
        m = re.search(r"(\d+(?:\.\d+)?)\s*(au/s|m/s)", ul)
        if m:
            try:
                return float(m.group(1)), m.group(2)
            except ValueError:
                return None, unit
    text = "".join(t for t, _s, _b in items)
    text = text.replace(" ", "").replace(",", "").lower()
    m = re.search(r"(\d+(?:\.\d+)?)(au/s|m/s)", text)
    if m:
        try:
            return float(m.group(1)), m.group(2)
        except ValueError:
            pass
    return None, ""


__all__ = ["BotClient"]


REPO_DIR = Path(__file__).resolve().parents[2]
"""仓库根 ✓（``ui_profiles/`` 就在它下面 ✓）"""


_DIST_RE = re.compile(r"距离[:：]?([\d.]+)(au|km|m)")


_IMPORTANT_WINDOWS = frozenset({"scanner", "local", "spawn"})
"""缺了才值得再认一轮的核心窗 ✓（其余缺了用档案坐标兜底 ✓ 不折腾 ✗）"""


def parse_hud_distance(text: str) -> float | None:
    """从 HUD 状态文字里解析**距离** ✓ -> km（读不到 -> ``None``）

    实测原文（2026-10-19）::

        跃迁引擎启动…距离：5.39au     -> 806,332,523 km
        跃迁引擎启动…距离：29.613km   -> 29.613
        跃迁引擎启动…距离：82km       -> 82
        （``m`` 结尾 = 米 ✓ -> /1000 转 km ✓）
    """
    m = _DIST_RE.search(text.replace(" ", "").replace(",", "").lower())
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2)
    return v * 149_597_870.7 if unit == "au" else (v if unit == "km" else v / 1000.0)


class BotClient:
    """一个 EVE 会话 —— 所有基础能力的总入口 ✓

    :param settings: ``scripts/settings.py`` 那个模块 ✓ —— 客户端只**读**它的值
        （键位/阈值/区域/时长 ✓），不自己再造一份配置 ✗

    生命周期::

        bot = BotClient.connect(settings)   # 找窗口、还原、准备好 ✓
        try:  ...
        finally: bot.close()                # 关 OCR 子进程等 ✓
    """

    def __init__(self, settings: Any, client, *, profile_dir=None, log=print,
                 rng: random.Random | None = None, device: JDKeyDevice | None = None):
        self.settings = settings
        self.client = client                 # autobot.window.EveClient（游戏窗口 ✓）
        self.profile_dir = Path(profile_dir) if profile_dir else _default_profile_dir()
        self.log = log
        self.rng = rng or random.Random()
        self.device = device                 # JDKeyDevice（用到才连 ✓）
        self.should_stop = None
        """可选：返回 ``True`` 就**中止等待** ✓（GUI 的"停"按钮用 —— 比如
        ``bot.should_stop = stop_event.is_set`` ✓）。不给 = 从不中止 ✓"""
        self._matcher: Matcher | None = None
        self._ocr: ocr_mod.OcrClient | None = None
        self._windows: dict | None = None
        self._detected: set = set()
        """本次**现场认到**的类 ✓（用上次坐标兜底的类不在里面 ✗ -> 说明可能挪窗了 ✓）"""
        self._last_refresh = 0.0
        """上次现场认窗的时间 ✓（`_win_box` 兜底时按 20 秒节流重认 ✓）"""
        self._grabber = None
        """常驻抓帧会话 ✓（:meth:`grab` 零等待取最新帧 —— 老做法每次重建 ✗ 一帧要 0.3~0.8 秒 ✗）"""
        self._hud_cache = None
        """HUD 状态区上一次（图, 结果, 时间）—— 画面没变就不重跑 OCR ✓（1~3 秒 -> <1ms ✓）"""
        self._speed_cache = None
        """HUD 速度区上一次（图, 结果, 时间）—— 同理 ✓"""
        self._speed_units: dict = {}
        """速度单位模板（"m/s"/"au/s"）—— 纯像素比对 ✓ 毫秒级判"跃迁结束" ✓"""
        self._hostile_cache = None
        """敌对窗上一次（图, 行数, 时间）—— 同理：窗里没变就不重跑 OCR ✓"""
        self._patch_cache: dict = {}
        """通用差分缓存 ✓（键 -> (图, 结果, 时间)）—— 总览/无人机窗等 ✓"""
        self._profile: ScreenProfile | None = None
        """界面档案 ✓（通用格式 ✓ 一个角色一份 ✓ 懒加载 ✓）"""

    # ================= 连上 / 收工 =================

    @classmethod
    def connect(cls, settings: Any, *, profile_dir=None, log=print) -> "BotClient":
        """找游戏窗口 -> 还原（最小化时）-> 建客户端 ✓"""
        clients = find_eve_clients()
        if not clients:
            raise RuntimeError("没找到 EVE 客户端（游戏没开？）")
        client = clients[0]
        if not client.capturable:
            log("客户端最小化了 —— 自动还原…")
            restore_window(client.hwnd, activate=True)
            time.sleep(1.2)
            client = find_eve_clients()[0]
            if not client.capturable:
                raise RuntimeError("还原后还是抓不到画面（手动点出来再重跑 ✓）")
        return cls(settings, client, profile_dir=profile_dir, log=log)

    def close(self) -> None:
        """收工：**先松开一切** ✗ -> 再关常驻的 OCR 子进程 ✓（没有就不管 ✓）"""
        try:
            # 设备上可能还按着修饰键/鼠标键（出过"Ctrl 卡住"的血案 ✗）——
            # 关门前无脑补一发"全松" ✓：松错了没有代价，卡住代价很大 ✗
            from .jdkey import Mode

            self.km().keyboard(Mode.MANUAL, 0, [])
            self.km().mouse(0)
        except Exception:
            pass
        if self._ocr is not None:
            try:
                self._ocr.close()
            except Exception:
                pass
            self._ocr = None
        if self._grabber is not None:
            try:
                self._grabber.close()
            except Exception:
                pass
            self._grabber = None

    def __enter__(self) -> "BotClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ================= 日志 / 报警 / 设备 =================

    def say(self, text: str) -> None:
        """带时间戳的一行日志 ✓"""
        self.log(f"{time.strftime('%H:%M:%S')}  {text}")

    @staticmethod
    def alarm(text: str) -> None:
        """报警：控制台加框 + 响铃 ✓（local_watch 同款 ✓）"""
        line = "!" * 72
        print()
        print(line)
        print(f"  {text}")
        print(line)
        print("\a", end="", flush=True)
        print()

    def km(self) -> JDKeyDevice:
        """硬件键鼠设备（第一次用到才连 ✓ —— hidapi 打不开要能报清楚 ✓）"""
        if self.device is None:
            self.device = JDKeyDevice()
        return self.device

    def release_all(self) -> None:
        """**全松**（键盘修饰键 + 鼠标键 ✓）—— 连发两遍 ✓（丢一个包也不卡 ✗）

        用户："跃迁过程中还按着 ctrl 键" ✗ —— HID 偶发丢一个"松开"包就会卡住 ✗
        （尤其上一条命令/面板被杀时 ✗）。所以关键动作（跃迁/跑路/锁定）前后
        无脑补一发 ✓：松错没有任何代价 ✓，卡住代价很大 ✗。
        """
        try:
            from .jdkey import Mode
            for _ in range(2):
                self.km().keyboard(Mode.MANUAL, 0, [])
                self.km().mouse(0)
                time.sleep(0.03)
        except Exception:
            pass

    @property
    def matcher(self) -> Matcher:
        """菜单模板匹配器（惰性建 ✓）"""
        if self._matcher is None:
            self._matcher = Matcher(str(self.profile_dir), scales=(1.0,))
        return self._matcher

    @property
    def ocr(self) -> ocr_mod.OcrClient:
        """常驻 OCR 子进程（惰性起 ✓ 模型只加载一次 ✓）"""
        if self._ocr is None:
            self._ocr = ocr_mod.OcrClient()
        return self._ocr

    @contextmanager
    def focus(self):
        """**动手**用的上下文：置顶 + 激活 + **确认焦点真拿到了** ✓（用完自动撤销 ✓）

        观察不需要它 ✗ —— 抓屏能穿透遮挡 ✓（详见 ``window.raise_window`` ✓）

        .. important::
           光 SetWindowPos **不够** ✗ —— 别的进程占着前台时，Windows 会**默默拒绝**
           这次激活，于是"按键发出去了、游戏一点反应没有"（实测踩过 ✓：
           面板里点「放无人机」，日志 3 个 ✓ shift+f，游戏里没动静 ✓）。
           所以这里核一遍前台，必要时走 :func:`~autobot.window.ensure_foreground`
           的兜底（AttachThreadInput / ALT trick ✓）
        """
        with input_focus(self.client.hwnd, activate=True):
            # 激活是**异步**的 ✗ —— 立刻查会误报"没拿到焦点"（实测天天误报 ✓）
            # 隔 0.3 秒重查 2 次，真拿不到才喊 ✓
            ok = ensure_foreground(self.client.hwnd)
            for _ in range(2):
                if ok:
                    break
                time.sleep(0.3)
                ok = ensure_foreground(self.client.hwnd)
            if not ok:
                self.say("⚠️ 游戏窗口没拿到前台焦点 —— 按键可能送不进去 ✗")
            yield

    # ================= 画面 / 窗口 =================

    def _ensure_grabber(self):
        """常驻抓帧会话 ✓（建一次用到底 —— 断了就重建 ✓）"""
        from .screengrab import WindowGrabber

        g = self._grabber
        if g is not None and g.is_alive and g.latest() is not None:
            return g
        if g is not None:
            try:
                g.close()
            except Exception:
                pass
        g = WindowGrabber(self.client.hwnd, fps=15.0)
        if not g.wait_ready(8.0):
            try:
                g.close()
            except Exception:
                pass
            raise RuntimeError("抓不到画面（窗口最小化了？）")
        self._grabber = g
        return g

    def grab(self):
        """抓一帧（**零等待** ✓ 不抢焦点 ✓ 抓屏能穿透遮挡 ✓）

        常驻抓帧会话：最新帧最多旧 ~67ms（15 fps ✓）——
        比老做法（每次重建会话 + 睡 0.3 秒 ✗）快**一个量级** ✓
        """
        img = self._ensure_grabber().latest()
        if img is None:
            raise RuntimeError("抓不到画面（窗口最小化了？）")
        if self._profile is not None:
            h, w = img.shape[:2]
            if (w, h) != self._profile.viewport:
                self._profile.set_viewport(w, h)   # 换分辨率：比例坐标自动跟着缩放 ✓
        return img

    # ================= 界面档案（通用格式 ✓）=================

    @property
    def profile(self) -> ScreenProfile:
        """当前客户端的界面档案 ✓（``ui_profiles/profiles/<角色名>.json`` ✓）

        * 角色名从窗口标题 ``EVE - <角色名>`` 自动读 ✓（不用手填 ✓）
        * 坐标**归一化** ✓ —— 换分辨率照样能用 ✓
        * 懒加载 ✓：第一次用到才读文件 ✓
        """
        if self._profile is None:
            char = str(getattr(self.client, "character", "") or "default")
            try:
                w, h = self.client.size
            except Exception:
                w, h = 1920, 1032
            self._profile = ScreenProfile.load(
                profile_path(self.profile_dir, char),
                character=char, viewport=(int(w), int(h)))
        return self._profile

    def _region(self, name: str, default) -> tuple[int, int, int, int]:
        """固定读取区：**档案优先** ✓ 没有才用 settings 默认 ✓"""
        r = self.profile.rect("regions", name)
        return r if r else tuple(int(v) for v in default)

    def windows(self, *, refresh: bool = False) -> dict:
        """窗口矩形 ✓ —— **边框+标题**（不靠训练 ✓ 多大/摆哪都行 ✓）+ 档案兜底 ✓

        .. important::
           **别每次刷新** ✗ —— 认窗一轮 ~3 秒（边框 0.2 秒 + 标题一次 OCR 2~3 秒 ✓）；
           窗口一局里几乎不动 ✓，所以：**有缓存就用缓存** ✓，
           要强制重认就 ``refresh=True``，或重启面板 ✓。

        .. important::
           这次没认到的类 -> 用该角色**界面档案**里的坐标 ✓（``windows.json`` 老兜底 ✓）。

        .. note::
           用户："放弃 YOLO" ✓ —— 运行时**完全不依赖模型** ✓；
           训练脚本（``scripts/yolo/*``）还留着 ✓ 想训随时能训 ✓（不训也能跑 ✓）。
        """
        if self._windows is not None and not refresh:
            return self._windows
        t0 = time.monotonic()
        prof = self.profile
        wins: dict = {}
        # ---- ① 边框 + 标题文字（主 ✓ 零训练 ✓ 大小/位置随便变 ✓）----
        try:
            from . import winfind
            img = self.grab()
            boxes = [b for b, r in winfind.find_boxes(img)
                     if r >= winfind.RATIO_MIN]
            named = winfind.name_boxes(self.ocr, img, boxes)
            for cls, b in named.items():
                if cls == "hostile":
                    prof.set_rect("regions", "hostile", tuple(int(v) for v in b))
                    continue
                wins[cls] = list(b)
            if wins:
                self.say("认窗（边框+标题 ✓ 不靠训练 ✓）："
                         + "、".join(winfind.CLASS_CN.get(c, c) for c in wins))
        except Exception as exc:
            self.say(f"   （边框+标题认窗失败：{exc} ✗ —— 用档案坐标兜底 ✓）")
        self._detected = set(wins)
        self._last_refresh = time.monotonic()
        self.say(f"窗口现场检测完成（{time.monotonic() - t0:.1f} 秒 ✓）")
        # 现场认到的 -> 写进**界面档案** ✓（通用格式 ✓ 这个角色一份 ✓）
        for c, b in wins.items():
            prof.set_rect("windows", c, tuple(int(v) for v in b))
        prof.save()
        # 这次没认到的：档案优先 ✓（别的客户端/上次标定的坐标 ✓）-> windows.json 老兜底 ✓
        filled: list[str] = []
        for c in winfind.CLASSES:
            if c in wins:
                continue
            box = prof.rect("windows", c)
            if box is not None:
                wins[c] = list(box)
                filled.append(winfind.CLASS_CN.get(c, c))
        p = self.profile_dir / "yolo" / "windows.json"
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        legacy = [winfind.CLASS_CN.get(c, c) for c in winfind.CLASSES
                  if c not in wins and c in old]
        for c in winfind.CLASSES:
            if c not in wins and c in old:
                wins[c] = old[c]
        if filled:
            self.say(f"   （{'、'.join(filled)} 这次没认到 —— 用界面档案里的坐标 ✓）")
        if legacy:
            self.say(f"   （{'、'.join(legacy)} 档案里也没有 —— 用 windows.json 老坐标 ✓）")
        self._windows = wins
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(wins, ensure_ascii=False, indent=1),
                         encoding="utf-8")
        except OSError:
            pass
        return wins

    def scanner_box(self) -> tuple:
        """扫描器窗口的整框（画面坐标 ✓）—— 认不到会刷新一次再试 ✓"""
        box = self.windows().get("scanner")
        if box is None:
            box = self.windows(refresh=True).get("scanner")
        if box is None:
            raise RuntimeError("画面里没认到扫描器窗口（它关着？被压住了？）")
        return box

    # ================= 读（识别 —— 都不动键鼠 ✓）=================

    def read_anomalies(self) -> list:
        """OCR 读扫描器 -> 条目列表 ✓（含 ``keep`` 标记和「名字框」✓）

        **一帧只抓一次** ✗ —— 抓一张图，窗口框和这张图一起交给 OCR ✓
        """
        box = self.scanner_box()
        img = self.grab()
        s = self.settings
        return anomalies.read_anomalies(
            self.ocr, img, box,
            keep_state=str(getattr(s, "保留状态", "废弃")),
            keep_type=str(getattr(s, "保留类型", "古斯塔斯老巢")),
        )

    def row_box(self, rec: dict) -> ScanRow:
        """OCR 条目 -> **可点的行框** ✓"""
        return anomalies.row_box(rec, self.scanner_box())

    def module_status(self) -> list:
        """装备图标的峰值/波动 + 开关状态 ✓（采 ~4 秒 —— 防脉动误判 ✓）"""
        s = self.settings
        return hud.sample_status(
            self.grab,
            boxes=getattr(s, "装备图标位置", ()),
            seconds=float(getattr(s, "装备脉动秒数", 4.0)),
            peak_threshold=float(getattr(s, "绿光晕峰值阈值", 150)),
            spread_threshold=float(getattr(s, "绿光晕波动阈值", 30)),
            keys=list(getattr(s, "装备键位顺序", ())),
        )

    def enemies_in_local(self) -> list:
        """本地名单里的红名 -> ``[(y1, y2, 红像素数), ...]``（``[]`` = 没有 ✓）

        区域取 **认到的「本地」窗** ✓ —— 窗口挪到哪就读哪 ✓
        （老坐标是"一扇总览翻页"时代量的 ✗ —— 和友军窗那颗钉子同款 ✓）。
        认不到本地窗才退回 ``settings.本地区域`` ✗（老布局兜底 ✓）。

        窗口**顶部那块 chrome 挖掉** ✗（标签栏 + 人数/小人图标 ✓）：
        有人进本地频道时，人数旁边的小人图标会**闪成橙红色** ✗ ——
        像素颜色和红名图标几乎一样 —— 不挖掉就会"假红名"报警 ✗（实测撞过 ✓）。
        """
        box = None
        try:
            box = self.windows().get("local")
        except Exception:
            pass
        region = getattr(self.settings, "本地区域", tint.LOCAL_REGION)
        chrome = 0
        if box:
            x1, y1, x2, y2 = box
            region = (x1 + 4, y1 + 4, x2 - 4, y2 - 4)
            chrome = 58                    # 相对窗口顶：标签栏 + 计数闪图都在上面 ✗
        img = self.grab()
        t, (x1, y1, _x2, _y2) = tint.tint_of(img, region, "red")
        if chrome:
            t[:chrome, :] = False
        return tint.enemy_rows(t, y1)

    def _win_box(self, cls: str, cn: str) -> tuple:
        """认一扇窗的框 —— 用上次坐标的类会**再现场认一次** ✓（20 秒节流 ✓）

        2026-10-20 实弹踩过：生产窗被挪到别处 ✗、认窗没认到 ✗ ->
        用旧坐标读+点 = 点到**空太空** ✗（右键菜单全是"小行星带/星门/地点" ✗）。
        所以：只要这一类不是**本次现场认到**的 ✓ 就重认一次 ✓。
        """
        box = self.windows().get(cls)
        stale = box is None or cls not in self._detected
        if (stale and cls in _IMPORTANT_WINDOWS
                and time.monotonic() - self._last_refresh > 20.0):
            self.say(f"   （「{cn}」用的是上次坐标 ✗ —— 再现场认一次 ✓）")
            box = self.windows(refresh=True).get(cls)
            if cls not in self._detected:
                self.say(f"   （「{cn}」还是没认到 —— 继续用上次坐标 ✓ 可能点歪 ✗）")
        if box is None:
            raise RuntimeError(f"画面里没认到「{cn}」窗（它关着？被压住了？）")
        return box

    def _patch_cached(self, key: str, patch, fn, *, max_age: float = 8.0):
        """**同一块画面没变 -> 复用上次结果** ✓（OCR 1~3 秒 -> <1ms ✓）

        :param patch: 参与比对的画面 —— **要排除"一直在变"的列** ✗
            （总览的"距离"列就一直变 ✗，拿它当判据会次次重读 ✗）
        :param fn: 真变了才调用的慢操作（OCR ✓）
        :param max_age: 最多信多久以前的缓存（秒 ✓）
        """
        c = self._patch_cache.get(key)
        now = time.monotonic()
        if c is not None:
            old, val, stamp = c
            if (old.shape == patch.shape and now - stamp < max_age
                    and float(cv2.absdiff(old, patch).mean()) < 1.5):
                return val
        val = fn()
        self._patch_cache[key] = (patch.copy(), val, now)
        return val

    def _table_rows(self, box) -> list:
        """总览类窗口的**通用**读法（距离/名字/类型 三列 ✓）-> ``[{距离, 文本, y, 框}]`` ✓

        「刷怪」「生产」都用它 ✓（「友军」那套还带"假框自愈" ✗ 这里没带 ✗）。
        """
        img = self.grab()
        x1, y1 = box[0], box[1]
        items = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
                 for t, s, b in self.ocr.read(img, region=tuple(box))]
        out = []
        for row in anomalies.group_rows(items):
            dist = ""
            rest: list[str] = []
            boxes: list = []
            for text, _s, b in row:
                t = text.strip()
                if not dist and anomalies.DIST_RE.match(t.replace(" ", "")):
                    dist = t
                else:
                    rest.append(t)
                boxes.append(b)
            if not dist:
                continue                      # 表头 / 空窗提示 ✓
            bb = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                  max(b[2] for b in boxes), max(b[3] for b in boxes))
            out.append({"距离": dist, "文本": " ".join(rest), "y": bb[1], "框": bb})
        return out

    def spawn_rows(self, *, fresh: bool = False) -> list:
        """读「刷怪」窗里的怪 ✓ -> 行列表 ✓（``[]`` = 没怪了 ✓）

        :param fresh: ``True`` = **跳过缓存**现场读 ✓ —— **要点击/锁定时必须用** ✗
            （总览按距离排序 ✓ 怪一移动顺序就变 ✗，缓存的**行框**会点到另一只 ✗✗）
        平时统计/判定走缓存 ✓（名字区没变 0ms ✓；左边"距离"列一直在变 ✗ 不参与比对 ✓）
        """
        box = self._win_box("spawn", "刷怪")
        if fresh:
            return self._table_rows(box)
        img = self.grab()
        x1, y1, x2, y2 = box
        patch = img[y1:y2, x1 + 100:x2]
        return self._patch_cached("spawn", patch,
                                  lambda: self._table_rows(box), max_age=5.0)

    def prod_rows(self, *, fresh: bool = False) -> list:
        """读「生产」窗里的残骸 ✓（同样带差分缓存；点击前用 ``fresh=True`` ✓）"""
        box = self._win_box("prod", "生产")
        if fresh:
            return self._table_rows(box)
        img = self.grab()
        x1, y1, x2, y2 = box
        patch = img[y1:y2, x1 + 100:x2]
        return self._patch_cached("prod", patch,
                                  lambda: self._table_rows(box), max_age=5.0)

    def rat_count(self) -> int:
        """「刷怪」窗里还剩几只怪 ✓（``0`` = 这一波打完了 ✓）"""
        return len(self.spawn_rows())

    def drones_in_space(self) -> int | None:
        """「太空中的无人机」还剩几个 ✓（读无人机窗 ✓）—— ``0`` = 全回舱 ✓

        实测格式：``太空中的无人机（0/4）`` ✓ —— 取括号里**第一个数字** ✓。
        连这一节都没有 -> ``0`` ✓；有节但数字读不出 -> ``None`` ✗（没法判 ✓）
        """
        box = self._win_box("drones", "无人机")
        text = "".join(
            t for t, _s, _b in self.ocr.read(self.grab(), region=tuple(box))
        ).replace(" ", "").replace("　", "")
        m = re.search(r"太空中的无人机[^0-9]*(\d+)", text)
        if m:
            return int(m.group(1))
        if "太空中的无人机" not in text:
            return 0
        return None

    def drones_status(self) -> dict:
        """读无人机窗 -> ``{in_space, attacking, red, text}`` ✓（带差分缓存 ✓）

        用户："要检测无人机是否处于攻击中" ✓ —— 两个信号：

        * ``in_space``：「太空中的无人机（0/4）」第一个数 ✓
        * ``attacking``：太空区里有**红色状态标记** ✓（EVE 攻击中的无人机带红星 ✓）
          —— 红色占比 ``red`` 原样返回 ✓（日志会打出来，第一次真打时拿它校准 ✓）

        缓存：整扇无人机窗没变 -> 0ms ✓（舱里列表安静 ✓ 变化少 ✓）
        """
        box = self._win_box("drones", "无人机")
        img = self.grab()
        x1, y1, x2, y2 = box
        patch = img[y1:y2, x1:x2]

        def _read() -> dict:
            items = self.ocr.read(img, region=tuple(box))
            text = "".join(t for t, _s, _b in items)
            text = text.replace(" ", "").replace("　", "")
            m = re.search(r"太空中的无人机[^0-9]*(\d+)", text)
            in_space = int(m.group(1)) if m else 0
            # 太空区 = 「太空中的无人机」标题那块的下沿 -> 窗底 ✓
            top = y2
            for t, _s, b in items:
                if "太空中的无人机" in t:
                    top = min(y2, y1 + b[3])
                    break
            red = 0.0
            if top < y2:
                sub = img[top:y2, x1:x2]
                if sub.size:
                    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
                    mask = (((hsv[:, :, 0] <= 10) | (hsv[:, :, 0] >= 170))
                            & (hsv[:, :, 1] >= 110) & (hsv[:, :, 2] >= 90))
                    red = float(mask.mean())
            thresh = float(getattr(self.settings, "无人机攻击红色占比", 0.004))
            # 用户实测窗文（2026-10-19）：「加达里海军金星*>空闲」✓ —— 文字最直接 ✓
            attacking = _drone_attacking(in_space, text, red, thresh)
            return {"in_space": in_space, "attacking": attacking,
                    "red": red, "text": text}

        return self._patch_cached("drones", patch, _read, max_age=5.0)

    def wait_drones_aboard(self, *, timeout: float = 45.0) -> bool:
        """等无人机**真的全回舱** ✓（用户："无人机收回后，才进行跃迁" ✓）

        每 ~2.5 秒读一次无人机窗 ✓；全回 -> True ✓。
        超时 -> **照样先跑** ✓（命比无人机值钱 ✗ —— 日志会写明 ✗）
        """
        t0 = time.monotonic()
        last: int | None = None
        while time.monotonic() - t0 < timeout:
            if self.should_stop is not None and self.should_stop():
                self.say("   （被要求停 —— 不等无人机了 ✓）")
                return False
            try:
                n = self.drones_in_space()
            except Exception as exc:
                self.say(f"   （读无人机窗失败：{exc} —— 先当你收完了 ✓）")
                return True
            if n == 0:
                self.say(f"   无人机全回舱 ✓（等了 {time.monotonic() - t0:.1f} 秒 ✓）")
                return True
            if n is not None and n != last:
                self.say(f"   还在太空里 {n} 架 —— 等它们回家 ✓")
                last = n
            time.sleep(2.5)
        self.say(f"   ⚠️ {timeout:g} 秒还没全回 ✗ —— 不等了，先跑要紧 ✓")
        return False

    def is_orbiting(self) -> bool:
        """船现在在不在环绕 ✓（读 HUD 上的「环绕中」✓ 实测 (920,755) 一带 ✓）

        用户："加上环绕检测，如果在环绕了，就不需要其他操作了" ✓
        读失败/认不到 -> 按"没在绕"处理 ✗（保守 ✓）
        （走 :meth:`hud_status` 的缓存 ✓ —— 画面没变时 ≈ 毫秒级 ✓）
        """
        try:
            _w, state_text, _d = self.hud_status()
        except Exception:
            return False
        return "环绕" in state_text

    def hostiles_on_grid(self) -> int | None:
        """「敌对」总览窗里有几行 ✓（``None`` = 没建窗没标定 ✓ 跳过 ✓）

        用户："要不要加个敌对总览检测框" ✓ —— 行数 >0 = 人到你脸上了 ✗。
        空窗（"没有发现任何东西"）-> 0 ✓；读失败 -> None（跳过不误报 ✓）
        **带缓存**：窗里画面没变 -> 直接给上次答案 ✓（OCR 1.4 秒 -> <1ms ✓）
        """
        box = self.profile.rect("regions", "hostile") or getattr(
            self.settings, "敌对视窗区域", ())
        if not box or len(box) != 4:
            return None
        box = tuple(int(v) for v in box)
        x1, y1, x2, y2 = box
        img = self.grab()
        patch = img[y1:y2, x1:x2]
        now = time.monotonic()
        cache = self._hostile_cache
        if cache is not None:
            old_patch, old_val, stamp = cache
            if (old_patch.shape == patch.shape and now - stamp < 8.0
                    and float(cv2.absdiff(old_patch, patch).mean()) < 1.5):
                return old_val
        try:
            n = len(self._table_rows(box))
        except Exception:
            return None
        self._hostile_cache = (patch.copy(), n, now)
        return n

    def hud_status(self) -> tuple[bool, str, float | None]:
        """读 **HUD 状态文字 + 距离** ✓ 带缓存 ✓ 毫秒级 ✓ -> ``(warping, 文字, 距离km)``

        实测状态原文（2026-10-19）::

            正在建立跃迁航向…距离：5.39au     <- 起跳/对齐 ✓
            跃迁引擎启动…距离：0.16au          <- 在飞 ✓
            跃迁引擎启动…距离：29.613km        <- **快到了** ✓（<=50km = 落地 ✓）
            跃迁引擎启动…距离：82km            <- 可能还在减速/读数噪声 ✓

        .. important::
           **别用"文字里有没有跃迁"判在飞** ✗ ——「跃迁引擎启动」落地后还可能挂着 ✗。
           落地看**距离** ✓（用户："由跃迁中变成 <50km 就是落地" ✓）。

        缓存判据 = 状态区画面没变（像素比对 ✓）—— 没变直接给上次结果 ✓。
        **小字单独一块读 + 放大 1.5 倍** ✓（和速度挤一个大区域会漏读 ✗✗）。
        """
        x1, y1, x2, y2 = self._region(
            "hud_state", getattr(self.settings, "环绕中区域", (860, 720, 1080, 810)))
        img = self.grab()
        patch = img[y1:y2, x1:x2]
        now = time.monotonic()
        cache = self._hud_cache
        if cache is not None:
            old_patch, old_result, stamp = cache
            if (old_patch.shape == patch.shape and now - stamp < 8.0
                    and float(cv2.absdiff(old_patch, patch).mean()) < 1.5):
                return old_result
        crop = cv2.resize(patch, None, fx=1.5, fy=1.5,
                          interpolation=cv2.INTER_CUBIC)
        items = self.ocr.read(crop)
        state_text = "".join(t for t, _s, _b in items)
        state_text = state_text.replace(" ", "").replace(",", "").lower()
        warping = "跃迁" in state_text
        dist_km = parse_hud_distance(state_text)
        result = (warping, state_text, dist_km)
        self._hud_cache = (patch.copy(), result, now)
        return result

    def hud_speed(self) -> tuple[float | None, str]:
        """读 HUD **速度**（``m/s`` / ``AU/s``）✓ 带缓存 ✓

        单独一块 + 放大 1.5 倍 ✓（和状态挤一起会互相拖累 ✗）。
        返回 ``(数值, 单位)``；读不到 -> ``(None, "")`` ✓
        """
        x1, y1, x2, y2 = self._region(
            "hud_speed", getattr(self.settings, "速度区域", (930, 970, 1000, 1000)))
        img = self.grab()
        patch = img[y1:y2, x1:x2]
        now = time.monotonic()
        cache = self._speed_cache
        if cache is not None:
            old_patch, old_result, stamp = cache
            if (old_patch.shape == patch.shape and now - stamp < 5.0
                    and float(cv2.absdiff(old_patch, patch).mean()) < 1.5):
                return old_result
        crop = cv2.resize(patch, None, fx=1.5, fy=1.5,
                          interpolation=cv2.INTER_CUBIC)
        items = self.ocr.read(crop)
        # 单位模板（"m/s" / "au/s"）—— 之后**纯像素比对**就知道单位变没变 ✓ (~1ms ✓)
        for t, _s, b in items:
            tl = t.replace(" ", "").lower()
            if "au/s" in tl or "m/s" in tl:
                unit_key = "au/s" if "au/s" in tl else "m/s"
                bx1, by1, bx2, by2 = (int(v) for v in b)
                tpl = crop[by1:by2, bx1:bx2]
                if tpl.size:
                    self._speed_units[unit_key] = tpl.copy()
        text = "".join(t for t, _s, _b in items)
        text = text.replace(" ", "").replace(",", "").lower()
        result = parse_speed_items(items)
        self._speed_cache = (patch.copy(), result, now)
        return result

    def locked_target_text(self) -> str:
        """右上角**锁定图标**上的文字（目标名 + 距离 ✓）—— 带缓存 ✓

        用户："锁定成功应该看右上角锁定图标" ✓ 实测（2026-10-20）::

            5-O8B1- / Glory Navy We / 0 m

        -> 文字里能对上目标名 = **真的锁上了** ✓（判据由调用方做 ✓）
        区域 ``settings.锁定图标区域``；读不到 -> ``""`` ✓
        """
        box = self._region(
            "lock_icon", getattr(self.settings, "锁定图标区域", (1540, 24, 1730, 230)))
        x1, y1, x2, y2 = box
        img = self.grab()
        patch = img[y1:y2, x1:x2]

        def _read() -> str:
            items = self.ocr.read(img, region=box)
            text = "".join(t for t, _s, _b in items)
            return text.replace(" ", "").replace("　", "").lower()

        return self._patch_cached("lockicon", patch, _read, max_age=5.0)

    def speed_unit_fast(self) -> str | None:
        """当前速度**单位**（纯像素比对 ✓ ~1ms ✓）-> ``"m/s"`` / ``"au/s"`` / ``None``

        模板来自 OCR 真读到过一次的单位文字 ✓（:meth:`hud_speed` 自动存 ✓）——
        之后每次只做 ``matchTemplate`` ✓ 不再 OCR ✓。
        用途：「等落地」时**单位从 AU/s 变回 m/s = 跃迁结束** ✓ 毫秒级发现 ✓
        """
        if not self._speed_units:
            return None
        x1, y1, x2, y2 = self._region(
            "hud_speed", getattr(self.settings, "速度区域", (930, 970, 1000, 1000)))
        try:
            img = self.grab()[y1:y2, x1:x2]
            big = cv2.resize(img, None, fx=1.5, fy=1.5,
                             interpolation=cv2.INTER_CUBIC)
        except Exception:
            return None
        best: str | None = None
        best_score = 0.0
        for unit, tpl in self._speed_units.items():
            if tpl.shape[0] > big.shape[0] or tpl.shape[1] > big.shape[1]:
                continue
            try:
                score = float(cv2.matchTemplate(big, tpl,
                                                cv2.TM_CCOEFF_NORMED).max())
            except Exception:
                continue
            if score > best_score:
                best_score, best = score, unit
        return best if best_score >= 0.85 else None

    def is_warping(self) -> bool:
        """船在不在跃迁中 ✓（和「环绕中」同一块 HUD 状态区 ✓ 找「跃迁」✓）

        跑路用：点完菜单还得**确认真起跳了** ✗（用户："跑路时做好朝向" ✓ ——
        朝没朝对看结果最实在 ✓：状态区出现「跃迁中」= 真的走了 ✓）
        （走 :meth:`hud_status` 的缓存 ✓ —— 循环里等它出现/消失 ≈ 毫秒级 ✓）
        """
        try:
            warping, _t, _d = self.hud_status()
        except Exception:
            return False
        return warping

    def orbit_first(self) -> bool:
        """环绕：**有残骸绕残骸** ✓ 没有/没点到就绕**第一只怪** ✓（距离用游戏默认 ✓）

        .. important::
           2026-10-20 实弹踩过：残骸窗被挪了位置 ✗ -> 行框还是旧坐标 ✗ ->
           右键点到**空太空**（菜单里全是"小行星带/星门/地点" ✗）-> 没绕上 ✗。
           所以：**候选逐条试** ✓ —— 残骸没点到就换怪 ✓（不再一次失败就放弃 ✗）。
        """
        if self.is_orbiting():
            self.say("检查：**已经在环绕了** ✓ —— 不重复下令 ✓"
                     "（用户：在环绕就不需要其他操作 ✓）")
            return True
        try:
            if self.speed_unit_fast() == "au/s":
                self.say("环绕：还在跃迁里（AU/s）✗ —— 这一下先不环绕 ✓")
                return False
        except Exception:
            pass
        for cls, cn in (("prod", "残骸"), ("spawn", "怪")):
            try:
                rows = self._table_rows(self._win_box(cls, cn))
            except Exception as exc:
                self.say(f"环绕：读「{cn}」失败（{exc}）—— 换下一个 ✓")
                continue
            if not rows:
                self.say(f"环绕：「{cn}」窗是空的 ✓ —— 换下一个 ✓")
                continue
            r0 = rows[0]
            b = r0["框"]
            row = ScanRow(index=0, top=(b[1] + b[3]) // 2 - 6,
                          bottom=(b[1] + b[3]) // 2 + 6,
                          x1=b[0], x2=b[2])
            cx = (row.x1 + row.x2) // 2
            cy = (row.top + row.bottom) // 2
            self.say(f"环绕目标：{cn} {r0['距离']} {r0['文本'][:20]} ✓")
            with self.focus():
                human_pause(self.rng, (0.2, 0.4))
                self._right_click_at(cx, cy)
                if self.click_menu_text(x=cx, y=cy, pick="orbit"):
                    return True
            self.say(f"   {cn}那条没点到 ✗ —— 换下一个目标 ✓")
            self.close_menu_safe()
        self.say("环绕：残骸和怪都没点到 ✗（窗挪了？还没落地？）")
        return False

    def lock_and_attack(self, row_rec: dict) -> bool:
        """锁定那一行 -> 等锁好 -> 按无人机攻击键 ✓（**Ctrl 只按一下** ✓）

        锁定方式（用户："锁定可以按快捷键、ctrl键不要一直按着" ✓）：

        * ``settings.锁定快捷键`` 配了 -> 单击选中 + 按这个键 ✓（你在游戏里绑的
          「锁定目标」快捷 ✓）—— **不碰 Ctrl** ✓
        * 没配 -> **Ctrl+单击** ✓（Ctrl **只在点击那一下按住**，点完立刻松 ✓
          —— roster 里有 finally 兜底，绝不会一直按着 ✗）

        锁定需要时间（进度条 ✓）—— 等 2 秒再按 F ✓（按早了白按 ✗）。
        """
        b = row_rec["框"]
        row = ScanRow(index=0, top=(b[1] + b[3]) // 2 - 6,
                      bottom=(b[1] + b[3]) // 2 + 6, x1=b[0], x2=b[2])
        hotkey = str(getattr(self.settings, "锁定快捷键", "") or "")
        with self.focus():
            human_pause(self.rng, (0.15, 0.3))
            if hotkey:
                click_row(self.client, self.km(), row, rng=self.rng)
                human_pause(self.rng, (0.15, 0.3))
                self.press([hotkey], what="锁定目标")
            else:
                ctrl_click_row(self.client, self.km(), row, rng=self.rng)
        self.release_all()                  # Ctrl 松干净 ✓（HID 丢包也不卡 ✗）
        # ---- 锁定确认（**按 F 之前** ✓ 用户："看右上角锁定图标" ✓）----
        keys = name_keys(str(row_rec.get("文本") or ""))
        icon_text = ""
        locked = False
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            time.sleep(0.8)
            try:
                icon_text = self.locked_target_text()
            except Exception:
                icon_text = ""
            if keys and any(k in icon_text for k in keys):
                locked = True
                self.say(f"   ✅ 锁定成功：右上角图标 = 目标 ✓（{icon_text[:28]}）")
                break
        if not locked:
            self.say(f"   ⚠️ 右上角图标还没变成目标（现在：'{icon_text[:24]}'）"
                     f" —— 先按 F 试试 ✓ 下一轮补锁 ✓")
        key = str(getattr(self.settings, "无人机攻击", "f") or "")
        if key:
            self.press([key], what="无人机攻击")
        # F 后再看无人机 ✓（战斗中 = 真打起来了 ✓）
        try:
            time.sleep(1.5)
            st = self.drones_status()
        except Exception:
            st = None
        if st is not None and st.get("attacking"):
            self.say("   ✅ 攻击确认：无人机战斗中 ✓")
            return True
        return locked

    def friendly_window_box(self) -> tuple:
        """「友军」窗的整框（画面坐标 ✓）—— 认不到会刷新一次再试 ✓"""
        box = self.windows().get("friendly")
        if box is None:
            box = self.windows(refresh=True).get("friendly")
        if box is None:
            raise RuntimeError("画面里没认到「友军」窗（它关着？被压住了？）")
        return box

    def friendly_rows(self) -> list:
        """OCR 读「友军」窗的**文字行** -> ``[{距离, 文本, y, 框}, ...]`` ✓

        用户："不要检测蓝色底纹" ✓ —— 认的是**字** ✗ 不是颜色：
        列表是「距离 | 名字 | 类型」三列，本来就按距离排好 ✓。
        「星门」行也照读 ✓ —— 跳不跳由调用方定（跑路挑建筑时会跳过 ✗）。
        表头 / 「没有发现任何东西」这些没有距离的行**自动滤掉** ✓。

        **假框自愈** ✗：模型偶尔把别的东西认成「友军」窗（实测撞过 ✓）——
        读出来既没有条目、又**不像**友军窗（没有 距离/名字/类型 这些字 ✗），
        就换 ``windows.json`` 里**上次存的坐标**再读一遍 ✓。
        """
        box = self.friendly_window_box()

        def _read(b) -> tuple[list, str]:
            img = self.grab()
            x1, y1 = b[0], b[1]
            items = [(t, s, (bx[0] + x1, bx[1] + y1, bx[2] + x1, bx[3] + y1))
                     for t, s, bx in self.ocr.read(img, region=tuple(b))]
            raw = " ".join(t for t, _s, _bx in items)
            rows = []
            for row in anomalies.group_rows(items):
                dist = ""
                rest: list[str] = []
                boxes: list = []
                for text, _s, bx in row:
                    t = text.strip()
                    if not dist and anomalies.DIST_RE.match(t.replace(" ", "")):
                        dist = t
                    else:
                        rest.append(t)
                    boxes.append(bx)
                if not dist:
                    continue                      # 表头 / 空窗提示 ✓
                bb = (min(bx[0] for bx in boxes), min(bx[1] for bx in boxes),
                      max(bx[2] for bx in boxes), max(bx[3] for bx in boxes))
                rows.append({"距离": dist, "文本": " ".join(rest), "y": bb[1], "框": bb})
            return rows, raw

        def _looks_like_friendly(raw: str) -> bool:
            return any(k in raw for k in ("距离", "名字", "类型", "没有发现任何东西"))

        rows, raw = _read(box)
        self._last_friendly_raw = raw
        if rows or _looks_like_friendly(raw):
            return rows
        old = None
        try:
            saved = json.loads((self.profile_dir / "yolo" / "windows.json")
                               .read_text(encoding="utf-8"))
            old = saved.get("friendly")
        except Exception:
            pass
        if old and tuple(old) != tuple(box):
            self.say("   （刚才那个「友军」框不像友军窗 —— 换上次存的坐标再读一遍 ✓）")
            rows2, raw2 = _read(old)
            self._last_friendly_raw = raw2
            if rows2 or _looks_like_friendly(raw2):
                return rows2
        return rows

    # ================= 动（输入 —— 自动置顶 ✓）=================

    def press(self, keys, *, what: str = "") -> list:
        """按一串组合键（拟人 ✓）—— 自动置顶 + 激活 ✓，返回真按了的键 ✓"""
        keys = [k.strip() for k in keys if k and k.strip()]
        if not keys:
            return []
        if what:
            self.say(f"{what}（{'、'.join(keys)}）…")
        with self.focus():
            time.sleep(0.3)
            hotkey.press_keys(self.km(), keys, rng=self.rng)
        return keys

    def ensure_modules(self, keys, *, what: str = "装备") -> list:
        """**先看状态再按** ✓ —— 已经开着的**跳过** ✗（防 toggle 误关 ✓）

        返回真正按下去的键 ✓；读状态失败就**一个都不按** ✗（宁可不动 ✓）
        """
        keys = [k.strip() for k in keys if k and k.strip()]
        if not keys:
            return []
        try:
            st = self.module_status()
        except Exception as exc:
            self.say(f"⚠️ 读装备状态失败（{exc}）—— 一个都不按 ✗")
            return []
        on = {d["key"] for d in st if d["on"]}
        for k in keys:
            if k in on:
                self.say(f"⏭️ {k} 已经开着 —— 跳过（防 toggle 误关 ✓）")
        todo = [k for k in keys if k not in on]
        if not todo:
            self.say(f"{what}：要开的都开着呢 ✓")
            return []
        return self.press(todo, what=f"开{what}")

    def launch_drones(self) -> list:
        """放无人机（``settings.放无人机`` ✓）-> **确认真的出去了** ✓ 没出去再补一次 ✓

        2026-10-20 实弹踩过 ✗：**还在跃迁通道里**就按 Shift+F -> 游戏把按键吃掉 ✗
        -> 一架都没出去 ✗（日志却写着 ✓ shift+f ✗）。
        所以：按完看无人机窗 ✓（太空里 >0 架 ✓）；还是 0 -> 0.6 秒后再按一次 ✓。
        """
        out: list = []
        for attempt in range(2):
            out = self.press([getattr(self.settings, "放无人机", "shift+f")],
                             what="放无人机")
            time.sleep(0.8)
            try:
                st = self.drones_status()
            except Exception:
                st = None
            if st is None:
                return out
            n = int(st.get("in_space") or 0)
            if n > 0:
                self.say(f"   ✓ 无人机出去了 {n} 架 ✓")
                return out
            if attempt == 0:
                self.say("   ⚠️ 舱里还是 0 架 —— 再按一次 ✓（可能刚才还在跃迁里 ✗）")
                time.sleep(0.6)
        self.say("   ⚠️ 两次都没放出去 ✗ —— 手动看一眼 ✗")
        return out

    def recall_drones(self) -> list:
        """收无人机（``settings.收无人机`` ✓）"""
        return self.press([getattr(self.settings, "收无人机", "shift+r")], what="收无人机")

    def rescan(self) -> bool:
        """重扫扫描器（``settings.重扫热键`` 没配就**不动** ✓ 返回是否按了 ✓）"""
        key = str(getattr(self.settings, "重扫热键", "") or "")
        if not key:
            return False
        self.press([key], what="重扫扫描器")
        return True

    def _right_click_at(self, x: int, y: int) -> None:
        """右键**指定的画面点** —— 菜单就会开在**这个点**上 ✓✓

        （原来右键落点是行内随机的 ✗ -> 菜单开的位置也飘 ✗ ->
         菜单 OCR 区域对不准 ✗，有时整遍读空白等 12 秒 ✗ ——
         用户："跃迁识别速度有点慢" ✓ 这就是最大的那块 ✗。
         固定落点 = 区域永远准 ✓ = 第一遍就读到 ✓）
        """
        from .human import human_move_to
        from .jdkey import MouseButton

        human_move_to(self.km(), *self.client.to_screen(x, y),
                      tolerance=5, rng=self.rng)
        time.sleep(self.rng.uniform(0.12, 0.35))
        self.km().mouse(MouseButton.RIGHT)
        time.sleep(self.rng.uniform(0.06, 0.15))
        self.km().mouse(0)
        time.sleep(self.rng.uniform(0.65, 1.10))

    def close_menu_safe(self) -> None:
        """关掉可能弹着的菜单 —— **绝不用 Esc** ✗✗

        EVE 里按 Esc：有菜单 -> 关菜单 ✓；**没菜单 -> 弹出系统设置菜单** ✗✗✗
        （实测证据：23:31 一次"好心"的 Esc 之后，后面每次右键全被系统菜单吸走 ✗
        —— 连续三次"读不到跃迁项"就是这么来的 ✓）。
        改用**点一下空白太空**（左键 ✓ 无害 ✓ 还会顺带取消选中 ✓）。
        空白点放哪在 ``settings.空白点`` ✓（布局动了自己改 ✓）
        """
        x, y = getattr(self.settings, "空白点", (1150, 200))
        from .human import human_click, human_move_to

        human_move_to(self.km(), *self.client.to_screen(int(x), int(y)),
                      tolerance=8, rng=self.rng)
        human_click(self.km(), rng=self.rng)
        human_pause(self.rng, (0.2, 0.4))

    def click_menu_text(self, *, x: int, y: int, pick: str, timeout: float = 25.0) -> bool:
        """菜单已弹出 -> **OCR 读文字**挑一项点掉 ✓（菜单模板退休 ✗ 治"模板过期" ✓）

        :param x, y: 刚才右键的点（画面坐标 ✓）—— 菜单就在它附近 ✓
        :param pick: ``"warp_default"`` = 距离**正好等于** ``settings.默认跃迁距离_km`` 的那项
                     （刷怪 ✓，没有就报警 ✗ 绝不乱点）；``"warp_0m"`` = 「跃迁至0m内」（跑路/安全点 ✓）
        :return: 点到了没有 ✓

        .. important::
           「跃迁至」可能是个**子菜单父项**（写成"跃迁至▶"，**没有距离** ✗）——
           直接点它只会把子菜单弹开、**船不动** ✗（实测撞过：用户报"没有跃迁" ✓）。
           所以：认项必须**带距离** ✓；只剩父项时，**先点开子菜单再挑** ✓。

        同一行的文字块先归并（OCR 有时把「跃迁至」和「60 km 内」拆成两块 ✗），
        然后在**跃迁项**里按规则挑一行 ✓ —— 位置无所谓，认的是文字 ✓
        """
        from .actions import right_click_row  # noqa: F401  （只为了说明关系 ✓）
        from .human import human_click, human_move_to

        deadline = time.monotonic() + timeout
        sub_tries = 0                            # 「跃迁至▶」悬停过几次（最多 2 次 ✓）
        p1_flip_tried = False                    # 第一层是否已换过另一侧 ✓
        while time.monotonic() < deadline:
            view = grab_frame(self.client, settle=0.2)
            h, w = view.image.shape[:2]
            # 区域**按阶段给窄的** ✗（这台机 OCR 一次要几秒 ✗ 大区域养不起 ✗）：
            #   ① 还没悬停：只看菜单**第一层**那一竖条（一拃宽 ✓ ~2 秒 ✓）
            #   ② 悬停之后：只看**子菜单**那一竖条（x+110~+620 ✓）
            # 菜单到底开哪侧**不猜死** ✗（猜错过两次了 ✓）：
            #   贴右边缘（生产/刷怪窗那排）时它会**翻到左边** ✗ ——
            #   先按"有地方的那侧"读 ✓ 读空就自动换另一侧再读 ✓（p1_flip_tried ✓）
            if sub_tries:
                rx0, rx1 = max(0, x + 110), min(w, x + 620)
            else:
                want_left = x > w - 340
                if p1_flip_tried:
                    want_left = not want_left          # 换边再读 ✓
                if want_left:
                    rx0, rx1 = max(0, x - 340), min(w, x + 20)
                else:
                    rx0, rx1 = max(0, x - 20), min(w, x + 340)
            if y > h - 440:
                ry0, ry1 = max(0, y - 390), min(h, y + 44)
            else:
                ry0, ry1 = max(0, y - 44), min(h, y + 390)
            items_raw = None
            # **放大再 OCR** ✗：菜单字太小，实测数字 **7 会认成 5** ✗
            #（"点中 50km内"结果船跳了 70 ✗ 的血案 ✓）。
            # 只有**读距离**才需要放大 ✗；环绕那种只认汉字的不用 ✗（省 1~2 秒 ✓）
            zoom = 1.0 if pick == "orbit" else 1.5
            sub = view.image[ry0:ry1, rx0:rx1]
            if not sub.size:
                items = []
            elif zoom != 1.0:
                big = cv2.resize(sub, None, fx=zoom, fy=zoom,
                                 interpolation=cv2.INTER_CUBIC)
                items = [(t, s, (int(b[0] / zoom), int(b[1] / zoom),
                                 int(b[2] / zoom), int(b[3] / zoom)))
                         for t, s, b in self.ocr.read(big)]
            else:
                items = self.ocr.read(view.image, region=(rx0, ry0, rx1, ry1))
            if getattr(self, "_menu_shot_n", 0) < 6:      # 诊断落盘：每次会话最多六张 ✓
                n = getattr(self, "_menu_shot_n", 0) + 1
                self._menu_shot_n = n
                ts = time.strftime("%Y%m%d_%H%M%S")
                try:
                    p = self.profile_dir / "yolo" / f"menu_shot_{ts}_{n}.png"
                    cv2.imwrite(str(p), view.image)
                    (self.profile_dir / "yolo" / f"menu_ocr_{ts}_{n}.txt").write_text(
                        "\n".join(f"{t}\t{b}" for t, _s, b in items), encoding="utf-8")
                    self.say(f"  （诊断存图 {p.name} ✓ —— 读不出菜单时拿它破案 ✓）")
                except Exception:
                    pass
            rows: list[list] = []
            for t, _s, b in items:
                by1 = ry0 + b[1]
                placed = False
                for row in rows:
                    if abs(row[0][0] - by1) <= 12:        # 同一行（y 相近 ✓）
                        row.append((by1, t, b))
                        placed = True
                        break
                if not placed:
                    rows.append([(by1, t, b)])
            # 目标距离（km）：刷怪 = 默认跃迁距离（60 ✓）；跑路 = 0 ✓
            want_km = 0.0 if pick == "warp_0m" else float(
                getattr(self.settings, "默认跃迁距离_km", 60.0))
            cands = []
            parent = None
            for row in rows:
                row.sort(key=lambda c: c[2][0])           # 行内按 x ✓
                flat = "".join(c[1] for c in row).replace(" ", "").replace("　", "")
                if pick == "orbit":
                    # 用户："直接点击环绕就可以" ✓ —— 认「环绕」那行，
                    # 点它**自己那块**（取最上面的 ✓），子菜单那套不掺和 ✗
                    if "环绕" in flat:
                        y_top = min(c[0] for c in row)
                        hit_t, hit_b = next(
                            ((t2, bx) for _y, t2, bx in row if "环绕" in t2),
                            (flat, row[0][2]))
                        cands.append((y_top, hit_t,
                                      rx0 + hit_b[0], rx0 + hit_b[2],
                                      ry0 + (hit_b[1] + hit_b[3]) // 2))
                    continue
                if pick == "lock":
                    # 用户实测（2026-10-19 真打）：**总览单击 = 只是选中** ✗
                    # 锁定只在右键菜单里 ✓（「锁定目标」✓；已锁的会显示「解锁」✗ 不匹配 ✓）
                    if "锁定" in flat:
                        y_top = min(c[0] for c in row)
                        hit_t, hit_b = next(
                            ((t2, bx) for _y, t2, bx in row if "锁定" in t2),
                            (flat, row[0][2]))
                        cands.append((y_top, hit_t,
                                      rx0 + hit_b[0], rx0 + hit_b[2],
                                      ry0 + (hit_b[1] + hit_b[3]) // 2))
                    continue
                # **实测血案** ✗：右键落点是随机的 -> 菜单有时开在偏右 ✗ ->
                # OCR 区域里混进左侧没被菜单盖住的**扫描器文字** ✗，
                # 和菜单项并成同一行 -> 整行变成 "若岩跃迁至》>" 这种 ✗
                # 所以判断用**包含**（"跃迁至" in flat ✓）而不是"以它开头" ✗✗
                warp_word = "跃迁至" in flat
                dm = re.search(r"(\d[\d.,]*)\s*(au|km|k|m)", flat, re.I)
                unit = dm.group(2).lower() if dm else ""
                if dm is None or unit in ("au", "k"):
                    if warp_word:
                        parent = parent or row           # 子菜单父项（没有距离 ✗）
                    continue
                # 只认：「跃迁至…」直接项 ✓ / 子菜单里带"内"的距离项（"10km内" ✓）
                sub_item = re.search(r"\d[\d.,]*(au|km|k|m)内", flat, re.I) is not None
                if not (warp_word or (sub_tries > 0 and sub_item)):
                    continue
                try:
                    val = float(dm.group(1).replace(",", ""))
                except ValueError:
                    continue
                km = val / 1000.0 if unit == "m" else val
                if abs(km - want_km) > 0.01:
                    continue      # **距离不正好相等 = 不点** ✗（防点到 10km 这种 ✗✗）
                # 点击要落在**带 km/m 距离那块**上（背景行有时也有数字 ✗），
                # 日志也报**那一块自己的文字**（整行常混着背景字 ✗ 看着乱 ✗）
                # 注意解包：(by1, 文字, 框) —— y 在最前 ✗
                hit_t, hit_b = next(
                    ((t2, bx) for _y, t2, bx in row
                     if re.search(r"\d[\d.,]*\s*(km|m)", t2, re.I)),
                    next(((t2, bx) for _y, t2, bx in row
                          if re.search(r"\d", t2)), (flat, row[0][2])))
                y_top = min(c[0] for c in row)
                cands.append((y_top, hit_t,
                              rx0 + hit_b[0], rx0 + hit_b[2],
                              ry0 + (hit_b[1] + hit_b[3]) // 2))
            if cands:
                cands.sort(key=lambda c: c[0])             # 最上面的 ✓
                self.say("  候选：" + " | ".join(c[1] for c in cands[:4]))
                _t, flat, xl, xr, ymid = cands[0]
                human_move_to(self.km(), *self.client.to_screen((xl + xr) // 2, ymid),
                              tolerance=5, rng=self.rng)
                self.km().move_to(*self.client.to_screen((xl + xr) // 2, ymid))
                human_click(self.km(), rng=self.rng)
                time.sleep(self.rng.uniform(0.35, 0.85))
                self.say(f"  菜单点中：{flat!r} ✓")
                return True
            if not sub_tries and not p1_flip_tried and parent is None:
                # 第一层这一侧除了背景字啥都没有 ✗ -> **换另一侧再读一轮** ✓
                p1_flip_tried = True
                self.say("  这一侧没扫到菜单 —— 换另一侧再读 ✓")
                continue
            if parent is not None and sub_tries < 2:
                # 实测：**悬停**「跃迁至▶」会弹出子菜单 ✓（别点 ✗ —— 点有时会把
                # 整个菜单点没 ✗）；悬停后没看到子菜单就再悬一次 ✓（最多两次 ✓）
                sub_tries += 1
                xl = min(rx0 + c[2][0] for c in parent)
                xr = max(rx0 + c[2][2] for c in parent)
                ymid = ry0 + (min(c[2][1] for c in parent)
                              + max(c[2][3] for c in parent)) // 2
                self.say("  直项里没有 —— **悬停**带 ▶ 的那一项，等子菜单 ✓")
                human_move_to(self.km(), *self.client.to_screen((xl + xr) // 2, ymid),
                              tolerance=5, rng=self.rng)
                # **稳住爪子** ✗：拟人移动的收尾有 1~5px 抖动 ✗ ——
                # 实测：停在菜单项**边缘**上会开一下又收 ✗（用户："鼠标在里面闪" ✓），
                # 抓帧永远抓到"收着"的瞬间 ✗。补一记精确落点（闭环 ≤2px ✓）
                self.km().move_to(*self.client.to_screen((xl + xr) // 2, ymid))
                time.sleep(0.7)
                continue
            time.sleep(0.15)
        if pick == "warp_default":
            self.alarm("菜单里没有和「默认跃迁距离」一致的距离项 ✗ —— "
                       "先在游戏里：右键 -> 跃迁至 ▶ -> 设置默认距离 ✓")
        elif pick == "orbit":
            self.say("  菜单里没读到「环绕」项 ✗（菜单没弹出来？）")
        elif pick == "lock":
            self.say("  菜单里没读到「锁定」项 ✗（菜单没弹出来？）")
        else:
            self.say("  菜单里没读到「跃迁至0m内」✗（菜单没弹出来 / 被挡了？）")
        return False

    def warp_to_anomaly(self, rec_or_row) -> bool:
        """点那一行（选中）-> 右键 -> **按文字点「跃迁至…」**（= 你设的默认距离 60 km ✓）

        动手前先核对"这个点真的能送到游戏"（``is_clickable`` ✓）——
        被别的窗口挡住时点击会**静默失效** ✗（实测踩过 ✓）

        .. note::
           菜单项**读文字挑**（不靠模板 ✗ —— 治"模板过期"的老毛病 ✓）；
           跑路/安全点要的是「跃迁至 0 m 内」✗（走 ``pick="warp_0m"`` ✓）
        """
        row = rec_or_row if isinstance(rec_or_row, ScanRow) else self.row_box(rec_or_row)
        self.release_all()                  # 跃迁前先全松 ✓（防 Ctrl 卡着 ✗）
        with self.focus():
            time.sleep(0.35)
            cx = (row.x1 + row.x2) // 2
            cy = (row.top + row.bottom) // 2
            if not is_clickable(self.client, cx, cy):
                raise RuntimeError("那一行点不到（被别的窗口挡了？）—— 不跳 ✗")
            self.say("单击目标那一行（选中 ✓）…")
            click_row(self.client, self.km(), row, rng=self.rng)
            human_pause(self.rng, (0.25, 0.5))
            self.say("右键 -> 找「跃迁至…」（默认距离 ✓）…")
            self._right_click_at(cx, cy)
            ok = self.click_menu_text(x=cx, y=cy, pick="warp_default")
            if not ok:
                # 没读到菜单 ✗ -> **点空白**收掉（不是 Esc ✗！！EVE 没菜单时
                # Esc 会弹系统菜单 ✗ 就是这个坑）-> 右键再来一次 ✓
                self.close_menu_safe()
                self.say("再试一次：重开菜单 ✓")
                self._right_click_at(cx, cy)
                ok = self.click_menu_text(x=cx, y=cy, pick="warp_default")
            if not ok:
                return False
            return self._verify_warp(rec_or_row)

    def _verify_warp(self, rec_or_row, *, tries: int = 4) -> bool:
        """**快速看一眼** HUD 有没有跃迁迹象 ✓ —— **不阻塞** ✓（交给落地检测 ✓）

        用户："识别落地太慢" ✓ —— 实测**转向（align）可能几十秒** ✗：
        老办法在这里死等扫描器 = 把整段飞行耗光 ✗✗（2026-10-20 00:13 那发
        光"验证"就花了 42 秒 ✗，船都到了才验证完 ✗）。
        现在：最多 ~5 秒找迹象 ✓；没看到就直接往下走（开防御装备 ✓），
        由 :meth:`wait_landing` 用**速度 / 距离**继续确认 ✓ —— 它本来就在等 ✓。
        （点击本身失败在 ``warp_to_anomaly`` 已经拦住了 ✓ 不会假装成功 ✗）
        """
        for _ in range(tries):
            time.sleep(0.6)
            try:
                warping, text, _d = self.hud_status()
            except Exception:
                warping, text = False, ""
            if warping:
                self.say(f"   ✅ 验证：HUD「{text[:24]}」—— **船在跳** ✓")
                return True
            try:
                if self.hud_speed()[1] == "au/s":
                    self.say("   ✅ 验证：HUD 速度 AU/s —— **船在跳** ✓")
                    return True
            except Exception:
                pass
        self.say("   （HUD 还没显示跃迁 —— 多半在转向 ✓ 交给落地检测继续验证 ✓）")
        return True

    def escape(self, *, no_escape: bool = False) -> bool:
        """应急：**收机（按一下）-> 立刻跑** ✓ —— **不等无人机** ✗

        用户（2026-10-19）："如果有敌对出现在总览直接跃迁走**不管无人机**" ✓
        （前天"等全回舱"那条作废 ✗ —— 命比无人机值钱：键照按 ✓ 但绝不等 ✓）

        跑路三级：
            ① 「安全点」窗口那一行（读文字挑 ✓）
            ② 「友军」窗里**最近的一栋建筑**（读文字挑 ✓ 星门跳过 ✗）
            ③ 「跃迁」窗里**最近的建筑**（用户："没有自动跃迁到建筑" ✓ ——
               友军窗空的时候靠它 ✓ 星门跳过 ✗、贴脸的（<1000km）跳过 ✗）

        每一级都是：右键那一行 -> **读文字点「跃迁至 0m」** ✓ -> **状态确认**（跃迁字样 / AU/s ✓）
        """
        self.recall_drones()
        self.release_all()                  # 跑路前先全松 ✓（防修饰键卡着 ✗）
        if no_escape:
            self.alarm("不跑路（no_escape）—— 自己判断 ✗")
            return False
        self.say("收到危险 —— 无人机不管了，**立刻跑** ✗（用户：敌对出现就直接跃迁 ✓）")

        def warp_row(row: ScanRow) -> bool:
            """右键这一行 -> 读文字点「跃迁至 0m」✓ -> **确认真起跳** ✓"""
            cx = (row.x1 + row.x2) // 2
            cy = (row.top + row.bottom) // 2
            self._right_click_at(cx, cy)
            if not self.click_menu_text(x=cx, y=cy, pick="warp_0m"):
                return False
            # 点了得**真跳** ✗：状态区出现跃迁字样 / 速度 AU/s ✓ 都算
            for _ in range(8):
                time.sleep(0.8)
                try:
                    if self.is_warping():
                        self.say("   ✅ 状态确认：跃迁 ✓ 船真走了 ✓")
                        return True
                except Exception:
                    pass
                try:
                    if self.hud_speed()[1] == "au/s":
                        self.say("   ✅ 状态确认：速度 AU/s ✓ 船真走了 ✓")
                        return True
                except Exception:
                    pass
            self.say("   ⚠️ 点完了但没看到跃迁迹象 —— 当没跳成 ⚠")
            return False

        with self.focus():
            human_pause(self.rng, (0.2, 0.4))
            self.say("跑路①：读「安全点」窗，右键那一行…")
            row = None
            try:
                box = self._win_box("safespot", "安全点")
                x1, y1 = box[0], box[1]
                items = self.ocr.read(self.grab(), region=tuple(box))
                picks = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
                         for t, s, b in items if "安全点" in t]
                # 标题在最上面（"安全点（danzifeidudu1）[1]" ✗）——
                # 取**最靠下**的那个 = 列表里的行 ✓（实测：标题 y≈11 / 行 y≈58 ✓）
                pick = max(picks, key=lambda c: c[2][1]) if picks else None
                if pick is not None:
                    _tp, _sp, b = pick
                    row = ScanRow(index=0, top=(b[1] + b[3]) // 2 - 6,
                                  bottom=(b[1] + b[3]) // 2 + 6,
                                  x1=b[0], x2=b[2])
                    self.say(f"   瞄到：{_tp!r} ✓")
            except Exception as exc:
                self.say(f"   （读安全点窗失败：{exc} ✗）")
            if row is None:
                self.say("   安全点窗里没读到行 ✗（窗关着？）—— 换友军窗 ✓")
            if row is not None and warp_row(row):
                self.say("✅ 跃迁指令已发（安全点）")
                return True

        # 没点到 -> **点空白**关菜单（不是 Esc ✗！）-> 读友军窗挑最近的建筑
        self.close_menu_safe()
        with self.focus():
            self.say("跑路②：读「友军」窗的文字，挑最近的建筑（星门跳过 ✗）…")
            try:
                frows = self.friendly_rows()
            except Exception as exc:
                self.say(f"   读友军窗失败（{exc}）—— 看「跃迁」窗 ✓")
                frows = []
            cand = [r for r in frows if "星门" not in r["文本"]]
            if cand:
                r0 = cand[0]
                b = r0["框"]
                mid = (b[1] + b[3]) // 2
                row = ScanRow(index=0, top=mid - 6, bottom=mid + 6,
                              x1=b[0], x2=b[2])
                self.say(f"   最近建筑：{r0['距离']} {r0['文本'][:24]} ✓")
                if warp_row(row):
                    self.say("✅ 跃迁指令已发（友军窗最近的建筑）")
                    return True
                self.say("   友军窗那条没点到 ✗ —— 看「跃迁」窗 ✓")
            elif frows:
                self.say(f"   友军窗里只有星门（{len(frows)} 条 ✗）—— 看「跃迁」窗 ✓")
            else:
                self.say("   友军窗里是空的 ✗ —— 看「跃迁」窗 ✓")

        # ③ 「跃迁」窗里的**建筑**（用户："没有自动跃迁到建筑" ✓）
        self.close_menu_safe()
        with self.focus():
            self.say("跑路③：读「跃迁」窗，挑最近的建筑（星门跳过 ✗）…")
            try:
                rows = self._table_rows(self._win_box("warpwin", "跃迁窗口"))
            except Exception as exc:
                self.alarm(f"读「跃迁」窗失败（{exc}）—— **手动跳** ✗")
                return False
            cand = [r for r in rows if "星门" not in r["文本"]]
            # 贴脸的（< 1000 km）跳了也不动 ✗ —— 先挑远一点的 ✓
            far = [r for r in cand
                   if anomalies.distance_au(str(r["距离"])) > 0.0067]
            cand = far or cand
            if not cand:
                self.alarm(f"「跃迁」窗里没有能跳的建筑（{len(rows)} 行 ✗）—— **手动跳** ✗")
                return False
            r0 = cand[0]
            b = r0["框"]
            mid = (b[1] + b[3]) // 2
            row = ScanRow(index=0, top=mid - 6, bottom=mid + 6,
                          x1=b[0], x2=b[2])
            self.say(f"   最近目标：{r0['距离']} {r0['文本'][:24]} ✓")
            if warp_row(row):
                self.say("✅ 跃迁指令已发（「跃迁」窗最近的建筑）")
                return True
            self.alarm("建筑那条也没点到 —— **手动跳** ✗")
            return False

    # ================= 挑目标 / 等（监视）=================

    def pick_anomaly(self, *, attempts: int = 3, press_allowed: bool = True) -> dict | None:
        """读扫描器 -> 挑**最近的**要刷的那种 ✓（没有就重扫重试 ✓）

        :param press_allowed: ``False`` = 演练模式，**不按重扫键** ✗
        :return: 选中的条目（dict ✓）或 ``None``（这轮没得刷 ✓）
        """
        for attempt in range(1, attempts + 1):
            if self.should_stop is not None and self.should_stop():
                self.say("被要求停下 —— 不挑目标了 ✓")
                return None
            rows = self.read_anomalies()
            keepers = sorted((r for r in rows if r["keep"]),
                             key=lambda r: anomalies.distance_au(r["距离"]))
            if keepers:
                t = keepers[0]
                self.say(f"目标：{t['距离']:<10} {t['ID']:<8} {t['名字']}"
                         f"    （读到 {len(rows)} 条 / 要刷的 {len(keepers)} 个）")
                return t
            self.say(f"扫描器里没有要刷的异常（读到 {len(rows)} 条）")
            if attempt >= attempts:
                break
            if press_allowed and self.rescan():
                time.sleep(8.0)
            elif press_allowed:
                wait = float(getattr(self.settings, "没有目标等待秒数", 60.0))
                self.say(f"→ 没配「重扫热键」—— 等 {wait:g} 秒再读一遍")
                time.sleep(wait)
            else:
                self.say("→ 演练：不按键、不等待 ✓")
                break
        return None

    def watch(self, seconds: float, *, what: str, red_interval: float | None = None,
              mod_check=None, on_mod_off=None, mod_interval: float | None = None,
              stop_when=None, tick=None, stop_after: float = 20.0,
              stop_interval: float = 6.0) -> str:
        """等 ``seconds`` 秒，**顺便一直盯着** ✓ -> ``"done"`` / ``"red"`` / ``"cancelled"``

        * 每 ``red_interval`` 秒看一次本地（红名 -> 立刻返回 ``"red"`` ✓）
          —— 不动键鼠 ✓ 抓屏能穿透遮挡 ✓ 不必抢焦点 ✓
        * 给了 ``mod_check`` 就每 ``mod_interval`` 秒复查一次装备 ——
          掉了就报警 + 调 ``on_mod_off()`` 重开 ✓（然后接着等 ✓）
        * 给了 ``stop_when`` 就每 ``stop_interval`` 秒问一次"结束了吗" ✓ ——
          返回 True 就**提前收工** ✓；``stop_after`` 之前不问 ✓
          （默认 20 秒后才许判结束 ✗ —— 防落地瞬间窗口还没刷出来就误判 ✓；
          落地检测 :meth:`wait_landing` 会调小这两个值 ✓）
        * 给了 ``tick`` 就每 6 秒顺手跑一下 ✓（刷怪用它在"无人机空闲"时
          主动锁定 + 派机攻击 ✓；不动键鼠的轮次它自己会跳过 ✓）
        * 设了 :attr:`should_stop` 且它返回 ``True`` -> 立刻返回 ``"cancelled"`` ✓
        """
        if red_interval is None:
            red_interval = float(getattr(self.settings, "红名检查间隔", 1.0))
        if mod_interval is None:
            mod_interval = float(getattr(self.settings, "装备复查秒数", 60.0))
        t0 = time.monotonic()
        t_red = t0
        t_mod = t0 + mod_interval
        t_log = t0 + 30
        t_stop = t0 + stop_after               # 至少等这么久才许判"结束" ✓
        t_tick = t0 + 6.0                        # 顺手动作（补锁之类 ✓）
        t_hostile = t0 + 2.0                     # 敌对总览窗（没建窗就自动跳过 ✓）
        self.say(f"等 {seconds:g} 秒（{what}）—— 期间每 {red_interval:g} 秒看一眼本地 ✓")
        while True:
            if self.should_stop is not None and self.should_stop():
                self.say(f"被要求停下（{what}）✓")
                return "cancelled"
            now = time.monotonic()
            left = t0 + seconds - now
            if left <= 0:
                return "done"
            if now >= t_hostile:
                t_hostile = now + float(getattr(self.settings, "敌对检查间隔", 5.0))
                try:
                    n = self.hostiles_on_grid()
                except Exception:
                    n = None
                if n:
                    self.alarm(f"⚠️ 敌对总览里有人了（{n} 行）—— **立刻跑** ✗")
                    return "red"                 # 和本地红名同款待遇：跑路 ✓
            if tick is not None and now >= t_tick:
                t_tick = now + 6.0
                try:
                    tick()
                except Exception as exc:
                    self.say(f"⚠️ 顺手动作失败（{exc}）—— 稍后再试")
            if stop_when is not None and now >= t_stop:
                t_stop = now + stop_interval
                try:
                    if stop_when():
                        self.say(f"  {what}：结束了 ✓ —— 提前收工 ✓")
                        return "done"
                except Exception as exc:
                    self.say(f"⚠️ 结束检测失败（{exc}）—— 稍后再看")
            if mod_check is not None and now >= t_mod:
                t_mod = now + mod_interval
                try:
                    off = mod_check()
                except Exception as exc:
                    self.say(f"⚠️ 复查装备失败（{exc}）")
                    off = []
                if off and on_mod_off is not None:
                    self.alarm(f"防御装备掉了（{'、'.join(off)}）—— 重开 ✗")
                    on_mod_off()
                continue
            if now >= t_red:
                t_red = now + red_interval
                try:
                    rows = self.enemies_in_local()
                except Exception as exc:
                    self.say(f"⚠️ 看本地失败（{exc}）—— 稍后再看")
                    rows = []
                if rows:
                    total = sum(b - a + 1 for a, b, _ in rows)
                    self.alarm(f"本地出现红名！{len(rows)} 段红色（共 {total} 行扫描线）")
                    return "red"
            if now >= t_log:
                self.say(f"  （{what}还剩 {max(0.0, left):.0f} 秒）")
                t_log = now + 60
            time.sleep(0.25)

    def wait_landing(self, timeout: float, *, what: str = "跃迁在途 + 落地",
                     assume_warping: bool = False) -> str:
        """等落地：**判据 = HUD 距离 <= 50 km / 速度 <= 50 m/s** ✓ —— ``timeout`` 只是上限 ✓

        实测原文（2026-10-19）::

            跃迁引擎启动…距离：5.39au   -> 在飞 ✓
            跃迁引擎启动…距离：29.613km -> **<=50km = 落地 ✓**（用户口径 ✓）
            落地后「跃迁引擎启动」还可能挂着 ✗ 所以**不看"跃迁"两个字** ✗

        :param assume_warping: 调用方**已经点了跃迁** ✓（菜单点中 ✓）——
            本方法自己再确认"有没有真的动起来" ✓（速度 >100 m/s / AU/s ✓），
            然后才认落地 ✓；一直没动 -> ``"no_warp"`` ✗（绝不假装成功 ✗）。

        判据（谁先满足用谁 ✓）：
            ① 距离 `距离：X` <= ``settings.落地距离阈值_km``（默认 50 ✓）
            ② **动过之后**速度 m/s <= ``settings.落地速度阈值``（默认 50 ✓）连续两次
            ③ 速度单位 AU/s -> m/s（纯像素比对 ≈1ms ✓）
            ④ 都读不到 -> 等满 ``timeout``；还在跃迁就自动加时（硬上限 +90 秒 ✓）
        期间照旧：本地红名每 1 秒 ✓ 敌对窗每 5 秒 ✓（红 -> ``"red"`` ✓）
        """
        red_interval = float(getattr(self.settings, "红名检查间隔", 1.0))
        hostile_interval = float(getattr(self.settings, "敌对检查间隔", 5.0))
        land_speed = float(getattr(self.settings, "落地速度阈值", 50.0))
        land_dist = float(getattr(self.settings, "落地距离阈值_km", 50.0))
        t0 = time.monotonic()
        t_red = t0
        t_hostile = t0 + 2.0
        t_log = t0 + 30.0
        seen_warp = bool(assume_warping)
        seen_moving = False
        warned_tunnel = False
        stopped = 0
        au_seen = False
        last_unit_logged = ""
        last_state = None
        last_speed: tuple[float | None, str] = (None, "")
        cap = timeout + 90.0                 # 真在跃迁时允许加时到这个硬上限 ✓
        self.say(f"等落地（最多 {timeout:g} 秒 ✓ 判据：状态变 <50km 或速度<={land_speed:g} ✓）"
                 f" —— 期间盯本地 ✓")
        while True:
            if self.should_stop is not None and self.should_stop():
                self.say("被要求停下（等落地）✓")
                return "cancelled"
            now = time.monotonic()
            elapsed = now - t0
            # ---- 危险检查（红名 1 秒 / 敌对窗 5 秒 ✓）----
            if now >= t_hostile:
                t_hostile = now + hostile_interval
                try:
                    n = self.hostiles_on_grid()
                except Exception:
                    n = None
                if n:
                    self.alarm(f"⚠️ 敌对总览里有人了（{n} 行）—— **立刻跑** ✗")
                    return "red"
            if now >= t_red:
                t_red = now + red_interval
                try:
                    rows = self.enemies_in_local()
                except Exception as exc:
                    self.say(f"⚠️ 看本地失败（{exc}）—— 稍后再看")
                    rows = []
                if rows:
                    total = sum(b - a + 1 for a, b, _ in rows)
                    self.alarm(f"本地出现红名！{len(rows)} 段红色（共 {total} 行扫描线）")
                    return "red"
            # ---- 状态 + 距离（缓存 ✓）+ 速度（接近终点才读 ✓ 省 OCR ✓）----
            try:
                warping, state_text, dist_km = self.hud_status()
            except Exception as exc:
                self.say(f"⚠️ 读 HUD 状态失败（{exc}）—— 稍后再看")
                warping, state_text, dist_km = False, "", None
            if state_text != last_state:
                if state_text:
                    self.say(f"   HUD 状态：'{state_text}'")
                last_state = state_text
            if warping and not seen_warp:
                seen_warp = True
                self.say("   HUD：出现跃迁字样 ✓ —— 盯「距离 <= "
                         f"{land_dist:g}km」/ 速度 ✓")
            # 速度**单位**：纯像素比对 ✓（AU/s -> m/s = 跃迁结束 ✓ ≈1ms ✓）
            fast_unit = None
            try:
                fast_unit = self.speed_unit_fast()
            except Exception:
                fast_unit = None
            if fast_unit == "au/s":
                au_seen = True
                seen_moving = True
            elif fast_unit == "m/s" and (au_seen or last_speed[1] == "au/s"):
                self.say("   ✅ 落地确认：速度单位 AU/s -> m/s ✓"
                         "（像素比对 ≈1ms ✓ 直接放无人机 ✓）")
                return "done"
            speed, unit = last_speed
            near = dist_km is None or dist_km <= land_dist * 4
            if ((not warping) or near) and fast_unit != "au/s":
                try:
                    speed, unit = self.hud_speed()
                except Exception as exc:
                    self.say(f"⚠️ 读速度失败（{exc}）—— 稍后再看")
                    speed, unit = None, ""
                last_speed = (speed, unit)
                if unit and unit != last_unit_logged:
                    last_unit_logged = unit
                    self.say(f"   HUD 速度：{speed if speed is not None else '?'} {unit} ✓")
                if unit == "au/s":
                    au_seen = True
                    seen_moving = True
                    if not seen_warp:
                        seen_warp = True
                        self.say("   HUD：速度 AU/s ✓ —— 还在跃迁 ✓")
                elif unit == "m/s" and speed is not None and speed > 100.0:
                    seen_moving = True          # 转向加速也算"动了" ✓
            # 判据 ①：距离 <= 落地距离阈值 ✓ —— **但还在跃迁通道里不算** ✗
            # （实测 2026-10-20：HUD 的"距跃迁通道终点距离：6.12km" = 还在通道里 ✗，
            #   这时候放无人机 / 右键全被游戏吃掉 ✗✗）
            if dist_km is not None and dist_km <= land_dist:
                in_tunnel = ("跃迁通道" in state_text
                             or fast_unit == "au/s" or last_speed[1] == "au/s")
                if not in_tunnel:
                    shown = f"{dist_km:.3g} km"
                    self.say(f"   ✅ 落地确认：距离 {shown} <= {land_dist:g} km ✓"
                             f"（比上限早 {timeout - elapsed:.0f} 秒 ✓）")
                    time.sleep(0.6)          # 出通道的收尾 ✓
                    return "done"
                if not warned_tunnel:
                    warned_tunnel = True
                    self.say(f"   距离 {dist_km:.3g} km —— 还在跃迁通道里 ✗ "
                             f"等速度出来再算落地 ✓")
            # 判据 ②：动过之后（或等够 15 秒已经停稳 ✓），速度 <= 阈值 连续两次 ✓
            if (seen_moving or elapsed >= 15.0) and unit == "m/s" \
                    and speed is not None and speed <= land_speed:
                stopped += 1
                if stopped >= 2:
                    note = "" if seen_moving else "（没看到跃迁过程，但船已停稳 ✓）"
                    self.say(f"   ✅ 落地确认：速度 {speed:g} m/s"
                             f"（<= {land_speed:g} ✓{note} 比上限早 {timeout - elapsed:.0f} 秒 ✓）")
                    return "done"
            else:
                stopped = 0
            # ---- 超时：还在跃迁就加时 ✓；**压根没动 = 不算跳成** ✗ ----
            if elapsed >= timeout:
                still_warping = warping or last_speed[1] == "au/s"
                if seen_moving and still_warping and timeout < cap:
                    timeout += 15.0
                    self.say(f"   跃迁还没完 —— 上限加 15 秒 ✓（到 {timeout:g} 秒）")
                elif not seen_moving:
                    self.alarm(f"⚠️ {timeout:g} 秒**没看到船动起来**（速度/距离都没变 ✗）"
                               f"—— 这轮不算跳成 ✗")
                    self._dump_hud("nowarp")
                    return "no_warp"
                else:
                    self.say(f"   等满 {timeout:g} 秒 —— 按落地处理（兜底 ✓"
                             f" 最后状态：'{last_state}' 速度：{last_speed[0]} {last_speed[1]}）")
                    self._dump_hud("timeout")
                    return "done"
            if now >= t_log:
                self.say(f"  （等落地还剩 {max(0.0, timeout - elapsed):.0f} 秒）")
                t_log = now + 60
            time.sleep(0.25)

    def _dump_hud(self, tag: str) -> None:
        """落地判据没读到时存一张 HUD 诊断图 ✓（状态 + 速度 一起裁 ✓）"""
        try:
            x1, y1, x2, y2 = self._region(
                "hud_state", getattr(self.settings, "环绕中区域", (860, 720, 1080, 810)))
            vx1, vy1, vx2, vy2 = self._region(
                "hud_speed", getattr(self.settings, "速度区域", (930, 970, 1000, 1000)))
            img = self.grab()
            crop = img[min(y1, vy1):max(y2, vy2), min(x1, vx1):max(x2, vx2)]
            p = self.profile_dir / "yolo" / f"hud_{tag}_{time.strftime('%H%M%S')}.png"
            p.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(p), crop)
            self.say(f"   （诊断存图 {p.name} ✓ 拿它破案 ✓）")
        except Exception:
            pass

    # ================= 预检 =================

    def preflight(self) -> dict:
        """预检（**只读** ✓）：窗口 / 扫描器 / 装备 -> 摘要 ✓"""
        first = self._windows is None
        wins = self.windows()          # 有缓存就用缓存 ✓（不再每次现场认 ✗）
        if not first:
            self.say("（窗口位置沿用上次 ✓ 快 ✓ —— 要重新认就重启面板 ✓）")
        got = [winfind.CLASS_CN.get(c, c) for c in winfind.CLASSES
               if c in wins]
        missing = [winfind.CLASS_CN.get(c, c) for c in winfind.CLASSES
                   if c not in wins]
        self.say(f"窗口 {len(got)}/{len(winfind.CLASSES)}：" + "、".join(got))
        if missing:
            optional = {"生产（残骸）", "安全点"}
            if set(missing) <= optional:
                why = []
                if "生产（残骸）" in missing:
                    why.append("「生产」关着很正常 ✓ 要看残骸时再开 ✓")
                if "安全点" in missing:
                    why.append("「安全点」关着也正常 ✓ 跑路有友军/跃迁窗兜底 ✓")
                self.say("   （没认到 " + "；".join(why) + "）")
            else:
                pages = {"刷怪(总览)", "友军(总览)"}
                if set(missing) <= pages and (pages & set(got)):
                    self.say(f"   （没认到 {'、'.join(missing)} —— 那是**同一扇总览窗**的另一页，"
                             f"一次只显示一页，很正常 ✓）")
                else:
                    self.say(f"⚠️ 没认到：{'、'.join(missing)}"
                             f"（关着？被压住？布局变了要重跑训练 ✓）")

        # ---- 界面档案（通用格式 ✓）：窗口 ✓ + 固定区域 ✓ 一起落盘 ✓ ----
        prof = self.profile
        for name, default in (
            ("hud_state", getattr(self.settings, "环绕中区域", (860, 720, 1080, 810))),
            ("hud_speed", getattr(self.settings, "速度区域", (930, 970, 1000, 1000))),
            ("lock_icon", getattr(self.settings, "锁定图标区域", (1540, 24, 1730, 230))),
            ("hostile", getattr(self.settings, "敌对视窗区域", ())),
        ):
            if default and len(default) == 4:
                prof.set_rect("regions", name, tuple(int(v) for v in default))
        prof.save()
        self.say(f"界面档案：{prof.path.name} ✓（通用格式 v{PROFILE_VERSION} ✓ "
                 f"{prof.viewport[0]}x{prof.viewport[1]} ✓ "
                 f"角色：{prof.character or '—'} ✓）")

        rows = self.read_anomalies()
        keepers = sorted((r for r in rows if r["keep"]),
                         key=lambda r: anomalies.distance_au(r["距离"]))
        self.say(f"扫描器读到 {len(rows)} 条，要刷的有 {len(keepers)} 个：")
        for i, r in enumerate(keepers[:5]):
            self.say(f"   {'★最近' if i == 0 else '     '} {r['距离']:<10} "
                     f"{r['ID']:<8} {r['名字']}")
        if len(keepers) > 5:
            self.say(f"   …… 还有 {len(keepers) - 5} 个")

        st = self.module_status()
        for i, d in enumerate(st):
            self.say(f"   装备#{i + 1}  峰值 {d['peak']:>4d}px / 波动 {d['spread']:>3d}px  "
                     f"{'开着 ✓' if d['on'] else '关着'}   对应键 {d['key']}")

        try:                                   # 友军 = 读「友军」窗的**文字** ✓（不认颜色 ✗）
            frows = self.friendly_rows()
            cand = [r for r in frows if "星门" not in r["文本"]]
            if cand:
                r0 = cand[0]
                self.say(f"   友军/安全建筑：读到 {len(frows)} 条，最近的建筑 "
                         f"{r0['距离']} {r0['文本'][:24]} ✓")
                for r in cand[1:3]:
                    self.say(f"      {r['距离']} {r['文本'][:24]}")
            elif frows:
                self.say(f"   友军/安全建筑：只读到星门（{len(frows)} 条 ✓）")
            else:
                raw = str(getattr(self, "_last_friendly_raw", ""))
                if "没有发现任何东西" in raw:
                    self.say("   友军/安全建筑：**友军窗是空的** ✓"
                             "（窗里写着「没有发现任何东西」—— 附近没有友军/建筑 ✓）")
                elif raw:
                    self.say(f"   友军/安全建筑：读到的框**不像友军窗** ✗"
                             f"（读到的是：{raw[:30]}）")
                else:
                    self.say("   友军/安全建筑：友军窗里**一个字都没读到** ✗（被挡住了？）")
        except Exception as exc:
            self.say(f"   友军/安全建筑：看不了（{exc}）")

        return {"windows": wins, "rows": rows, "keepers": keepers, "modules": st}


def _default_profile_dir() -> Path:
    """``ui_profiles/``（仓库根下 ✓）"""
    return REPO_DIR / "ui_profiles"
