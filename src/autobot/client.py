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

import base64
import cv2
import json
import numpy as np
import random
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import anomalies, hotkey, hud, ocr as ocr_mod, tint, winfind
from .logfmt import format_prefix, tagged
from .actions import grab_frame
from .human import human_pause
from .jdkey import JDKeyDevice
from .screen_profile import PROFILE_VERSION, ScreenProfile, profile_path
from .site_cooldown import SiteCooldown, site_key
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

_FAST_PICKS = ("warp_default", "warp_0m", "orbit")
"""哪几种菜单项允许走 **⚡ 0 次 OCR 快路** ✓（`_menu_plan` ✓）

* ``warp_default`` / ``warp_0m`` —— 点完有**硬证据**：HUD 出现跃迁字样 ✓（模板 ms 级 ✓）
* ``orbit`` —— 点完也有证据：HUD 出现「环绕中」✓（:meth:`BotClient.is_orbiting_fast` ✓）
* ``align`` / ``lock`` —— **暂时不放进快路** ✗：点完没有便宜又准的验证据 ✓
  （朝向要看船头方向 ✗ / 锁定要看右上角图标 OCR ~1.5 s ✗）——
  宁可多花那 1.5 秒 OCR ✓ 也不盲点 ✗（用户口径：宁可慢，不许点错 ✓）
"""

_HUD_STATE_WORDS = ("环绕", "跃迁", "接近", "停靠", "航行")
"""HUD 状态区里**一定会有**的词 ✓ —— glyph 拼出来的文字**没有这些就不算数** ✓

2026-10-22 12:4x 实弹踩过 ✗：`hud_state_fast()` 只拼出一个 `'m'`（碎字命中 ✓），
调用方（`is_orbiting_fast` ✓）却当"没在环绕" ✗ -> ``keep_orbiting`` 每 3 秒补一发环绕 ✓
-> **日志里一直在重复环绕** ✗（用户："怎么一直在重复环绕" ✓）。
所以：拼出来的文字里**连一个状态词都没有** -> 返回 ``None``（= 不知道 ✓），
调用方退回 OCR（1.4 s ✓ 有 8 秒缓存 ✓）—— 宁可慢一点，也不许瞎判 ✓。
"""

_HUD_SCALES = (1.0, 1.5, 0.66)
"""HUD 状态字的**几个固定档** ✓ —— 不走"猜分辨率 + 阶梯 + 退避"那一套 ✓

为什么单独给：HUD 的字是我们自己裁、自己放大 1.5 倍再认的 ✓，
**不跟分辨率走**（同一个 1920x1032 里它也可能因为 UI 缩放/窗口尺寸变一点点 ✓）。
2026-10-22 12:5x 实测：同一帧上 1.0 只有 0.354 ✓、**1.5 有 0.992** ✓ ——
只试 1.0 就漏 ✓（然后退避 10 秒 ✗ -> 一直是 `None` ✗ -> 每 3 秒补环绕 ✗）。
三档 3 × 几个词 = **几毫秒** ✓，比退避后干等 OCR（1.4 s ✗）划算得多 ✓。
"""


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
        self._orbit_pick = None
        """进这个点后**挑中的环绕残骸** ✓（用户："只识别进点后第一次，后续不做切换" ✓）

        ``None`` = 还没挑 ✓；行 dict = 挑中了（按 ``文本`` 认身份 ✓ 距离会变 ✗）；
        ``False`` = 这个点不绕残骸 ✓（窗空 / 都离异常太远 ✓）。
        跃迁到新点时清空 ✓（:meth:`warp_to_anomaly` ✓）。
        """
        self._site = None
        """这个点**是哪条异常** ✓（``{ID, 名字, 距离}``）—— 用来在扫描器窗里查
        "异常现在离船多远" ✓（:meth:`anomaly_km` ✓）；换点时换掉 ✓。"""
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
        self._cooldown: SiteCooldown | None = None
        """占点冷却表 ✓（"刚才有人，10 分钟内别再进" ✓ 懒加载 ✓）"""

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
            # 2026-10-20：**发三遍** ✓ —— 用户反馈"alt 好像没松开" ✗，
            # 根因是这设备偶发丢"松开"包 ✗，只发一遍不够 ✓
            from .jdkey import release_all as _release_all

            _release_all(self.km(), rounds=3)
            # HID 松不到**系统层**的修饰键 ✓（老版本抢焦点敲过 ALT ✗ / 用户自己按着的 ✓）
            from .window import release_os_modifiers

            release_os_modifiers()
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

    @contextmanager
    def log_ctx(self, tag: str):
        """**给块里的每一行日志自动加 `[标签]` 前缀** ✓（用户："将日志信息标准化" ✓）

        用法::

            with self.log_ctx("菜单"):
                self.say("候选：50km内 ✓")      # -> [菜单] 候选：50km内 ✓

        为什么这么做：全项目几百条 ``say`` ✗ —— 一条条手改前缀既费劲又容易漏 ✗；
        用**上下文**在关键动作外面包一层 ✓，块内所有日志（含 ``alarm`` ✓）自动带前缀 ✓，
        而且**不需要动任何一条文案** ✓（用户要的是"标准化"，不是"重写"✓）。
        嵌套也行 ✓ -> ``[跑路][菜单] …`` ✓。
        """
        stack = getattr(self, "_log_tags", None)
        if stack is None:
            stack = []
            self._log_tags = stack
        stack.append(str(tag))
        try:
            yield
        finally:
            try:
                stack.pop()
            except IndexError:
                pass

    def _log_prefix(self, *, kind: str = "info") -> str:
        """当前标签栈 -> 前缀 ✓（``[外层][内层] `` ✓ 报警时多一个 ``⚠ `` ✓）

        **拼法只在 `logfmt.format_prefix` 里实现一次** ✓ —— 这里只负责递栈 ✓
        （两处各拼一遍，迟早会出现"报警行少个字" ✗）。
        """
        stack = getattr(self, "_log_tags", None) or []
        return format_prefix(stack, kind=kind)

    def say(self, text: str) -> None:
        """带时间戳的一行日志 ✓（在 ``log_ctx`` 块里会自动带 ``[标签]`` 前缀 ✓）"""
        pre = self._log_prefix()
        self.log(f"{time.strftime('%H:%M:%S')}  {pre}{text}")

    def alarm(self, text: str) -> None:
        """报警：控制台加框 + 响铃 ✓（在 ``log_ctx`` 块里会自动带 ``[标签] ⚠ `` ✓）"""
        pre = self._log_prefix(kind="warn")
        line = "!" * 72
        print()
        print(line)
        print(f"  {pre}{text}")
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
        （尤其上一条命令/面板被杀时 ✗）。所以关键动作（跃迁/跑路/锁定/按键）前后
        无脑补一发 ✓：松错没有任何代价 ✓，卡住代价很大 ✗。
        """
        try:
            from .jdkey import release_all as _release_all

            _release_all(self.km(), rounds=2)
        except Exception:
            pass

    @property
    def matcher(self) -> Matcher:
        """菜单模板匹配器（惰性建 ✓）"""
        if self._matcher is None:
            self._matcher = Matcher(str(self.profile_dir), scales=(1.0,))
        return self._matcher

    def _menu_state_path(self):
        """菜单动作记忆存哪 ✓ —— ``ui_profiles/yolo/menu_plan.json`` ✓"""
        return menu_state_path(self.profile_dir)

    def _menu_cache_load(self) -> None:
        """**跨会话自学习** ✓ —— 把上次记住的菜单动作（悬停点/点击点/提示点）读回来 ✓

        用户 2026-10-22 11:4x："**能够自学习嘛**" ✓ —— 原来这套记忆只在**内存**里 ✓，
        面板一重启就清空 ✗ -> 每种菜单又要先 OCR 一次才学会 ✗（1~3 秒 ✓）。
        现在落盘 ✓：重启之后**第一次就用记下的位置** ✓（大地图/UI 没变就不用再学 ✓）；
        位置变了也不怕 ✓：`_menu_present` 会挡住盲点 ✓、失败两次自动退回 OCR ✓ 并作废 ✓。
        """
        if getattr(self, "_menu_cache_loaded", False):
            return
        self._menu_cache_loaded = True
        try:
            data = json.loads(menu_state_path(self.profile_dir).read_text(
                encoding="utf-8")) or {}
        except Exception:
            return
        for attr, key, n in (("_menu_plan", "plan", 4), ("_menu_hint", "hint", 2)):
            if hasattr(self, attr):
                continue
            raw = data.get(key) if isinstance(data, dict) else {}
            out: dict = {}
            for k, v in (raw.items() if isinstance(raw, dict) else ()):
                try:
                    t = tuple(float(x) for x in v)
                except Exception:
                    continue
                if len(t) == n:
                    out[str(k)] = t
            setattr(self, attr, out)

    def _menu_cache_save(self) -> None:
        """把菜单动作记忆落盘 ✓（失败也不影响跑 ✓）"""
        try:
            p = menu_state_path(self.profile_dir)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({
                "plan": {k: list(v) for k, v in (getattr(self, "_menu_plan", {}) or {}).items()},
                "hint": {k: list(v) for k, v in (getattr(self, "_menu_hint", {}) or {}).items()},
            }, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    @property
    def glyphs(self):
        """**模板字形库** ✓ —— 毫秒级认那些固定词（菜单项 / HUD 状态字 ✓）

        第一次靠 OCR ✓（1.8~8 秒 ✗），之后靠 ``cv2.matchTemplate`` ✓（1~3 毫秒 ✓），
        详见 :mod:`autobot.glyphs`。

        **一份库管所有分辨率** ✓ —— 用户 2026-10-22 11:3x："**不可能重学啊，
        每次改变都要重学**" ✓：换分辨率/UI 缩放**不重学** ✓，而是
        :meth:`glyph_find` 把画面缩到模板的尺度上再匹配 ✓（`find_scaled` ✓），
        量到的尺度存进 ``glyphs/scales.json`` ✓（按分辨率分开记 ✓）。
        """
        if getattr(self, "_glyphs", None) is None:
            from .glyphs import GlyphBank

            bank = GlyphBank(self.profile_dir / "glyphs", name="default")
            # ref = **模板是在多大的画面上学的** ✓ —— 用它猜 scale ✓（换分辨率时 ✓）
            # 老库没记过、或记的是"裁片尺寸"（ref_v<2 ✗）-> 按当前画面重设 ✓
            if not bank.ref or getattr(bank, "ref_v", 0) < 2:
                try:
                    _w, _h = self.client.size
                    bank.set_ref(_w, _h)
                except Exception:
                    pass
            self._glyphs = bank
        return self._glyphs

    def glyph_find(self, img, wanted=None, *, region=None, scales=None) -> dict:
        """**带尺度自适应**的模板查找 ✓ -> ``{词: [框]}``（画面坐标 ✓）

        用户 2026-10-22 11:3x："**不可能重学啊，每次改变都要重学**" ✓ ——
        所以这里不是"认不出就重学一遍" ✗，而是：

        1. 先试**上次量到的尺度** ✓（``glyphs/scales.json`` ✓ 按分辨率分开 ✓）
        2. 再试**按分辨率猜的尺度** ✓（模板是在 ``bank.ref`` 那个画面上学的 ✓
           现在画面高度 / 它 = 大概的 scale ✓ —— 2K ≈1.33 / 4K ≈2.0 直接命中 ✓）
        3. 还没中 -> 按 :data:`~autobot.glyphs.SCALE_LADDER` 逐档试 ✓
           （把画面缩到模板的尺度 ✓ 模板**一个字都不重学** ✓）
        4. 命中了就**记住**这一档 ✓ —— 下次第一个就试它 ✓（从"重学一遍"变成"量一次" ✓）
        5. 全都没命中 -> **10 秒内不再试阶梯** ✓（别让每秒的 HUD 心跳一直空跑 ✗）
           返回空 ✓ -> 调用方照旧走 OCR ✓

        框的坐标是**画面坐标** ✓（`find_scaled` 已经按尺度换算回来 ✓）。
        """
        from . import glyphs as glyphs_mod

        bank = self.glyphs
        if scales is not None:
            # **调用方自带档位** ✓（HUD 就是这种 ✓：只试几档、不走"猜/退避"那套 ✓）
            try:
                hits, _used = bank.find_scaled(img, wanted, region=region,
                                               scales=list(scales))
                return hits
            except Exception:
                return {}
        key = self._glyph_profile()                     # 分辨率（只当 scale 缓存的 key ✓）
        cache = self.profile_dir / "glyphs" / "scales.json"
        known = glyphs_mod.scale_load(cache, key)
        now = time.monotonic()
        # **先按分辨率比猜一个** ✓（用户 2026-10-22 11:5x："2k 和 4k 也能够识别嘛" ✓）——
        # 模板是在 `bank.ref` 那个画面上学的 ✓，现在画面高度和它一比就是大概的 scale ✓
        # （1080p -> 2K ≈1.33 ✓ -> 4K ≈2.0 ✓ 直接命中 ✓ 不用把阶梯试一遍 ✓）
        guess = None
        ref = getattr(bank, "ref", None)
        if ref:
            try:
                _w, _h = self.client.size
                if _h and ref[1]:
                    g = float(_h) / float(ref[1])
                    if 0.4 <= g <= 2.6:
                        guess = round(g, 3)
            except Exception:
                guess = None
        cand: list = []
        if known:
            cand.append(float(known))
        if guess and all(abs(guess - c) > 0.02 for c in cand):
            cand.append(guess)
        # **预期 ±25% 以内**的档位 ✓（换分辨率/微调 UI 缩放都在这里 ✓）
        near = [s for s in glyphs_mod.SCALE_LADDER
                if (not guess or abs(s / guess - 1.0) <= 0.25)
                and all(abs(s - c) > 0.02 for c in cand)]
        far = [s for s in glyphs_mod.SCALE_LADDER if s not in near
               and all(abs(s - c) > 0.02 for c in cand) and s != guess]
        if now < getattr(self, "_glyph_ladder_off", 0.0) and not cand:
            near, far = [1.0], []
        scales = cand + near
        try:
            hits, used = bank.find_scaled(img, wanted, region=region, scales=scales)
            if not hits and far:
                # **离预期太远**的档位：只在第一轮全空时才试 ✓ 而且要严阈值 ✓
                # （2026-10-22 12:27 实弹：漏了这道 -> 1.45 假命中带歪 HUD ✗）
                hits, used = bank.find_scaled(
                    img, wanted, region=region, scales=far,
                    threshold=glyphs_mod.STRICT_THRESHOLD)
        except Exception:
            return {}
        if hits:
            if used is not None and (not known or abs(used - known) > 0.02):
                glyphs_mod.scale_save(cache, key, used)
                self.say(f"   （glyph 尺度自适应：{key} × {used:g} ✓ "
                         f"模板不用重学 ✓ 下次直接用它 ✓）")
            self._glyph_ladder_off = 0.0
            return hits
        # **没命中 ≠ 尺度错了** ✗（2026-10-22 14:0x：这里每次都"清掉记下的 ×1" ✓
        # 纯属噪声 ✓ —— 菜单里没那个词 / 菜单根本没开 ✓ 都不代表尺度变了 ✓）。
        # 尺度只在**命中在别的档**时才更新 ✓（上面那段 ✓），这里什么都不改 ✓。
        self._glyph_ladder_off = now + 10.0
        return {}

    def _glyph_profile(self) -> str:
        """**当前画面尺寸**（``1920x1032`` 这种 ✓）—— 只当 **scale 缓存** 的键 ✓

        .. important::
           2026-10-22 11:2x 用户问："**glyph 能够自适应各种分辨率嘛**" ✓ ——
           这里原来调的是 ``self.client.get_geometry()`` ✗ ——
           ``EveClient`` **根本没有这个方法** ✗（只有 ``geometry`` / ``size`` ✓），
           于是**永远抛异常、永远落到 ``"default"``** ✗。
           现在按 ``client.size``（= 抓到的帧尺寸 ✓）；它**不再决定模板库** ✓
           （库只有一份 ✓ 跨分辨率靠 :meth:`glyph_find` 的尺度换算 ✓）。
        """
        try:
            w, h = self.client.size
            if int(w) > 0 and int(h) > 0:
                return f"{int(w)}x{int(h)}"
        except Exception:
            pass
        try:
            img = self.grab()
            return f"{int(img.shape[1])}x{int(img.shape[0])}"
        except Exception:
            return "default"

    @property
    def ocr(self) -> ocr_mod.OcrClient:
        """常驻 OCR 子进程（惰性起 ✓ 模型只加载一次 ✓）

        worker 的 stderr 落到 ``ui_profiles/yolo/ocr_worker_stderr.log`` ✓ ——
        2026-10-20 它在预检时挂过一次 ✗，当时**什么都没留下** ✗，只能干瞪眼 ✓。
        """
        if self._ocr is None:
            self._ocr = make_ocr_client(self.profile_dir)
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
                from .window import _LAST_FOCUS_STEP as _step

                # **别每次刷屏** ✗（2026-10-21 00:13 实弹 ✓）：
                # 这一条实测**天天误报** ✓ —— 因为下一次鼠标点击会顺手把游戏激活 ✓
                # （Windows：点非前台窗口 = 先激活再送点击 ✓），
                # 之后按键就正常了 ✓（实测 `f` 进去了、无人机打起来了 ✓）。
                # 所以：**每 5 分钟最多喊一次** ✓，而且话术说清楚 ✓。
                now = time.monotonic()
                if now - getattr(self, "_focus_warned", 0.0) > 300.0:
                    self._focus_warned = now
                    self.say(f"（提示：这一步没抢到前台焦点（{_step}）✗ —— "
                             f"**下一次点击会把它激活** ✓ 点击无反应才要管 ✓）")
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

    # ================= 占点冷却（"刚才有人，别再进" ✓）=================

    @property
    def cooldown(self) -> SiteCooldown:
        """站点冷却表 ✓（``ui_profiles/site_cooldown.json`` ✓ 懒加载 ✓）

        用户口径（2026-10-20）：**只有"有人"才判"不进入"** ✓ ——
        空窗只是这站没货 ✗，不算被人占着 ✗。
        落地判定有人时由 :mod:`autobot.flows.rat` 写进来 ✓，
        :meth:`pick_anomaly` 挑站时按它跳过 ✓（TTL 见 ``settings.占点冷却秒数`` ✓）。
        """
        if self._cooldown is None:
            ttl = float(getattr(self.settings, "占点冷却秒数", 600.0))
            self._cooldown = SiteCooldown(self.profile_dir / "site_cooldown.json",
                                          ttl=ttl)
        return self._cooldown

    @property
    def health(self):
        """**稳定性看板** ✓（每个动作记成功/失败，连续失败要能报警 ✓）

        用户（2026-10-21）："需要**极高的稳定性**" ✓ —— 先能看见 ✓ 再谈稳 ✓。
        """
        if getattr(self, "_health", None) is None:
            from .health import Health

            self._health = Health()
        return self._health

    @tagged("认窗")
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
        p = self.profile_dir / "yolo" / "windows.json"
        try:
            saved = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, ValueError):
            saved = {}
        # ---- ① 边框 + 标题文字（主 ✓ 零训练 ✓ 大小/位置随便变 ✓）----
        try:
            from . import winfind
            img = self.grab()
            boxes = [b for b, r in winfind.find_boxes(img)
                     if r >= winfind.RATIO_MIN]
            # **标题条没变就不 OCR** ✓ —— 2026-10-20 提速：
            # 冷启动第一次 `name_boxes` 要 2.3 秒 ✗（onnxruntime 首次推理 ✓），
            # 比一次预检本身都久 ✗。上一轮存了缩略图 ✓，一比就知道窗有没有变 ✓：
            #   一样 -> 名字一定一样 ✓ 直接复用 ✓（~10ms ✓）
            #   变了（挪窗 / 开窗 / 换总览那一页）-> 老实 OCR ✓
            fp = winfind.fingerprint(img, boxes)
            named = None
            old_boxes = saved.get("_fp_boxes")
            old_fp = []
            for s in (saved.get("_fp") or []):
                try:
                    old_fp.append(base64.b64decode(str(s)))
                except Exception:                   # 存坏了就当没有 ✓（老实 OCR ✓）
                    old_fp = []
                    break
            if (isinstance(old_boxes, list)
                    and [list(b) for b in boxes] == old_boxes
                    and winfind.fingerprint_matches(old_fp, fp)
                    and isinstance(saved.get("_named"), dict)):
                named = {k: tuple(v) for k, v in saved["_named"].items()}
                self.say("   （标题条没变 ✓ —— 用上次认到的名字，省一次 OCR ✓）")
            if named is None:
                named = winfind.name_boxes(self.ocr, img, boxes)
                saved["_fp"] = [base64.b64encode(x).decode("ascii") for x in fp]
                saved["_fp_boxes"] = [list(b) for b in boxes]
                saved["_named"] = {k: list(v) for k, v in named.items()}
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
        old = saved                                 # 上面已经读过了 ✓（含 _fp 等私有键 ✓）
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
            # **私有键要留着** ✓（``_fp`` / ``_fp_boxes`` / ``_named`` —— 下次免 OCR ✓）
            payload = dict(wins)
            for k in ("_fp", "_fp_boxes", "_named"):
                if k in saved:
                    payload[k] = saved[k]
            p.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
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

    @tagged("扫描器")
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

    def _module_kwargs(self) -> dict:
        """采样参数（同步/后台两条路共用 ✓ —— 别各写一份 ✗）"""
        s = self.settings
        return dict(
            boxes=getattr(s, "装备图标位置", ()),
            seconds=float(getattr(s, "装备脉动秒数", 4.0)),
            peak_threshold=float(getattr(s, "绿光晕峰值阈值", 150)),
            spread_threshold=float(getattr(s, "绿光晕波动阈值", 30)),
            motion_threshold=float(getattr(s, "装备转动阈值", 25)),
            keys=list(getattr(s, "装备键位顺序", ())),
        )

    def module_status(self) -> list:
        """装备图标的峰值/波动 + 开关状态 ✓（采 ~4 秒 —— 防脉动误判 ✓）

        .. note::
           2026-10-20：**确认开着就提前收工** ✓（见 :func:`autobot.hud.sample_status`）——
           两件都亮过又暗过（波动够大）就不用采满 4 秒 ✓，实测 ~1 秒 ✓。
           有任一件看不出脉动（多半关着）才老实采满 ✓。
        """
        return hud.sample_status(self.grab, **self._module_kwargs())

    def module_status_async(self):
        """**后台**采装备状态 ✓ —— 采样那几秒可以同时读扫描器 ✓（预检就这么用 ✓）

        用户（2026-10-20）："装备检测和异常检测之间差了 4 秒" ✓ ——
        以前是**串着**的：先读扫描器（OCR ~2~5 秒）✗ 再干等 4 秒采样 ✗。
        现在采样先开出去 ✓，读扫描器的工夫它就采完了 ✓（认窗抓帧本来就是常驻会话 ✓
        ``latest()`` 带锁 ✓ 两个线程各取各的帧不打架 ✓）。
        """
        return hud.sample_status_async(self.grab, **self._module_kwargs())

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
        else:
            # **没认到本地窗 -> 用老坐标** ✗（老布局兜底 ✓）——
            # 这时候**没有 chrome 可挖** ✗：本地频道"人数小人"闪橙红时可能**假红名** ✗
            # （2026-10-20 实测撞过 ✓）。所以打一行提醒 ✓（60 秒最多一次 ✓）。
            now = time.monotonic()
            if now - getattr(self, "_local_fallback_logged", 0.0) > 60.0:
                self._local_fallback_logged = now
                self.say("   （本地窗没认到 —— 用老坐标读红名 ✗ 可能误报，"
                         "先预检/认窗 ✓）")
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

    def _table_rows(self, box, *, keep_nodist: bool = False) -> list:
        """总览类窗口的**通用**读法（距离/名字/类型 三列 ✓）-> ``[{距离, 文本, y, 框}]`` ✓

        「刷怪」「生产」都用它 ✓（「友军」那套还带"假框自愈" ✗ 这里没带 ✗）。

        :param keep_nodist: **没读出距离的行也留着** ✓（安全相关的窗用 ✓ ——
            见 :func:`friendly_row_ok` ✓）。默认 ``False`` ✓：
            刷怪/生产窗里"没有距离"就是表头/空窗提示 ✓ 留着会把标题当怪 ✗。
        """
        img = self.grab()
        x1, y1 = box[0], box[1]
        items = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
                 for t, s, b in self.ocr.read(img, region=tuple(box))]
        return table_rows_from_items(items, keep_nodist=keep_nodist)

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

        .. note::
           2026-10-21 17:30 用户点了一句："**读不到无人机窗 是本地无无人机了吧，
           不是读不到窗口了吧**" ✓ —— 对 ✓：
           * 连「太空中的无人机」这一节都没有 -> ``0`` ✓（就是没有 ✓）
           * 有节但**数字读不出来** -> ``None`` ✓（这一版**只在 OCR 抽风时**出现 ✓）
           —— 调用方（跑路等机 ✓）把 ``None`` 也**按"没有无人机"算** ✓，
           因为**真有无人机时它一定带数字** ✓（``(2/4)`` 这种 ✓）。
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

    def hud_state_fast(self) -> str | None:
        """**毫秒级**认 HUD 状态字 ✓ -> 命中的词（没命中 ``None`` ✓）

        用户（2026-10-21）："继续优化 OCR 速度吧，做到**毫秒级** OCR" ✓ ——
        HUD 状态是**固定几句**（「跃迁引擎启动」「正在建立跃迁航向」「环绕中」✓），
        所以 :mod:`autobot.glyphs` 模板匹配就能整句认出来 ✓（1~3 ms ✓，OCR 是 2000 ms ✗）。
        没学过/UI 变了 -> ``None`` ✓，调用方退回 OCR（顺便学 ✓）。
        """
        try:
            x1, y1, x2, y2 = self._region(
                "hud_state", getattr(self.settings, "环绕中区域", (860, 720, 1080, 810)))
            img = self.grab()
            crop = img[y1:y2, x1:x2]
            big = cv2.resize(crop, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
            hits = self.glyph_find(big, scales=_HUD_SCALES)
        except Exception:
            return None
        if not hits:
            return None
        # 按 y 拼起来（模板是按词学的 ✓ 一块可能拆成几段 ✓）
        parts = []
        for word, boxes in hits.items():
            # **只留"状态词"** ✓ —— HUD 那块区域偶尔会压到总览上 ✓
            # （实弹：一次拼出 20 多个距离/名字 ✓ 全是噪声 ✗），
            # 状态判断只需要「环绕中 / 跃迁引擎启动 / 接近中 …」这几句 ✓。
            if not any(k in word for k in _HUD_STATE_WORDS):
                continue
            for b in boxes:
                parts.append((b[1], word))
        parts.sort()
        text = "".join(w for _y, w in parts)
        # **必须像一句状态** ✓ —— 只拼出一个 `'m'` / 碎字 = 不可信 ✓ -> ``None`` ✓
        # （2026-10-22 12:4x：就是这里漏了 -> `is_orbiting_fast` 误判"没在环绕" ✗
        #   -> keep_orbiting 每 3 秒补一发环绕 -> 用户看到"一直在重复环绕" ✗）
        if not any(k in text for k in _HUD_STATE_WORDS):
            return None
        return text

    def is_orbiting_fast(self) -> bool | None:
        """**毫秒级**判"在不在环绕" ✓ -> ``True`` / ``False`` / ``None``（不知道，得走 OCR ✓）"""
        text = self.hud_state_fast()
        if text is None:
            return None
        return "环绕" in text

    def is_orbiting(self) -> bool:
        """船现在在不在环绕 ✓（读 HUD 上的「环绕中」✓ 实测 (920,755) 一带 ✓）

        用户："加上环绕检测，如果在环绕了，就不需要其他操作了" ✓
        用户 2026-10-22 13:1x："**明明在环绕中但是识别不到在环绕中**" ✗ ——
        所以这里**不再信"一帧"** ✓：

        1. 模板快路（1~3 ms ✓）连续问 **3 次**（间隔 0.12 秒 ✓）——
           只要**有一次**读到「环绕」就算在环绕 ✓（HUD 那一小块偶尔会闪 ✓）
        2. 三次都说"不在" -> 再用 OCR（:meth:`hud_status` ✓ 1.4 s 但有缓存 ✓）确认一次 ✓
        3. OCR 也读不到/说不像 -> ``False`` ✓（保守 ✓ 只在**确实没有**时才重新环绕 ✓）

        为什么值得多花这 0.24 秒：一次误判 = 多开一次右键菜单（1~3 s ✗）+ 船来回变向 ✗，
        而且会**刷屏**（用户看到的就是"一直在重复环绕" ✗）。
        """
        text = None
        for i in range(3):
            text = self.hud_state_fast()
            if text and "环绕" in text:
                return True
            if i < 2:
                time.sleep(0.12)
        # 三次都没读到「环绕」✓：要是读到的是**明确的别的状态**（接近/停靠/跃迁 ✓）
        # 那就真的是没在环绕 ✓ —— 不必再花 1.4 秒 OCR ✗
        if text and any(k in text for k in ("接近", "停靠", "跃迁")):
            return False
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
            items = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
                     for t, s, b in self.ocr.read(img, region=box)]
            raw = " ".join(t for t, _s, _b in items)
            # **先验一下这块真是「敌对」窗** ✓（用户 2026-10-22 16:4x：
            # "没有敌对但是识别到了敌对，是不是本地区域识别错了" ✗）——
            # 用的是**固定区域** ✓：窗被挪走/关掉/换成别的窗时 ✗，
            # 那块地方照样能读到一堆字 ✓ -> "9 行" ✗ -> 白跑一次 65 秒 ✓。
            if not looks_like_overview(raw, "敌对"):
                self.say("   （「敌对」窗不在设定位置（没读到标题/表头）✗ "
                         "—— 这次**不算有人** ✓，先去预检认一下窗 ✓）")
                self._hostile_cache = (patch.copy(), None, now)
                return None
            # **安全相关的窗：没读出距离的行也算数** ✓（宁可多认一个"有人" ✗ 也别漏 ✓）
            rows = table_rows_from_items(items, keep_nodist=True)
            # **NPC 不算人** ✗（用户 2026-10-22 17:2x："怪的红色影响到了敌对框" ✓）——
            # 「敌对」总览过滤器放宽时，海盗/残骸也会列进来 ✓ 而且是红的 ✓。
            npc = [r for r in rows if npc_like(r.get("文本", ""))]
            if npc:
                shown = "、".join(f"{r['距离'] or '?'} {str(r['文本'])[:12]}"
                                 for r in npc[:4])
                self.say(f"   （「敌对」窗里有 {len(npc)} 行是**怪/残骸** ✗ —— "
                         f"不算人 ✓：{shown}）")
                rows = [r for r in rows if not npc_like(r.get("文本", ""))]
        except Exception:
            return None
        n = len(rows)
        if n:
            shown = "、".join(f"{r['距离'] or '?'} {str(r['文本'])[:12]}"
                             for r in rows[:4])
            self.say(f"   （「敌对」窗读到 {n} 行：{shown}）")
        self._hostile_cache = (patch.copy(), n, now)
        return n

    def warm_menu_cache(self) -> int:
        """**菜单预热** ✓ —— 右键一行、把菜单文字学成模板、关掉 ✓（不点任何菜单项 ✗）

        用户 2026-10-22 17:4x："**逃跑跃迁识别速度**" ✓ —— 跑路 65.8 秒里，
        **菜单第一次见要 OCR 4~13 秒** ✗（等无人机那 30 秒是物理的，砍不掉 ✓）。
        所以在「预检」里事先学一遍 ✓：之后 朝向 / 环绕 / 锁定 / 跃迁至0m 全是
        glyph 快路 **~0.3 秒** ✓。

        安全 ✓：只**右键** + 读字 + **点空白关菜单** ✓，一个菜单项都不点 ✗
        （不会跃迁/环绕/锁定/停靠 ✓）。

        :return: 这次学到了几个词（0 = 没行可右键 / 读不出来 ✓）
        """
        from . import anomalies as _an
        from .actions import grab_frame

        rows, cn = [], ""
        for cls, name in (("prod", "生产"), ("spawn", "刷怪"),
                          ("scanner", "扫描器"), ("warpwin", "跃迁窗口")):
            try:
                got = self._table_rows(self._win_box(cls, name))
            except Exception:
                got = []
            if got:
                rows, cn = got, name
                break
        if not rows:
            self.say("   （菜单预热：四扇窗都是空的 —— 跳过 ✓ 下次跑起来会自己学 ✓）")
            return 0
        r = rows[0]
        b = r.get("框") or (0, 0, 0, 0)
        cx = (b[0] + b[2]) // 2
        cy = (b[1] + b[3]) // 2
        learned = 0
        self.say(f"   菜单预热：右键「{cn}」那一行（{r.get('距离', '?')} "
                 f"{str(r.get('文本', ''))[:14]}）✓ —— 只读字，**不点任何菜单项** ✗")
        try:
            with self.focus():
                self._right_click_at(cx, cy)
                time.sleep(0.45)
                view = grab_frame(self.client, settle=0.2)
                img = view.image
                pre = getattr(self, "_pre_click_frame", None)
                rect = None
                try:
                    rect = menu_rect_by_diff(pre, img, cx, cy) if pre is not None else None
                except Exception:
                    rect = None
                if rect is None:
                    rect = menu_rect_by_black_box(img, cx, cy)
                if rect is None:
                    self.say("   （菜单预热：菜单面板没认出来 ✗ —— 跳过 ✓）")
                else:
                    rx0, ry0, rx1, ry1 = rect
                    sub = img[ry0:ry1, rx0:rx1]
                    zoom = 1.5
                    big = cv2.resize(sub, None, fx=zoom, fy=zoom,
                                     interpolation=cv2.INTER_CUBIC)
                    items = [(t, s, (int(bx[0] / zoom), int(bx[1] / zoom),
                                     int(bx[2] / zoom), int(bx[3] / zoom)))
                             for t, s, bx in self.ocr.read_fast(
                                 big, min_h=10, max_h=60, min_w=16,
                                 max_w=300, max_boxes=16)]
                    learned = int(self.glyphs.learn(sub, items))
                    self.say(f"   （菜单预热：{rx1 - rx0}×{ry1 - ry0} 面板读到 "
                             f"{len(items)} 块 / 新学 {learned} 个词 ✓ "
                             f"—— 跑路时就是模板速认了 ✓）")
        except Exception as exc:
            self.say(f"   （菜单预热失败：{exc} —— 不影响别的 ✓）")
        finally:
            try:
                self.close_menu_safe()
            except Exception:
                pass
        return learned

    def hostile_alarm(self) -> bool:
        """**先看本地列表，再决定要不要跑** ✓（用户 2026-10-22 17:0x：
        "**先看本地列表是否有敌对啊**" ✓）

        为什么要这样 ✓：`hostiles_on_grid` 读的是「敌对」总览窗那块**固定坐标** ✓，
        窗挪了/读错了就会误报 ✗（16:40:16 那次"9 行" -> 白跑 65 秒 ✗）。
        而**本地列表**是"这个星系里到底有谁" ✓ —— 本地没有敌方 ✓ 那"敌对窗有人"多半是误读 ✗。

        判据：
        * 敌对窗 0 行 -> 不算危险 ✓
        * 敌对窗有行 **且本地有红名** -> **危险** ✓（真有人 ✓）
        * 敌对窗有行 **但本地没红名** -> **不跑** ✓，并打一行说明（大概率窗挪了/误读 ✗）

        .. note::
           本地列表只认**红名**（.tint 的红色像素 ✓）—— 中立/白名玩家不算 ✓
           （用户口径：本地看到红名才是敌人 ✓）。
        """
        try:
            grid = self.hostiles_on_grid()
        except Exception:
            grid = None
        if not grid:
            return False
        try:
            rows = self.enemies_in_local()
        except Exception:
            rows = []
        if rows:
            return True
        self.say(f"   （「敌对」窗读到 {grid} 行，但**本地列表里没有敌方** ✗ "
                 f"—— 可能是窗挪了/误读，这次**不跑** ✓）")
        return False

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
        # **顺手学成模板** ✓：状态字是固定的 ✓ 下次 ms 级就能认出来 ✓
        # 只学**不带数字**的块 ✓ —— 带数字的（"4.95au" / "29.613km"）每帧都在变 ✗，
        # 学了也没用 ✓ 还会把模板库撑大 -> find() 变慢 ✗。
        try:
            self.glyphs.learn(crop, [it for it in items
                                     if not any(ch.isdigit() for ch in it[0])])
        except Exception:
            pass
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

    def _orbit_order(self) -> tuple:
        """环绕先试哪扇窗 ✓ —— **残骸优先** ✓（挑中的那个 ✓），没有就怪 ✓

        用户（2026-10-21）："**残骸优先，优先环绕和异常距离相近的残骸**
        （**只识别进点后第一次，后续不做切换**），看数字就可以" ✓ ——

        * 进点后**第一次**调这里才选锚点 ✓（:meth:`_choose_wreck` 只读「生产」窗 ✓，
          省掉一次没必要的 OCR ✓），结果存 ``self._orbit_pick`` ✓
        * 选到了 -> 先「残骸」再「怪」 ✓
        * **窗里一个残骸都没有** -> 这次先「怪」 ✓、``_orbit_pick`` 保持 ``None`` ✓
          （用户情况二 ✓：先绕怪，等打完出现残骸**下一发再挑** ✓）
        * 没选到（有残骸但都离异常太远 ✓）-> ``False`` = 这个点就绕怪 ✓
        * 之后**永远用存下来的那个** ✓ —— 不因为残骸变近变远改主意 ✗
          （"后续不做切换" ✓；挑来挑去船就在点里来回飞 ✗）

        关掉 :data:`settings.环绕优先残骸` = 永远绕怪 ✓。
        """
        if not bool(getattr(self.settings, "环绕优先残骸", True)):
            return (("spawn", "怪"), ("prod", "残骸"))
        if getattr(self, "_orbit_pick", None) is None:
            self._orbit_pick = self._choose_wreck()      # 行 dict ✓ / False ✓
        if self._orbit_pick:
            return (("prod", "残骸"), ("spawn", "怪"))
        return (("spawn", "怪"), ("prod", "残骸"))

    def anomaly_km(self) -> tuple:
        """**异常现在离船多远** ✓ -> ``(km, 依据)`` —— "异常附近的残骸"靠它认 ✓

        用户（2026-10-21 22:0x）："**异常信号列表中距离并不是实时刷新的**" ✗ ——
        这条纠得对 ✓：扫描器那条是**扫描那一刻的快照** ✓（实测停写着 ``189km``，
        而怪全在 150~162km ✓），拿它当参考 = 拿旧数字挑残骸 ✗，**已经改掉了** ✓。

        现在用**怪的中位距离** ✓ —— 现场唯一**实时**又"贴在异常身上"的数字：

        * 怪**绕着异常飞** ✓（半径 0~60km ✓）—— 所以怪的距离天然夹着异常的距离 ✓
        * **总览的距离列是实时的** ✓（每帧都变 ✓ 这正是它排第一列的原因 ✓）
        * 取**中位数** ✓：几只贴脸的（0~10km）不会把参考拉偏 ✗

        没怪（刚落地还没刷 / 波次间隙 ✓）-> 退 :data:`settings.默认跃迁距离_km`
        （刚跳进来时异常确实就在 50km ✓ 这一步是几何 ✓ 不是猜 ✓）。
        """
        fallback = float(getattr(self.settings, "默认跃迁距离_km", 50.0))
        try:
            rows = self.spawn_rows()             # 走缓存 ✓（5 秒内不重复 OCR ✓）
        except Exception as exc:
            return fallback, f"读「刷怪」失败（{exc}）✓ 按默认跃迁距离算"
        kms = []
        for r in rows or ():
            km = anomalies.distance_km(str(r.get("距离", "")))
            if km is not None and km != float("inf"):
                kms.append(km)
        if not kms:
            return fallback, "刷怪窗没怪 ✓ 按默认跃迁距离算（刚落地异常就在 50km ✓）"
        kms.sort()
        n = len(kms)
        med = kms[n // 2] if n % 2 else (kms[n // 2 - 1] + kms[n // 2]) / 2
        return med, (f"怪 {n} 只 {kms[0]:.0f}~{kms[-1]:.0f}km，"
                     f"中位 {med:.0f}km ✓（怪绕着异常飞 ✓ 实时 ✓）")

    def _choose_wreck(self):
        """挑环绕锚点 ✓ -> 残骸行 / ``None``（**现在没法定** ✓ 下次再挑）

        用户（2026-10-21 23:3x 拍板，**把之前那套比异常距离的做法作废** ✗）：

            "落地分为**有残骸**还是**没残骸** ✓
             有残骸 -> **直接绕最近的残骸**（10KM 那个 ✓）
             没有残骸 -> **环绕怪**，直到出现**第一个残骸** -> 环绕它（50KM 那个 ✓）"

        规则（就两条 ✓，别的都不管 ✗）：

        ① 窗里有残骸 -> **绕最近的那个** ✓（不跟异常比距离 ✗ —— 那是旧逻辑 ✓ 用户否了 ✓）
        ② 窗里一个残骸都没有 -> ``None`` ✓ = **先绕怪** ✓；
           等打完出现残骸，下一发环绕**再挑** ✓（不是"永远不绕" ✗）
        ③ 读窗失败 -> ``None`` ✓（读失败 ≠ 没残骸 ✓ 下次再试 ✓）

        **"最近的" 是唯一判据** ✓（用户原话 ✓）：总览按距离升序 ✓ 但仍然老实扫一遍取最小 ✓。
        挑中之后**不切换** ✓（"后续不做切换" ✓），按 ``文本`` 认身份 ✓（距离一直在变 ✗）。
        """
        try:
            rows = self._table_rows(self._win_box("prod", "残骸"))
        except Exception as exc:
            self.say(f"残骸挑选：读「生产」失败（{exc}）✗ —— 先绕怪 ✓")
            return None                          # 读失败 ≠ 没残骸 ✓ 下次再试 ✓
        cand = []
        for r in rows or ():
            km = anomalies.distance_km(str(r.get("距离", "")))
            if km is None or km == float("inf"):
                continue                          # 距离读不出 = 没法比 ✓
            cand.append((km, r))
        if not cand:
            self.say("残骸挑选：还没有残骸 ✓ —— **先绕怪**，等出现第一个残骸再绕它 ✓")
            return None                          # 情况② ✓ 下一次环绕时再挑 ✓
        cand.sort(key=lambda t: t[0])
        km, row = cand[0]
        shown = "/".join(f"{k:.0f}" for k, _r in cand[:4])
        self.say(f"残骸挑选：{len(cand)} 个（{shown}km）—— **直接绕最近的 {km:.0f}km** 那个 ✓"
                 f"（只挑这一次，之后不换 ✓）")
        return dict(row)

    @tagged("环绕")
    def orbit_first(self, *, prefer_rat: bool = False) -> bool:
        """环绕：**残骸优先** ✓（挑中的那个 ✓）、**怪兜底** ✓（**距离一律游戏默认** ✓）

        用户（2026-10-21）："**残骸有限，优先环绕和异常距离相近的残骸**
        （只识别进点后第一次，后续不做切换），看数字就可以" ✓ ——

        * 进点后第一次 -> :meth:`_orbit_order` 里顺手挑一个锚点 ✓（:meth:`_choose_wreck` ✓）
        * 之后每次都**按文本找同一个残骸** ✓（换站/重新落地时 :meth:`warp_to_anomaly` 清空 ✓）
        * 挑中的残骸**没了** -> **改绕怪** ✓（绝不换第二个残骸 ✗ —— "后续不做切换" ✓）
        * ``prefer_rat=True`` -> 这一发直接绕怪 ✓（调试/特殊点用 ✓）

        刚落地那会儿怪还没刷出来、残骸也没有 ✓ -> 谁都绕不上 ✓ 正常 ✓，
        等出现了 :func:`~autobot.flows.rat.keep_orbiting` 会补上 ✓。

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
        if prefer_rat:
            order = (("spawn", "怪"), ("prod", "残骸"))
        else:
            order = self._orbit_order()
        for cls, cn in order:
            try:
                rows = self._table_rows(self._win_box(cls, cn))
            except Exception as exc:
                self.say(f"环绕：读「{cn}」失败（{exc}）—— 换下一个 ✓")
                continue
            if cls == "prod" and isinstance(getattr(self, "_orbit_pick", None), dict):
                # **不换残骸** ✓：只认进点时挑中的那一个（按文本 ✓ 距离一直在变 ✗）
                want = str(self._orbit_pick.get("文本", ""))
                rows = [r for r in rows if str(r.get("文本", "")) == want]
                if not rows:
                    self.say(f"环绕：选中的残骸「{want[:16]}」不见了 ✗ "
                             f"—— 按口径**不换别的残骸** ✓，改绕怪 ✓")
                    continue
            if not rows:
                self.say(f"环绕：「{cn}」窗是空的 ✓ —— 换下一个 ✓")
                continue
            r0 = rows[0]
            # 环绕距离：**一律游戏默认** ✓（用户 2026-10-22 01:5x："都按照默认距离环绕吧" ✓）
            # ---- 只有 ``环绕用菜单距离 = True`` 才去子菜单里挑（老逻辑，默认关 ✓）
            target = None
            if (getattr(self.settings, "环绕用菜单距离", False)
                    and cls == "prod"
                    and isinstance(getattr(self, "_orbit_pick", None), dict)):
                d = anomalies.distance_km(str(r0.get("距离", "")))
                floor = float(getattr(self.settings, "最小环绕距离_km", 10.0))
                target = orbit_distance_km(d, floor=floor)
            if target is None:
                self.say("环绕距离：**游戏默认** ✓（用户 01:5x：都按默认距离绕 ✓）")
            if self.orbit_row(r0, what=cn, km=target):
                return True
        self.say("环绕：残骸和怪都没点到 ✗（窗挪了？还没落地？）")
        return False

    def orbit_row(self, row_rec: dict, *, what: str = "怪",
                  km: float | None = None) -> bool:
        """**右键这一行 -> 环绕** ✓（`orbit_first` 和"逼近"共用这一发 ✓）

        用户 2026-10-22 01:5x 最终口径："**都按照默认距离环绕吧**" ✓ ——
        正常调用**不带** ``km`` ✓（= 直接点「环绕（50km）」那一项 = 游戏默认距离 ✓）。

        * ``km=None``（默认 ✓）-> 直接点「环绕（50km）」✓（绕残骸 / 绕怪 / 逼近都用默认 ✓）
        * ``km`` 给了 -> 悬停「环绕（50km）」读**距离子菜单** ✓ 点最接近目标的那项 ✓
          （子菜单里没有 -> 退回点父项 = 游戏默认距离 ✓ 不空转 ✗）
          —— 只有 :data:`~settings.环绕用菜单距离` ``= True`` 才会走到这条路 ✓
        """
        b = row_rec["框"]
        row = ScanRow(index=0, top=(b[1] + b[3]) // 2 - 6,
                      bottom=(b[1] + b[3]) // 2 + 6,
                      x1=b[0], x2=b[2])
        cx = (row.x1 + row.x2) // 2
        cy = (row.top + row.bottom) // 2
        self.say(f"环绕目标：{what} {row_rec.get('距离', '?')} "
                 f"{str(row_rec.get('文本', ''))[:20]}"
                 + (f"（要 {km:g}km ✓）" if km is not None else "") + " ✓")
        with self.focus():
            human_pause(self.rng, (0.2, 0.4))
            self._right_click_at(cx, cy)
            if km is not None:
                if self.click_menu_text(x=cx, y=cy, pick="orbit", want_km=km):
                    return True
                self.say("   菜单里没读到环绕距离项 ✗ —— 重开菜单，"
                         "退回**游戏默认距离** ✓")
                self.close_menu_safe()
                self._right_click_at(cx, cy)
            if self.click_menu_text(x=cx, y=cy, pick="orbit"):
                return True
        self.say(f"   {what}那条没点到 ✗ —— 换下一个目标 ✓")
        self.close_menu_safe()
        return False

    def close_in(self, *, limit: float | None = None,
                 timeout: float | None = None,
                 interval: float | None = None) -> dict | None:
        """**主动环绕逼近** ✓（用户 2026-10-21："怪在锁定范围之外需要去主动环绕怪" ✓）

        为什么要绕：跃迁到异常点是 50km，怪却可能散在 **70~90km** 外 ✓ ——
        舰船锁定距离只有 63km ✗，光等它们自己靠过来**永远等不到** ✗
        （实弹：一直"都在锁定距离外 ✗ —— 等它们靠近 ✓"，等到收工 ✓）。

        做法（**和手动一样** ✓）：

        1. 读刷怪窗（``fresh=True`` ✓ 点击前必须现场读 ✓）-> 最近那只
        2. 右键 -> 环绕 ✓（环绕距离 = 游戏里设的 50km ✓ —— 到了自然进圈 ✓）
        3. 每 ``逼近检查间隔秒数`` 重读一次总览 ✓ —— 有怪 ``<= 锁定距离`` 就**收工** ✓
        4. 到 ``逼近超时秒数`` 还没进圈 -> ``None`` ✓（调用方**不锁** ✗、更不按 F ✗）

        中止条件（一个都不能少 ✓）：超时 ✓ / 用户按停 ✓ / 环绕没点上 ✓ / 总览一直空 ✗。

        :return: **进圈后最新的一行** ✓（行框是新的 ✓ 可以直接点 ✓）；没成 ``None`` ✓
        """
        limit = float(limit if limit is not None
                      else getattr(self.settings, "锁定距离_km", 63.0))
        timeout = float(timeout if timeout is not None
                        else getattr(self.settings, "环绕逼近超时秒数", 120.0))
        interval = float(interval if interval is not None
                         else getattr(self.settings, "环绕逼近检查间隔秒数", 3.0))
        try:
            if self.speed_unit_fast() == "au/s":
                self.say("逼近：还在跃迁里（AU/s）✗ —— 先不绕 ✓")
                return None
        except Exception:
            pass
        try:
            rows = self.spawn_rows(fresh=True)
        except Exception as exc:
            self.say(f"逼近：读刷怪窗失败（{exc}）✗ —— 这一轮不锁 ✓")
            return None
        if not rows:
            self.say("逼近：刷怪窗是空的 ✗ —— 没得绕 ✓")
            return None
        near0 = _nearest_km(rows)
        target = rows[0]
        self.say(f"逼近：最近一只 {near0 if near0 is not None else '?'}km > "
                 f"锁定距离 {limit:g}km ✗ —— 环绕它，靠上去 ✓")
        if not self.orbit_row(target, what="怪"):
            self.say("逼近：环绕没点上 ✗ —— 这一轮先不锁 ✓")
            return None
        t0 = time.monotonic()
        last_log = t0
        while True:
            now = time.monotonic()
            if now - t0 >= timeout:
                break
            if self.should_stop is not None and self.should_stop():
                self.say("逼近：用户按停了 ✓ —— 不锁了 ✓")
                return None
            time.sleep(max(0.2, min(interval, 3.0)))
            try:
                rows = self.spawn_rows(fresh=True)
            except Exception as exc:
                self.say(f"逼近：读总览失败（{exc}）—— 再试 ✓")
                continue
            inside = rows_in_lock_range(rows, limit)
            if inside:
                r = inside[0]
                self.say(f"   ✅ 进圈了：{r.get('距离', '?')} "
                         f"{str(r.get('文本', ''))[:16]}"
                         f"（{time.monotonic() - t0:.0f} 秒 ✓）—— 现在锁它 ✓")
                return r
            now = time.monotonic()
            if now - last_log >= 10.0:       # 别每 3 秒刷一行 ✗
                last_log = now
                near = _nearest_km(rows)
                self.say(f"   还在逼近：最近 {near if near is not None else '?'}km"
                         f"（限 {limit:g}km，{now - t0:.0f}s / {timeout:.0f}s）…")
        self.say(f"逼近超时（{timeout:.0f} 秒）✗ —— 还没进圈，这一轮不锁"
                 f"（**不空按 F** ✓）")
        return None

    @tagged("锁定")
    def lock_and_attack(self, row_rec: dict) -> bool:
        """锁定那一行 -> 等锁好 -> 按无人机攻击键 ✓（**Ctrl 只按一下** ✓）

        锁定方式（用户："锁定可以按快捷键、ctrl键不要一直按着" ✓）：

        * ``settings.锁定快捷键`` 配了 -> 单击选中 + 按这个键 ✓（你在游戏里绑的
          「锁定目标」快捷 ✓）—— **不碰 Ctrl** ✓
        * 没配 -> **Ctrl+单击** ✓（Ctrl **只在点击那一下按住**，点完立刻松 ✓
          —— roster 里有 finally 兜底，绝不会一直按着 ✗）

        锁定需要时间（进度条 ✓）—— 等 2 秒再按 F ✓（按早了白按 ✗）。

        **怪在锁定距离外 -> 先环绕逼近** ✓（用户 2026-10-21）：
        ``settings.锁定外主动环绕`` 开着时，:meth:`close_in` 会环绕最近那只、
        等它进圈，再拿**最新的一行**去锁 ✓；逼近不成就**直接返回 False** ✗ ——
        绝不隔着 20km 空按 F ✗（那只会让无人机白白闲着 ✓）。
        """
        km0 = anomalies.distance_km(str(row_rec.get("距离", "")))
        limit = float(getattr(self.settings, "锁定距离_km", 63.0))
        if (km0 != float("inf") and km0 > limit
                and bool(getattr(self.settings, "锁定外主动环绕", True))):
            self.say(f"   目标 {km0:.0f}km 在锁定距离（{limit:g}km）外 ✗ "
                     f"—— **先环绕逼近** ✓")
            fresh = self.close_in(limit=limit)
            if fresh is None:
                self.say("   这一轮不锁（**不空按 F** ✓）—— 下一轮再试 ✓")
                return False
            row_rec = fresh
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
        # **越远锁得越慢** ✓（用户 2026-10-20：锁定上限 **63km** ✓）——
        # 固定等 6 秒在 56km 上会**等不够** ✗：锁还没完成就按 F = 空按 ✗
        # （2026-10-19 的旧日志就是这么翻的 ✓ 无人机一直空闲 ✓）。
        # 20km 以内照旧 6 秒；往上每 6km 多等 1 秒，最多 +6 秒 ✓（12 秒封顶 ✓）。
        try:
            km = anomalies.distance_km(str(row_rec.get("距离", "")))
        except Exception:
            km = 0.0
        wait = lock_wait_seconds(km)
        extra = wait - 6.0
        if extra > 0.05:
            self.say(f"   （这只 {km:.0f}km —— 锁得慢，最多等 {wait:.0f} 秒 ✓）")
        deadline = time.monotonic() + wait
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
                    # **距离可能粘在名字前面** ✗（``"67 km Avery Cain"`` 一整块 ✓）——
                    # 老代码要求整块**正好**是距离 ✗ -> 这一行被当成"没有距离"丢掉 ✗ ✗
                    # （2026-10-21 用户："**落地时有友军，但是没有识别出来**" ✓
                    #  就是这一条 ✓ 和 _table_rows 里修过的是同一个坑 ✓）。
                    if not dist:
                        got = anomalies.split_distance(t)
                        if got is not None:
                            dist, tail = got
                            if tail:
                                rest.append(tail)
                            boxes.append(bx)
                            continue
                    rest.append(t)
                    boxes.append(bx)
                if not dist:
                    # **有名字、没读出距离** ✓ -> **留着** ✓（别整行丢掉 ✗）
                    # 用户 2026-10-22 15:0x："怎么没有检测到友军" ✗ ——
                    # 老代码 `if not dist: continue` ✓ 把"距离没读出来"的行直接扔了 ✗，
                    # 后面 `friendlies_in_friendly_window` 里那句"距离读不出就按有人算 ✓"
                    # 就永远走不到 ✗（行都没了 ✓）。宁可多认一个"有人" ✓ 也别漏 ✗。
                    txt = " ".join(rest).strip()
                    if not boxes or not friendly_row_ok("", txt):
                        continue                  # 表头 / 空窗提示 / **窗标题「友军」** ✅ 2026-10-22 15:1x
                    bb = (min(bx[0] for bx in boxes), min(bx[1] for bx in boxes),
                          max(bx[2] for bx in boxes), max(bx[3] for bx in boxes))
                    rows.append({"距离": "", "文本": txt, "y": bb[1], "框": bb})
                    continue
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

    @tagged("占点")
    def friendlies_in_friendly_window(self, *, max_km: float | None = None,
                                      exclude: list | None = None) -> list:
        """「友军」窗里**离得够近的别人** -> 列表 ✓（空列表 = 没人占着 ✓）

        用户口径（2026-10-20）：**只有"有人"才判"不进入"** ✓ ——
        刷怪窗空不空**不是**判据 ✗（空可能只是怪没刷出来 ✓），
        **友军窗里有人**才是 ✓（这个点已经有人在刷了 ✓ -> 别进去 ✓）。

        什么算"有人"：
            * 有行 ✓（窗里写着「没有发现任何东西」的话一行都没有 ✓ 自动过滤 ✓）
              —— 用户确认（2026-10-20）：**这扇窗里没有建筑** ✓
              出现的就是**船**（人 ✓），所以"有行 = 有人"成立 ✓
            * 距离 <= ``settings.友军距离阈值_km``（默认 100 km ✓）——
              更远的（过路的 / 在站边的）不管 ✓
            * 文本里含 ``settings.友军排除词`` 的不算 ✓（星门这种死物 ✓ 保险 ✓）
            * ``settings.自己的号`` 里的名字豁免 ✓（**现在空着 = 谁都算** ✓）——
              组队一起刷的话，**队友也要填进来** ✗ 否则会被当占点 ✓

        :param max_km: 临时覆盖阈值 ✓（不给就用 settings ✓）
        :param exclude: 临时覆盖排除词 ✓
        :return: ``[{距离, 文本, km, 框}, ...]`` —— 按距离**从近到远** ✓
        """
        s = self.settings
        if not bool(getattr(s, "友军检查", True)):
            return []
        if max_km is None:
            max_km = float(getattr(s, "友军距离阈值_km", 100.0))
        if exclude is None:
            exclude = [str(w).strip()
                       for w in (getattr(s, "友军排除词", ("星门",)) or ())
                       if str(w).strip()]
        own = [str(n).strip().lower()
               for n in (getattr(s, "自己的号", ()) or ()) if str(n).strip()]
        try:
            rows = self.friendly_rows()
        except Exception as exc:
            self.say(f"⚠️ 读「友军」窗失败（{exc}）—— 这轮当没人 ✓")
            return []
        out = []
        for r in rows:
            text = str(r.get("文本") or "")
            if any(w in text for w in exclude):
                continue
            if own and any(n in text.lower() for n in own):
                self.say(f"   （「{text[:20]}」是自己的号 —— 不算占点 ✓）")
                continue
            km = anomalies.distance_km(str(r.get("距离") or ""))
            if km == float("inf"):
                # **距离没读出来** ✗ —— 用户口径（2026-10-21）："**100KM 内有友军
                # 就是友军再刷**" ✓。窗里既然有**名字**（这扇窗里没有建筑 ✓ 都是船 ✓），
                # 那多半是有人 ✓ —— 距离读不出就**按有人算** ✓（宁可少进一个点 ✗）。
                self.say(f"   （「{text[:20]}」距离没读出来 ✗ —— 按**有人**算 ✓）")
                km = 0.0
            elif km > float(max_km):
                continue
            out.append({"距离": r.get("距离", ""), "文本": text,
                        "km": km, "框": r.get("框")})
        out.sort(key=lambda x: x["km"])
        if out:
            listed = "、".join(f"{o['距离']} {o['文本'][:14]}" for o in out[:3])
            self.say(f"   「友军」窗里**有人**：{len(out)} 条在 {max_km:g} km 内"
                     f"（{listed}）")
        return out

    # ================= 动（输入 —— 自动置顶 ✓）=================

    def press(self, keys, *, what: str = "") -> list:
        """按一串组合键（拟人 ✓）—— 自动置顶 + 激活 ✓，返回真按了的键 ✓

        .. important::
           2026-10-20 用户反馈"好像有一步按了 alt 没松开" ✗ ——
           按键失败/被打断时，修饰键可能留在设备上 ✓（HID 会丢"松开"包 ✗）。
           所以 **按完一律再全松两遍** ✓（多花 ~60ms，换"绝不卡住" ✓）。
        """
        keys = [k.strip() for k in keys if k and k.strip()]
        if not keys:
            return []
        if what:
            self.say(f"{what}（{'、'.join(keys)}）…")
        try:
            with self.focus():
                time.sleep(0.3)
                hotkey.press_keys(self.km(), keys, rng=self.rng)
        finally:
            self.release_all()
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

    @tagged("无人机")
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

    @tagged("无人机")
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
        # **右键前先拍一张** ✓（用户 2026-10-21："压缩第一次 OCR 时间" ✓）——
        # 菜单是"新画上去的" ✓ 前后一减就知道它盖在哪 ✓（见 menu_rect_by_diff ✓），
        # 于是 OCR 区域能收到**真实菜单面板**那么小 ✓ 块数从 67 掉到 10 上下 ✓。
        try:
            self._pre_click_frame = self.grab()
        except Exception:
            self._pre_click_frame = None
        self.km().mouse(MouseButton.RIGHT)
        time.sleep(self.rng.uniform(0.06, 0.15))
        self.km().mouse(0)
        time.sleep(self.rng.uniform(0.65, 1.10))

    def _menu_present(self, x: int, y: int, *, wait: float = 0.3) -> bool:
        """**右键之后，画面真的多出一块菜单吗** ✓（2~10ms ✓ 最多等 ``wait`` 秒 ✓）

        用户（2026-10-21 23:0x 截图）：**EVE 的「信息」窗又弹出来了** ✗ ——
        根因就在"毫秒级快路"：它**不验证菜单开没开就点** ✗。
        右键要是没开菜单（行被总览重排挪走了 ✓ / 右键丢包 ✓），
        那一下左键就落在**总览行本身**上 ✓ -> 和"选中这一行"的上一发左键凑成
        **双击** ✓ -> 游戏判定"显示信息" ✗✗（这个窗还会挡住后面的行 ✓）。

        判据用 `menu_rect_by_diff` ✓ —— 右键前后两张图一减 ✓ 有新画上去的一块就是菜单 ✓。
        """
        before = getattr(self, "_pre_click_frame", None)
        t0 = time.monotonic()
        while True:
            try:
                if menu_rect_by_diff(before, self.grab(), x, y) is not None:
                    return True
            except Exception:
                return False
            if time.monotonic() - t0 >= wait:
                return False
            time.sleep(0.08)

    def _menu_fast_verify(self, pick: str) -> bool:
        """⚡ 快路点完之后**验证这一下点对了没有** ✓ -> ``True`` / ``False``

        为什么必须验：快路是**纯坐标盲点** ✓（省掉了 OCR ✓），点歪了不能当成功 ✗。
        证据都走 glyph 模板（1~3 ms ✓），不用 OCR ✓：

        * ``warp_default`` / ``warp_0m`` -> HUD 状态字出现「跃迁」✓
          （「跃迁引擎启动」「正在建立跃迁航向」✓ 实测点对了 0.3~0.8 秒就出来 ✓）
        * ``orbit`` -> HUD 变成「环绕中」✓

        认不出 / 超时 -> ``False`` ✓ 调用方记一次失败并**退回 OCR** ✓
        （连败 2 次就停用快路 2 分钟 ✓ —— 位置记错了别一直错下去 ✗）。
        """
        if pick in ("warp_default", "warp_0m"):
            text = ""
            for _ in range(3):                     # 最多 ~0.9 秒等跃迁迹象 ✓
                try:
                    got = self.hud_state_fast()
                except Exception:
                    got = None
                if got:
                    text = got
                    if "跃迁" in text:
                        self.say(f"  ⚡ 快路成功：HUD「{text[:18]}」✓ **没跑 OCR** ✓")
                        return True
                time.sleep(0.3)
            self.say(f"  ⚡ 快路没成（HUD「{text[:16]}」）✗")
            return False
        if pick == "orbit":
            for _ in range(6):                     # 最多 ~1.2 秒等「环绕中」✓
                try:
                    if self.is_orbiting_fast():
                        self.say("  ⚡ 快路成功：HUD 已经「环绕中」✓ **没跑 OCR** ✓")
                        return True
                except Exception:
                    pass
                time.sleep(0.2)
            self.say("  ⚡ 快路没成（HUD 没看到「环绕中」）✗")
            return False
        return False

    def _glyph_menu_click(self, pick: str, img, rect, *, want_km=None,
                          dry_run: bool = False) -> bool:
        """**glyph 快路**：菜单项不跑 OCR，模板匹配到就点 ✓ -> 点到了没有

        用户 2026-10-22 10:1x："**可以优化速度嘛**" ✓ —— 菜单 OCR 一次 1.5~3 秒 ✗，
        而菜单项永远是那几个词 ✓（「环绕」「朝向该处」「锁定目标」「跃迁至 0 m 内」✓）——
        第一次 OCR 时已经顺手学进 :class:`~autobot.glyphs.GlyphBank` ✓，
        之后 ``cv2.matchTemplate`` 认它们只要 **1~3 ms** ✓（快三个数量级 ✓）。

        规矩（少一条都会翻车）✗：

        * **只在第一层菜单用** ✓（``sub_tries == 0`` ✓）—— 子菜单的位置/内容另说 ✗
        * **只认那几个词** ✓，而且**必须落在菜单面板矩形里** ✓（`region` ✓）
          —— 认错就点错地方 ✗（双击弹「信息」窗那种事故 ✓）
        * 跃迁项还要过 :func:`warp_item_matches` ✓（"50 km"和"0 m"必须是真的 ✓）
        * 环绕带距离（子菜单那套开着）时**不许走快路** ✗（这里只能点默认距离那项 ✓）
        * 认不到 / 没学过 / 抛异常 -> ``False`` ✓ 调用方**照旧走 OCR** ✓
          —— 也就是说这条路**只会更快，不会更容易失败** ✓
        """
        patterns = {
            "align": r"朝向",
            "lock": r"锁定",
            # 菜单上的环绕项永远带距离括号 ✓（"环绕（50km）" ✓）——
            # 别把 HUD 那句「环绕中」当成菜单项 ✗（模板库里两个都有 ✓）
            "orbit": r"环绕\s*[（(]",
            "warp_0m": r"跃迁至",
            "warp_default": r"跃迁至",
        }
        pat = patterns.get(pick)
        if not pat:
            return False
        if pick == "orbit" and want_km is not None:
            return False                       # 要挑距离档位 -> 老老实实 OCR ✓
        try:
            bank = self.glyphs
            words = [k for k in bank.tpl if re.search(pat, k)]
            if not words:
                return False
            # **尺度自适应** ✓（换分辨率不重学 ✓ 见 :meth:`glyph_find` ✓）
            hits = self.glyph_find(img, words, region=tuple(rect))
        except Exception:
            return False
        cands: list = []
        for text, boxes in (hits or {}).items():
            flat = str(text).replace(" ", "").replace("　", "")
            if pick in ("warp_0m", "warp_default"):
                if want_km is None or not warp_item_matches(flat, pick, float(want_km)):
                    continue
                # **父项不能点** ✗（"跃迁至(0 m)" / 带 ▶ 的那一项 ✓ 点了只开子菜单 ✓）
                if "▶" in flat or re.search(r"跃迁至[（(]", flat):
                    continue
            for b in boxes:
                cands.append((b[1], str(text), b))
        if not cands:
            return False
        cands.sort(key=lambda c: c[0])                 # 最上面的那个 ✓
        _yy, text, b = cands[0]
        cx, cy = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
        if dry_run:
            self.say(f"  ⚡ glyph 快路（演练）：会点 **{text}**（{cx}, {cy}）✓ —— 没真点 ✗")
            return True
        from .human import human_click, human_move_to

        human_move_to(self.km(), *self.client.to_screen(cx, cy),
                      tolerance=4, rng=self.rng)
        self.km().move_to(*self.client.to_screen(cx, cy))
        human_click(self.km(), rng=self.rng)
        time.sleep(0.3)
        self.say(f"  ⚡ glyph 快路：菜单点中 {text!r} ✓（**没跑 OCR** ✓）")
        self.health.ok("menu")
        return True

    def stray_info_box(self):
        """画面里**多出来的「信息」窗** ✓ -> 框 / ``None``（没有 = 10ms ✓ 不 OCR ✓）"""
        from . import winfind

        if not getattr(self, "_windows", None):
            # **先把已知那几扇窗认出来** ✓ —— 不认的话所有窗都算"多出来的" ✗
            # -> 每扇窗都去 OCR 标题（8 × 0.9 s ✗）。认窗本身有指纹缓存 ✓ 便宜 ✓。
            try:
                self.windows()
            except Exception:
                pass
        try:
            img = self.grab()
            boxes = [b for b, r in winfind.find_boxes(img) if r >= winfind.RATIO_MIN]
        except Exception:
            return None
        known = [b for b in (self._windows or {}).values() if b]
        for b in stray_window_boxes(boxes, known):
            try:
                items = self.ocr.read(img, region=(b[0], b[1], b[2], min(b[3], b[1] + 42)))
                text = "".join(t for t, _s, _bb in items).replace(" ", "")
            except Exception:
                continue
            if "信息" in text:
                return b
        return None

    @tagged("认窗")
    def close_info_window(self) -> bool:
        """**关掉那扇「信息」窗** ✓（用户 2026-10-21 23:0x："把这个跳异常弹窗删了" ✓）

        用户 2026-10-22 02:3x 又补了一句："**这个框再跃迁后需要关掉**" ✓ ——
        所以现在三个时机都叫它 ✓：

        * 跃迁**之前**（`warp_to_anomaly` ✓ 被挡住最要命 ✓）
        * **落地之后**（`flows/rat.py` 的 ``_takeoff`` ✓ 双程都干净 ✓）
        * 打怪期间**每 5 秒顺手看一眼**（``engage_keeper`` ✓ 中途被点出来也清掉 ✓）

        先点的是**底部那个蓝色「关闭」按钮** ✓（用户 2026-10-22 02:4x ✓），
        点完再看一眼、还在才退回点标题栏的 × ✓（见 :func:`info_close_point` ✓）。
        而且**先 OCR 确认标题写着「信息」** ✓ ——
        认错窗就点错地方 ✗，不值得 ✗。没有这扇窗时只花 ~10ms ✓（窗框检测 ✓ 不 OCR ✓）。
        """
        box = self.stray_info_box()
        if not box:
            return False
        from .human import human_click, human_move_to

        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        # 用户 2026-10-22 02:4x："**信息框可以点关闭按钮，下面那个蓝色的**" ✓ ——
        # 优先点底部的「关闭」✓（比标题栏那个小 × 好点 ✓ 容错大 ✓）；
        # 位置按**窗口比例**算 ✓（见 :func:`info_close_point` ✓）。
        # 点完**再看一眼** ✓：还在 -> 退回点标题栏右上角的 × ✓（两道保险 ✓）。
        px, py = info_close_point(box)
        self.say(f"画面里多了一扇「信息」窗（{w}x{h}）✗ —— 点底部「关闭」关掉 ✓")
        with self.focus():
            human_move_to(self.km(), *self.client.to_screen(px, py),
                          tolerance=4, rng=self.rng)
            human_click(self.km(), rng=self.rng)
        time.sleep(0.35)
        if self.stray_info_box() is None:
            return True
        # 「关闭」没点中（窗口尺寸特殊 / 按钮位置变了 ✓）-> 老办法：标题栏 ×
        cx, cy = info_x_point(box)
        self.say("   底部「关闭」没点中 ✗ —— 退回点标题栏的 × ✓")
        with self.focus():
            human_move_to(self.km(), *self.client.to_screen(cx, cy),
                          tolerance=4, rng=self.rng)
            human_click(self.km(), rng=self.rng)
        time.sleep(0.25)
        return True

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

    @tagged("菜单")
    def click_menu_text(self, *, x: int, y: int, pick: str, timeout: float = 25.0,
                        dry_run: bool = False,
                        want_km: float | None = None) -> bool:
        """菜单已弹出 -> **OCR 读文字**挑一项点掉 ✓（菜单模板退休 ✗ 治"模板过期" ✓）

        :param x, y: 刚才右键的点（画面坐标 ✓）—— 菜单就在它附近 ✓
        :param pick: ``"warp_default"`` = 距离**正好等于** ``settings.默认跃迁距离_km`` 的那项
                     （刷怪 ✓，没有就报警 ✗ 绝不乱点）；``"warp_0m"`` = 「跃迁至0m内」（跑路/安全点 ✓）
        :param dry_run: **演练** ✓ —— 该悬停还是悬停（子菜单要开才能验 ✓），
                        但**最后那一下不点** ✗，只把"会在哪点"打出来 ✓
                        （``scripts/check_warp_menu.py`` 用它做**不跃迁**的实弹校验 ✓）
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
        self._menu_cache_load()                  # **跨会话记忆** ✓（重启不用重新学 ✓）
        sub_tries = 0                            # 「跃迁至▶」悬停过几次（最多 2 次 ✓）
        reads = 0                                # 已经 OCR 了几次 ✓（第 3 次开始用宽区域兜底 ✓）
        parent_box = None                        # 父项那块的画面坐标 ✓（悬停用 ✓ 子菜单定位也用它 ✓）
        shot_name = None                         # 本次存下的诊断图名 ✓（**只有真失败才报** ✓）

        # ---- **快路：按上次的位置直接悬停** ✓（第二次以后只读子菜单 ✓）----
        # 用户（2026-10-21）："这个识别右键菜单还是太慢了" ✓ ——
        # 第一层那次 OCR 是为了**找「跃迁至」在哪** ✓；同一个菜单的位置是**稳定的** ✓
        # （第一项永远在光标旁边固定偏移 ✓），所以记下来下次直接用 ✓：
        #   * 直接悬停 -> 只读子菜单那条窄带（~2.5 秒 ✓）-> 点 ✓  = **一次 OCR** ✓
        #   * 悬停错了也不怕 ✗：读不到距离项就**清掉提示**、退回正常流程 ✓
        #     （悬停本身不点任何东西 ✓ 安全 ✓）
        hinted = False
        hover_pt = None                        # 本次悬停在哪（学会"整套动作"用 ✓）
        if pick in ("warp_default", "warp_0m"):
            hint = getattr(self, "_menu_hint", {}).get(pick)
            if hint:
                hx, hy = x + hint[0], y + hint[1]
                self.say(f"  按上次的位置直接悬停（{hx}, {hy}）✓ —— 省一次认菜单 ✓")
                human_move_to(self.km(), *self.client.to_screen(hx, hy),
                              tolerance=5, rng=self.rng)
                self.km().move_to(*self.client.to_screen(hx, hy))
                time.sleep(0.9)
                hinted = True
                sub_tries = 1
                parent_box = (hx - 45, hy - 8, hx + 45, hy + 8)

        # ---- **毫秒级快路**：悬停点 + 点击点都记住了，就一路点下去、不 OCR 了 ✓ ----
        # 用户（2026-10-21）："继续优化 OCR 速度吧，做到**毫秒级** OCR" ✓ ——
        # 识别本身这会儿是 **0 次 OCR** ✓（纯坐标）；剩下的只有子菜单渲染的 UI 延迟 ✓
        # （0.35 秒 ✓ 原来 0.9 ✗）。**验证**靠 HUD 状态字（模板匹配 ✓ ms 级 ✓）：
        #   看到「跃迁引擎启动 / 正在建立跃迁航向」= 这一下点对了 ✓
        #   看不到 -> 记一次失败 ✓，连败 2 次就**停用快路 2 分钟** ✓（回去慢慢 OCR ✓）
        plan = getattr(self, "_menu_plan", {}).get(pick)
        if pick == "orbit" and want_km is not None:
            plan = None                        # 要挑距离档位 -> 快路那套不适用 ✗
        if plan and pick not in _FAST_PICKS:
            plan = None
        if (plan and not dry_run
                and time.monotonic() >= getattr(self, "_menu_fast_off", 0.0)):
            if not self._menu_present(x, y):
                # **右键没开菜单 -> 绝对不能盲点** ✗✗（用户 2026-10-21 23:0x 的截图就是这条 ✓）
                # 那一发会落在**总览行本身**上 ✓ -> 和"选中行"的上一发左键凑成**双击** ✓ ->
                # 游戏判定"显示信息" -> 弹出 EVE「信息」窗 ✗（挡视线、挡点击 ✓）。
                self.say("  ⚡ 右键没开菜单 ✗ —— 这一发**不盲点**（盲点 = 双击 = 弹「信息」窗 ✗）")
                self._menu_plan = {}              # 位置记错了 ✓ 整套作废 ✓
                self._menu_cache_save()
                plan = None
        if plan and not dry_run and time.monotonic() >= getattr(self, "_menu_fast_off", 0.0):
            hdx, hdy, cdx, cdy = plan
            hx, hy = x + hdx, y + hdy
            cx2, cy2 = x + cdx, y + cdy
            self.say(f"  ⚡ 记得这套动作（悬停 {hx},{hy} -> 点 {cx2},{cy2}）"
                     f"—— **0 次 OCR** ✓")
            human_move_to(self.km(), *self.client.to_screen(hx, hy),
                          tolerance=5, rng=self.rng)
            self.km().move_to(*self.client.to_screen(hx, hy))
            time.sleep(0.35)                      # 子菜单渲染 ✓（0.9 太久了 ✗）
            # **悬停完必须把鼠标挪到"真正要点的那一项"上** ✓✓
            # （用户教的：右键菜单贴着光标开 ✓，父项一悬停，**子菜单贴着父项**开 ✓，
            #   要点的那一项在子菜单里 —— 位置和悬停点**不是同一个点** ✗）
            # 2026-10-22 复查发现：这段原来漏了这一步 ✗ —— 一直点在悬停点（= 父项）上 ✗，
            # 所以"⚡ 0 次 OCR 快路"**从来没真正成过** ✗（每次都"快路没成"退回 OCR ✓）。
            if (cx2, cy2) != (hx, hy):
                human_move_to(self.km(), *self.client.to_screen(cx2, cy2),
                              tolerance=3, rng=self.rng)
                self.km().move_to(*self.client.to_screen(cx2, cy2))
                time.sleep(0.12)                  # 移过去再点 ✓（别在子菜单上划过就点 ✗）
            human_click(self.km(), rng=self.rng)
            time.sleep(0.2)
            if self._menu_fast_verify(pick):
                return True
            self._menu_fast_fails = getattr(self, "_menu_fast_fails", 0) + 1
            self.say(f"  ⚡ 快路没成 ✗ —— 第 {self._menu_fast_fails} 次，退回 OCR ✓")
            if self._menu_fast_fails >= 2:
                self._menu_fast_off = time.monotonic() + 120.0
                self._menu_fast_fails = 0
                self._menu_plan = {}              # 记错的动作全部作废 ✓
                self._menu_cache_save()           # 落盘的也一起作废 ✓（别重启又用错的 ✗）
                self.say("  ⚡ 连败两次 —— **暂停快路 2 分钟** ✓（这段时间老老实实 OCR ✓）")
            # 落回 OCR：菜单多半已经关了，交给调用方重开 ✓

        # 目标距离（km）：**只有跃迁**才换算 ✓（刷怪 = 默认跃迁距离 ✓；跑路 = 0 ✓）
        # 环绕/朝向/锁定**不能**被赋值 ✗ —— 2026-10-22 01:5x 实弹：这里原来无条件算
        # 距离 ✗ -> 环绕也被当成"要读距离子菜单" ✗ -> 只悬停不点 ✗ -> 12 连败 8% ✗
        # （见 :func:`menu_target_km` ✓）
        want_km = menu_target_km(
            pick, param=want_km,
            warp_default=float(getattr(self.settings, "默认跃迁距离_km", 60.0)))

        while time.monotonic() < deadline:
            view = grab_frame(self.client, settle=0.2)
            h, w = view.image.shape[:2]
            # **先读紧的**（菜单面板那一块 ✓）；
            # 连着两次没结果就退到**宽区域**兜底 ✓（预测失手也不会瞎 ✓）。
            # 用户（2026-10-21）："这个识别右键菜单还是太慢了" ✓ —— 见 menu_rect ✓。
            wide = reads >= 2
            reads += 1
            if sub_tries and parent_box is not None:
                # 子菜单：**只读父项旁边那条窄带** ✓（260px ✓ 快一倍多 ✓）
                rx0, ry0, rx1, ry1 = menu_sub_region(parent_box, w, h, wide=wide)
            else:
                rx0, ry0, rx1, ry1 = menu_read_region(x, y, w, h,
                                                      sub=False, wide=wide)
            # **右键前后一减，菜单面板的精确矩形就到手了** ✓（2~5 ms ✓）
            # 区域从"预测的 320×380"再收到**真实菜单**（~150×300 ✓）——
            # 背景总览行全部排除 ✓ -> OCR 块数从 67 掉到 10 上下 ✓（第一次慢的根因 ✓）。
            # 注意：是**替换**预测区域 ✓ 不是跟它取并集 ✗（并集只会更大更慢 ✗）。
            pre = getattr(self, "_pre_click_frame", None)
            menu_seen = False
            if not wide and pre is not None:
                got = menu_rect_by_diff(pre, view.image, x, y)
                if got is None:
                    # 第一次常常差不出东西 ✗ —— 刚右击那一下**行高亮还在动画** ✓（整行都在变 ✗），
                    # 连通块会宽到被过滤掉 ✓。等 0.25 秒再拍一张重试一次 ✓（便宜 ✓）。
                    time.sleep(0.25)
                    view = grab_frame(self.client, settle=0.1)
                    got = menu_rect_by_diff(pre, view.image, x, y)
                if got is not None:
                    gx0, gy0, gx1, gy1 = got
                    if (80 <= gx1 - gx0 <= 720 and 40 <= gy1 - gy0 <= 720):
                        rx0, ry0, rx1, ry1 = gx0, gy0, gx1, gy1
                        menu_seen = True
                        self.say(f"  菜单面板 = {gx1 - gx0}×{gy1 - gy0}"
                                 f"（右键前后差分 ✓ 只读这一块 ✓）")
            # 没有"右键前那一帧"（比如菜单是上一次点到现在的 ✓）-> **按"连续黑底 + 一圈亮线"兜底** ✓
            # 用户（2026-10-21）："不同总览菜单右键**长度和宽度可能不同** ✓，
            # 窗口是**连续黑色**且边框是**一条白线**" ✓ —— 见 menu_rect_by_black_box ✓
            # （内部中位亮度 11 ✓ 边框中位 37 夹着 194~200 的白段 ✓ 只认"外圈比内部亮" ✗ 不认颜色 ✓）
            elif not wide and parent_box is None:
                got = menu_rect_by_black_box(view.image, x, y)
                if got is not None:
                    gx0, gy0, gx1, gy1 = got
                    # **尺寸不做死** ✓（用户说长宽会不同 ✓），只挡掉明显不合理的 ✓
                    if (60 <= gx1 - gx0 <= 900 and 40 <= gy1 - gy0 <= 900):
                        rx0, ry0, rx1, ry1 = gx0, gy0, gx1, gy1
                        menu_seen = True
                        self.say(f"  菜单面板 = {gx1 - gx0}×{gy1 - gy0}"
                                 f"（**黑底 + 亮边**兜底 ✓ 没有右键前那一帧时用 ✓）")
            # **glyph 快路** ✓：菜单项就那几个固定词 ✓ 学过之后 1~3 ms ✓
            # 用户 2026-10-22 10:1x："**可以优化速度嘛**" ✓ —— 跑路里两次菜单 OCR
            # （朝向 + 跃迁）原来各要 1.5~3 秒 ✗，现在最多 ~0.1 秒 ✓（见 _glyph_menu_click ✓）。
            if (menu_seen and not wide and sub_tries == 0 and not hinted
                    and self._glyph_menu_click(pick, view.image,
                                               (rx0, ry0, rx1, ry1),
                                               want_km=want_km, dry_run=dry_run)):
                return True
            items_raw = None
            # **放大再 OCR** ✗：菜单字太小，实测数字 **7 会认成 5** ✗
            #（"点中 50km内"结果船跳了 70 ✗ 的血案 ✓）。
            # 2026-10-21 实测（同一块菜单 ✓）：1.0 -> 4.6~5.3 秒 ✗，
            # 1.5 -> 2.5~2.9 秒 ✓ —— **放大反而更快** ✓
            #（小字会 detect 出一堆碎框 ✗ 碎框才是慢的原因 ✓），所以统一 1.5 ✓。
            zoom = 1.5
            sub = view.image[ry0:ry1, rx0:rx1]
            if not sub.size:
                items = []
            elif zoom != 1.0:
                big = cv2.resize(sub, None, fx=zoom, fy=zoom,
                                 interpolation=cv2.INTER_CUBIC)
                # **两段式 OCR** ✓（用户 2026-10-21："OCR 单帧识别速度" ✓）：
                # 只检测（~0.5 s）+ 只识别关心的块（~20 ms/块 ✓）——
                # 老路 rec 逐块认 67 块要 2.9 s ✗（大半是背景总览的字 ✗）。
                items = [(t, s, (int(b[0] / zoom), int(b[1] / zoom),
                                 int(b[2] / zoom), int(b[3] / zoom)))
                         for t, s, b in self.ocr.read_fast(
                             big, min_h=10, max_h=60, min_w=16, max_w=300,
                             max_boxes=16)]
            else:
                items = self.ocr.read(view.image, region=(rx0, ry0, rx1, ry1))
            # **顺手学成模板** ✓（用户 2026-10-21："做到毫秒级 OCR" ✓）——
            # 存的是**没放大的原图**那块 ✓，下次 matchTemplate 就在同一尺度上找 ✓。
            # 菜单项就那几个词 ✓ 学一次之后 ms 级 ✓（换分辨率会自动认不出 -> 再学 ✓）
            try:
                self.glyphs.learn(sub, items)
            except Exception:
                pass
            if getattr(self, "_menu_shot_n", 0) < 6:      # 诊断落盘：每次会话最多六张 ✓
                n = getattr(self, "_menu_shot_n", 0) + 1
                self._menu_shot_n = n
                ts = time.strftime("%Y%m%d_%H%M%S")
                try:
                    p = self.profile_dir / "yolo" / f"menu_shot_{ts}_{n}.png"
                    cv2.imwrite(str(p), view.image)
                    (self.profile_dir / "yolo" / f"menu_ocr_{ts}_{n}.txt").write_text(
                        "\n".join(f"{t}\t{b}" for t, _s, b in items), encoding="utf-8")
                    # **存图但不刷日志** ✓（用户 2026-10-22 02:4x："**日志中出现了诊断存图**" ✗）——
                    # 每次读菜单都存一张、都打一行 = 正常跑也一堆噪声 ✓；
                    # 真读不出来（下面失败分支）才把这个文件名报出来 ✓ 一样能破案 ✓。
                    shot_name = p.name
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
            # （目标距离已在上面的循环外算好 ✓ —— 这里别再算一遍 ✗：每轮重算会把
            #   ``param`` 覆盖掉 ✓ 环绕那套就废了 ✗）
            cands = []
            dist_cands: list = []                 # 环绕距离子菜单里的候选（按差排序 ✓）
            parent_rows: list[list] = []          # 只有「跃迁至 ▶」（没距离）的行 ✓
            for row in rows:
                row.sort(key=lambda c: c[2][0])           # 行内按 x ✓
                flat = "".join(c[1] for c in row).replace(" ", "").replace("　", "")
                if pick == "align":
                    # **「朝向该处」** ✓ —— 用户 2026-10-21："跑路少了一个朝向"
                    # 口径原文（2026-10-20）："先收无人机，**朝向安全点**、
                    # 没有识别到安全点框，就**朝向建筑**，敌对列表中有人，直接放弃无人机跳走"
                    # —— 也就是说跑路要**先朝向、再跃迁** ✓（先对上方向，起跳更快 ✓）。
                    # 它和「环绕」「锁定」一样是**直接项** ✓，没有子菜单 ✓
                    if "朝向" in flat:
                        y_top = min(c[0] for c in row)
                        hit_t, hit_b = next(
                            ((t2, bx) for _y, t2, bx in row if "朝向" in t2),
                            (flat, row[0][2]))
                        cands.append((y_top, hit_t,
                                      rx0 + hit_b[0], rx0 + hit_b[2],
                                      ry0 + (hit_b[1] + hit_b[3]) // 2))
                    continue
                if pick == "orbit":
                    # 用户："直接点击环绕就可以" ✓ —— 认「环绕」那行
                    # 2026-10-21 23:5x 用户补："**15km 就是菜单中的可选择项**" ✓ ——
                    # 带了 ``want_km`` 就**悬停父项**读距离子菜单 ✓（和「跃迁至 ▶」一个套路 ✓），
                    # 没带（或读不到）才点它自己那块（= 游戏默认距离 ✓）
                    if want_km is None and "环绕" in flat:
                        y_top = min(c[0] for c in row)
                        hit_t, hit_b = next(
                            ((t2, bx) for _y, t2, bx in row if "环绕" in t2),
                            (flat, row[0][2]))
                        cands.append((y_top, hit_t,
                                      rx0 + hit_b[0], rx0 + hit_b[2],
                                      ry0 + (hit_b[1] + hit_b[3]) // 2))
                        continue
                    if want_km is not None and "环绕" in flat:
                        y_top = min(c[0] for c in row)
                        hit_t, hit_b = next(
                            ((t2, bx) for _y, t2, bx in row if "环绕" in t2),
                            (flat, row[0][2]))
                        parent_rows.append([(y_top, hit_t, hit_b)])   # 悬停它 ✓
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
                # **按「块」判，不按「行」判** ✓（2026-10-21 00:36 实弹 ✗）：
                # 菜单开在总览窗上时，一个 OCR **行**里会同时有
                #   背景总览（45 km 灾难皮特姆 …）+ 父菜单（跃迁至(0 m)）+ 子菜单（0m内 / 10 km内）
                # 三样东西 ✗ —— 老代码把整行拼成 flat 再看，`is_parent` 一命中
                # **整行就跳过了** ✗（连子菜单里的「0 m 内」一起扔掉 ✗）。
                # 现在只拿**单个块**判断：父项 / 直接项 / 子菜单项 各判各的 ✓。
                for _by, t2, bx in row:
                    tt = t2.strip().replace(" ", "").replace("　", "")
                    if not tt:
                        continue
                    if "跃迁至" in tt:
                        # **父项（带 ▶ 或距离被括号包着）不能直接点** ✗（00:27 实弹 ✓）：
                        #      »  跃迁至（0 m）   ▶
                        # 点它只会开子菜单、船不动 ✗（"点完了但没看到跃迁迹象" ✗）。
                        # **没距离的「跃迁至」也是父项** ✓ —— OCR 有时**读不到那个 ▶** ✗
                        # （2026-10-21 00:4x 用户："现在跳不了异常了" ✗ 就是这个：
                        #  刷怪那边父项被 OCR 读成光秃秃的"跃迁至" ✓，
                        #  老代码 `km is None -> continue` 把它当垃圾扔了 ✗ -> 从不悬停 ✗ -> 没子菜单 ✗）。
                        km = warp_km_in_line(tt)
                        if (km is None or "▶" in tt
                                or re.search(r"跃迁至[（(]", tt)):
                            parent_rows.append([(_by, t2, bx)])
                            continue
                        if abs(km - want_km) > 0.01:
                            continue
                        if not warp_item_matches(tt, pick, want_km):
                            continue
                        cands.append((_by, t2, rx0 + bx[0], rx0 + bx[2],
                                      ry0 + (bx[1] + bx[3]) // 2))
                        continue
                    # 子菜单里那些 **不带「跃迁至」** 的距离项（"0m内" / "10 km内" ✓）——
                    # 只有**悬停过**才认 ✓（第一层里不带「跃迁至」的裸距离是背景字 ✗）
                    if sub_tries > 0 and re.search(r"\d[\d.,]*(km|m)内", tt, re.I):
                        km = warp_km_in_line(tt, allow_inner=True)
                        if km is None or abs(km - want_km) > 0.01:
                            continue
                        cands.append((_by, t2, rx0 + bx[0], rx0 + bx[2],
                                      ry0 + (bx[1] + bx[3]) // 2))
                    # **环绕距离子菜单** ✓（用户 23:5x："15km 就是菜单中的可选择项" ✓）——
                    # 悬停「环绕（50km）」之后才认 ✓（第一层里裸距离是背景字 ✗）；
                    # 不像跃迁那样"必须正好相等"✗ —— 取**最接近目标**的那项 ✓（后面挑 ✓）
                    elif (sub_tries > 0 and pick == "orbit" and want_km is not None
                          and re.fullmatch(r"\d[\d.,]*(km|m)?内?", tt, re.I)):
                        okm = anomalies.distance_km(tt)
                        if okm is not None and okm != float("inf"):
                            dist_cands.append((okm, _by, t2,
                                               rx0 + bx[0], rx0 + bx[2],
                                               ry0 + (bx[1] + bx[3]) // 2))
            if not cands and dist_cands:
                # **环绕距离**：菜单里就那几档（用户："10 15 20 25 30 这几个" ✓）——
                # 取和目标**最接近**的 ✓（目标 48 -> 30 那档 ✓；12 -> 15 ✓）
                opts = [c[0] for c in dist_cands]
                best = pick_orbit_distance(opts, want_km)
                if best is not None:
                    entry = next(c for c in dist_cands if c[0] == best[0])
                    _km2, _by, t2, xl, xr, ymid = entry
                    shown = "/".join(f"{k:g}" for k in sorted(set(opts)))
                    self.say(f"  环绕距离：菜单里有 {shown}（目标 {want_km:g}km）"
                             f" -> 点 **{t2.strip()}**（差 {best[1]:g}km ✓）")
                    cands.append((_by, t2, xl, xr, ymid))
            if cands:
                cands.sort(key=lambda c: c[0])             # 最上面的 ✓
                self.say("  候选：" + " | ".join(c[1] for c in cands[:4]))
                _t, flat, xl, xr, ymid = cands[0]
                human_move_to(self.km(), *self.client.to_screen((xl + xr) // 2, ymid),
                              tolerance=5, rng=self.rng)
                self.km().move_to(*self.client.to_screen((xl + xr) // 2, ymid))
                if dry_run:
                    self.say(f"  【演练】（{xl + xr} // 2 = {(xl + xr) // 2}, {ymid}）"
                             f"会点：{flat!r} ✓ —— **没真点** ✗")
                    return True
                human_click(self.km(), rng=self.rng)
                time.sleep(self.rng.uniform(0.35, 0.85))
                self.say(f"  菜单点中：{flat!r} ✓")
                self.health.ok("menu")
                # **学会整套动作** ✓（悬停点 + 点击点相对右键点的偏移 ✓）——
                # 下次同一种菜单直接走"0 次 OCR"的快路 ✓（见上面 ⚡ 那段 ✓）
                # 直接项（环绕 / 跃迁到 0m）没有"悬停父项"这一步 ✓ -> 悬停点就用点击点 ✓
                if (not dry_run and pick in _FAST_PICKS
                        and not (pick == "orbit" and want_km is not None)):
                    if not hasattr(self, "_menu_plan"):
                        self._menu_plan = {}
                    hp = hover_pt if hover_pt is not None else (
                        (xl + xr) // 2, ymid)
                    self._menu_plan[pick] = (hp[0] - x, hp[1] - y,
                                             (xl + xr) // 2 - x, ymid - y)
                    self._menu_fast_fails = 0
                    self._menu_cache_save()      # **落盘自学习** ✓（重启也记得 ✓）
                    self.say("  ⚡ 记住了这一步（下次同种菜单**不用 OCR** ✓）")
                return True
            if hinted:
                # 快路没认到 ✗ -> **清掉提示、退回正常流程** ✓（别在错的路上耗死 ✗）
                hinted = False
                if hasattr(self, "_menu_hint"):
                    self._menu_hint.pop(pick, None)
                    self._menu_cache_save()       # 提示点也一起作废 ✓（落盘的 ✓）
                sub_tries = 0
                parent_box = None
                reads = 0
                self.say("  按上次位置没认到 ✗ —— 退回正常流程（重读第一层 ✓）")
                continue
            # （原来这里有"这侧没扫到 -> 换另一侧再读" ✓ —— 2026-10-20 改成
            #   **第一层左右一起读**了 ✓，这一步就没用了 ✓ 删掉省一轮 ✗）
            pt = warp_parent_hover_point(parent_rows, rx0, ry0) if sub_tries < 2 else None
            if pt is not None:
                # 实测：**悬停**「跃迁至▶」会弹出子菜单 ✓（别点 ✗ —— 点有时会把
                # 整个菜单点没 ✗）；悬停后没看到子菜单就再悬一次 ✓（最多两次 ✓）
                sub_tries += 1
                xl, xr, ymid = pt
                # 记下父项那块的**画面坐标** ✓ —— 下一步子菜单就**贴着它**开 ✓
                # （实测：刷怪贴父项右边 ✓ / 贴屏幕右边缘时贴父项左边 ✓ 见 menu_sub_region ✓）
                parent_box = (xl, ymid - 8, xr, ymid + 8)
                hover_pt = ((xl + xr) // 2, ymid)      # 悬停点（画面坐标 ✓ 学动作用 ✓）
                if pick in ("warp_default", "warp_0m"):
                    # **记住位置** ✓：下次同一种菜单直接悬停到这里 ✓（省一次 OCR ✓）
                    if not hasattr(self, "_menu_hint"):
                        self._menu_hint = {}
                    self._menu_hint[pick] = ((xl + xr) // 2 - x, ymid - y)
                    self._menu_cache_save()       # 落盘 ✓（重启也记得 ✓）
                self.say("  直项里没有 —— **悬停**带 ▶ 的那一项，等子菜单 ✓")
                human_move_to(self.km(), *self.client.to_screen((xl + xr) // 2, ymid),
                              tolerance=5, rng=self.rng)
                # **稳住爪子** ✗：拟人移动的收尾有 1~5px 抖动 ✗ ——
                # 实测：停在菜单项**边缘**上会开一下又收 ✗（用户："鼠标在里面闪" ✓），
                # 抓帧永远抓到"收着"的瞬间 ✗。补一记精确落点（闭环 ≤2px ✓）
                self.km().move_to(*self.client.to_screen((xl + xr) // 2, ymid))
                time.sleep(0.9)                 # 0.7 有点赶 ✓ 子菜单渲染要时间 ✓
                continue
            if pick == "orbit" and want_km is not None and sub_tries >= 2:
                # 悬停两次都没看到**距离子菜单** ✗ -> 别耗到超时 ✓
                # （调用方会退回"点父项 = 游戏默认距离" ✓）
                break
            time.sleep(0.15)
        streak = self.health.fail("menu", pick)
        if pick == "warp_default":
            self.alarm("菜单里没有和「默认跃迁距离」一致的距离项 ✗ —— "
                       "先在游戏里：右键 -> 跃迁至 ▶ -> 设置默认距离 ✓")
        elif pick == "orbit":
            self.say("  菜单里没读到「环绕」项 ✗（菜单没弹出来？）")
        elif pick == "align":
            self.say("  菜单里没读到「朝向该处」项 ✗（菜单没弹出来？）")
        elif pick == "lock":
            self.say("  菜单里没读到「锁定」项 ✗（菜单没弹出来？）")
        else:
            self.say("  菜单里没读到「跃迁至0m内」✗（菜单没弹出来 / 被挡了？）")
        if shot_name:
            # **真失败才报文件名** ✓（正常跑不再刷"诊断存图" ✗ —— 用户 02:4x ✓）
            self.say(f"   （诊断存图 {shot_name} ✓ —— 拿它破案 ✓）")
        # **连续失败要停手** ✓（用户 2026-10-21："需要极高的稳定性" ✓）——
        # 一直在同一个坑里重试 = 白烧时间 + 可能点错东西 ✗。连 3 次就喊停 ✓。
        if streak >= 3:
            self.alarm(f"菜单连续 {streak} 次都没认到 ✗ —— **先停手** ✓ "
                       f"检查：窗口被挡了？UI 缩放变了？游戏卡了？")
        return False

    @tagged("跃迁")
    def warp_to_anomaly(self, rec_or_row) -> bool:
        """点那一行（选中）-> 右键 -> **按文字点「跃迁至…」**（= 你设的默认距离 60 km ✓）

        动手前先核对"这个点真的能送到游戏"（``is_clickable`` ✓）——
        被别的窗口挡住时点击会**静默失效** ✗（实测踩过 ✓）

        .. note::
           菜单项**读文字挑**（不靠模板 ✗ —— 治"模板过期"的老毛病 ✓）；
           跑路/安全点要的是「跃迁至 0 m 内」✗（走 ``pick="warp_0m"`` ✓）
        """
        row = rec_or_row if isinstance(rec_or_row, ScanRow) else self.row_box(rec_or_row)
        # **进新点** ✓：残骸锚点要在落地后重新挑一次 ✓（用户："只识别进点后第一次" ✓）
        self._orbit_pick = None
        # 记下这个点是谁 ✓ —— 落地后去扫描器窗查它现在离船多远 ✓（:meth:`anomaly_km` ✓）
        self._site = rec_or_row if isinstance(rec_or_row, dict) else {
            "ID": getattr(rec_or_row, "id", "") or "",
            "名字": getattr(rec_or_row, "name", "") or "",
        }
        self.release_all()                  # 跃迁前先全松 ✓（防 Ctrl 卡着 ✗）
        # **先看看有没有「信息」窗挡着** ✓（双击总览条目会弹它 ✗ 挡住行就点不到 ✓）
        try:
            self.close_info_window()
        except Exception as exc:
            self.say(f"（查「信息」窗失败：{exc} —— 接着跳 ✓）")
        with self.focus():
            time.sleep(0.35)
            cx = (row.x1 + row.x2) // 2
            cy = (row.top + row.bottom) // 2
            if not is_clickable(self.client, cx, cy):
                raise RuntimeError("那一行点不到（被别的窗口挡了？）—— 不跳 ✗")
            # **不再"先左键选中"** ✗ —— 用户 2026-10-21 23:2x："**这个窗是跳跃到废弃老巢
            # 就会出来的框**" ✓：那扇「信息」窗就是**双击总览行**弹出来的 ✓。
            # 右键本来就会选中这一行 ✓，多那一下左键只会凑成双击 ✗
            # （这台 HID 本来就有"一次点击送两遍"的毛病 ✓ 之前吃过丢包的亏 ✓）。
            self.say("右键目标那一行（右键本身就选中 ✓ 不先左键 = 不会凑成双击弹「信息」窗 ✓）…")
            human_pause(self.rng, (0.15, 0.3))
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
                self.health.fail("warp", "菜单没点到")
                return False
            self.health.ok("warp")
            return self._verify_warp(rec_or_row)

    def health_line(self) -> str:
        """一行稳定性摘要 ✓（面板"预检"和长等待时打出来 ✓）"""
        return self.health.summary()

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

    def _can_use_safespot(self) -> bool:
        """跑路①「安全点」这一级能不能用 ✓ —— **认窗时认到才用** ✓

        2026-10-20 用户："预检没识别安全点，流程是不是就可以直接跳过跳安全点了" ✓
        —— 对 ✓。没认到还去读它，代价是**一次空区域 OCR（实测 ~2 秒 ✓）**：
        老坐标那块根本没窗，读出来必然空 ✗，纯白等 ✓。

        注意：这里**不会**触发整窗重认 ✗ —— ``_win_box`` 的重认白名单只有
        ``scanner / local / spawn`` 三类（:data:`_IMPORTANT_WINDOWS` ✓），
        安全点不在里面 ✓（别把重认那 3~7 秒算到这一级头上 ✗）。

        判据只看认窗结果（``_detected`` ✓）—— 不看档案里有没有坐标 ✓
        （档案里那个"老坐标"正是没认到时用的 ✗，拿它去读必然读不到 ✓）。
        """
        try:
            self.windows()          # 有缓存就复用之 ✓（没跑过认窗才现场认一次 ✓）
        except Exception:
            pass
        return "safespot" in self._detected

    @tagged("跑路")
    def escape(self, *, no_escape: bool = False) -> bool:
        """应急：**收机（按一下）-> 立刻跑** ✓ —— **不等无人机** ✗

        用户（2026-10-19）："如果有敌对出现在总览直接跃迁走**不管无人机**" ✓
        （前天"等全回舱"那条作废 ✗ —— 命比无人机值钱：键照按 ✓ 但绝不等 ✓）

        跑路三级：
            ① 「安全点」窗口那一行（读文字挑 ✓）
            ② 「友军」窗里**最近的一栋建筑**（读文字挑 ✓ 星门跳过 ✗）
            ③ 「跃迁」窗里**最近的建筑**（用户："没有自动跃迁到建筑" ✓ ——
               友军窗空的时候靠它 ✓ 星门跳过 ✗、贴脸的（<1000km）跳过 ✗）

        每一级都是：**先朝向 -> 收机 -> 看敌对总览 -> 跃迁** ✓
        （用户 2026-10-21 15:42 定的顺序："**先朝向好，收无人机，敌对总览按有敌对
        直接跳，无敌对则等无人机收回**" ✓）
        """
        self.release_all()                  # 跑路前先全松 ✓（防修饰键卡着 ✗）
        # **计时** ✓（用户 2026-10-22 10:1x："看一下来敌对时的跃迁速度" ✓）——
        # 从"收到危险"（= 发现敌对那一刻 ✓）算到"确认起跳" ✓，各阶段分开记 ✓。
        t_start = time.monotonic()
        marks: list = []

        def mark(name: str) -> None:
            marks.append((name, time.monotonic() - t_start))

        def finish(ok: bool) -> bool:
            self.say(format_escape_timing(marks, time.monotonic() - t_start))
            return ok

        if no_escape:
            self.alarm("不跑路（no_escape）—— 自己判断 ✗")
            return finish(False)
        self.say("收到危险 —— 按口径走：**朝向 -> 收机 -> 看敌对总览 -> 跳** ✓")

        def wait_drones_home() -> int:
            """**无敌对时**盯无人机窗，**没有无人机了就走** ✓ -> 还剩几架（0 = 全回来了 ✓）

            用户（2026-10-21 16:58）："**不要设置无人机等待秒数，而是应该检测
            还有没有无人机**" ✓ —— 对 ✓：判据是**现场有没有无人机** ✓，
            不是"等够多少秒" ✗。所以这里**一直盯** ✓，`drones_in_space() == 0` 立刻跳 ✓。

            那什么情况下会**不等了**？（都不靠计时器 ✓）
            * **读不到无人机窗** ✗ —— 不知道就别赌 ✓ 直接跳 ✓
            * **期间敌对总览出现人** ✗ —— 命要紧 ✓ 立刻跳 ✓（**1 秒看一次** ✓
              用户 2026-10-22 17:1x："敌对总览只有启动跑路流程后才监控，1s1次" ✓）
            * 被要求停下 ✓
            """
            last = -1
            t_hostile = 0.0
            while True:
                try:
                    if self.should_stop is not None and self.should_stop():
                        self.say("   （被要求停下 —— 不等无人机了 ✓）")
                        return max(last, 0)
                except Exception:
                    pass
                # **跑路流程里才盯敌对总览** ✓ **1 秒一次** ✓
                # 用户 2026-10-22 17:1x："**敌对总览只有启动跑路流程后才监控，1s1次**" ✓ ——
                # 等无人机这段时间正是"要不要继续等"的关键 ✓（有人就不等了直接跳 ✓）。
                now_h = time.monotonic()
                if now_h - t_hostile >= 1.0:
                    t_hostile = now_h
                    if self.hostile_alarm():
                        self.say("   ⛔ 等机的时候「敌对」窗有人（本地也有红名 ✓）"
                                 " —— **不等了，立刻跳** ✓")
                        return max(last, 0)
                try:
                    n = self.drones_in_space()
                except Exception:
                    n = None
                if n is None:
                    # 用户（2026-10-21 17:30）："**读不到无人机窗 是本地无无人机了吧，
                    # 不是读不到窗口了吧**" ✓ —— 对 ✓：
                    # 「太空中的无人机（N/M）」那一节**数字都读不出来**，
                    # 实际就是**本地/太空里没有无人机**了 ✓（有无人机它一定带数字 ✓）。
                    # 所以按 **0 架** 处理 ✓ -> 直接跳 ✓（不因为没数出来就多等 ✗）。
                    self.say("   （数不出架数 ✓ —— 按**本地没有无人机**算 ✓ 直接跳 ✓）")
                    return 0
                if n == 0:
                    self.say("   ✓ **太空里没有无人机了** ✓ —— 可以跳 ✓")
                    return 0
                if n != last:
                    last = n
                    self.say(f"   等无人机回舱… 太空还剩 {n} 架 ✓")
                time.sleep(0.5)

        def escape_steps(row: ScanRow) -> bool:
            """**先朝向 -> 收机 -> 看敌对 -> （无敌对才等机）-> 跃迁** ✓

            用户口径（2026-10-21 15:42）："先朝向好，收无人机，
            敌对总览按有敌对直接跳，无敌对则等无人机收回" ✓
            """
            try:
                align_row(row)                  # ① 先朝向 ✓
            except Exception as exc:
                self.say(f"   （朝向没做成：{exc} ✗ —— 照常往下走 ✓）")
            mark("朝向")                        # ⏱
            try:
                self.recall_drones()            # ② 收机（按一下就走，不等 ✗）
            except Exception as exc:
                self.say(f"   （收机没按成：{exc} ✗ —— 照常跑 ✓）")
            mark("收机")                        # ⏱
            # ③ 敌对总览：有人 -> **直接跳** ✓（不等无人机 ✓）——
            #    但**先看本地列表有没有敌方** ✓（用户 17:0x ✓ 见 hostile_alarm ✓）
            if self.hostile_alarm():
                self.say("   ⛔ 敌对窗有人（本地也有红名 ✓）—— **不等无人机，直接跳** ✓")
            else:
                wait_drones_home()              # ④ 无敌对 -> 等收回 ✓
            mark("看敌对/等机")                  # ⏱
            ok = warp_row(row)                  # ⑤ 跃迁（warp_row 里不再重复朝向 ✓）
            mark("跃迁+确认")                    # ⏱
            return ok

        def align_row(row: ScanRow) -> bool:
            """**先朝向**这一行 ✓（用户 2026-10-21："跑路少了一个朝向" ✓）

            口径原文（2026-10-20）："先收无人机，**朝向安全点**、没有识别到安全点框，
            就**朝向建筑**，敌对列表中有人，直接放弃无人机跳走" ✓ ——
            也就是：**朝向 → 再跃迁** ✓（先对准方向，起跳不用等转向 ✓）。
            2026-10-21 15:42 又明确了完整顺序 ✓（见 :func:`escape_steps` ✓）。

            点「朝向该处」之后菜单会自己关掉 ✓；点不到也**不影响后面跃迁** ✗
            （朝向只是加速 ✓ 命还是要跑 ✓）。
            """
            cx = (row.x1 + row.x2) // 2
            cy = (row.top + row.bottom) // 2
            self._right_click_at(cx, cy)
            if self.click_menu_text(x=cx, y=cy, pick="align"):
                self.say("   ↪ 朝向 ✓（先对准方向，起跳更快 ✓）")
                time.sleep(0.25)
                return True
            self.close_menu_safe()
            return False

        def warp_row(row: ScanRow) -> bool:
            """右键这一行 -> 读文字点「跃迁至 0m」✓ -> **确认真起跳** ✓

            .. note::
               朝向/收机/等机**都在** :func:`escape_steps` 里做过了 ✓，
               这里**只跃迁** ✓（老代码在这里又朝向了一次 ✗ 会白开两遍菜单 ✗）。
            """
            cx = (row.x1 + row.x2) // 2
            cy = (row.top + row.bottom) // 2
            self._right_click_at(cx, cy)
            if not self.click_menu_text(x=cx, y=cy, pick="warp_0m"):
                return False
            # 点了得**真跳** ✗：状态区出现跃迁字样 / 速度 AU/s ✓ 都算
            # **先走 glyph 快路** ✓（用户 2026-10-22 10:1x："可以优化速度嘛" ✓）——
            # HUD 状态字学过之后 1~3 ms ✓，原来每 0.8 秒才问一次 OCR（缓存 ✓ 但第一次要 1.4 s ✗）。
            # 每 4 次（≈0.8 s ✓）仍然问一次慢的 ✓ —— 没学过 glyph 也照旧能确认 ✓ 不退化 ✗。
            for i in range(32):                       # 0.2 × 32 = 6.4 秒（和原来一样 ✓）
                time.sleep(0.2)
                try:
                    fast = self.hud_state_fast()
                except Exception:
                    fast = None
                if fast and "跃迁" in fast:
                    self.say(f"   ✅ 状态确认：跃迁 ✓ 船真走了 ✓"
                             f"（模板 {i * 0.2:.1f} 秒 ✓ 没等 OCR ✓）")
                    return True
                if i % 4 != 3:
                    continue                          # 快的没认到 -> 20ms 后再看 ✓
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
            # **预检就没认到安全点窗 -> 直接跳过这一级** ✓
            # 2026-10-20 用户点出：认窗时没有「安全点」这一扇，跑路①还去读它 ✗ ——
            # 白等一次空区域 OCR（实测约 2 秒 ✓）。量不大，但逃命时没必要 ✗。
            has_safespot = self._can_use_safespot()
            if not has_safespot:
                self.say("跑路①：**跳过** ✗（预检没认到「安全点」窗 —— 别在逃命时白等 ✗）")
            else:
                self.say("跑路①：读「安全点」窗，右键那一行…")
            row = None
            try:
                if has_safespot:
                    box = self._win_box("safespot", "安全点")
                    x1, y1, x2w, y2w = box
                    img = self.grab()
                    patch = img[y1:y2w, x1:x2w]
                    # **上次读到的行先复用** ✓（用户 2026-10-22 10:1x："可以优化速度嘛" ✓）——
                    # 安全点这一行**基本不变** ✓，窗口画面没变（差分 <1.5 ✓）就直接用 ✓，
                    # 省掉一次 1~2 秒的 OCR ✓。窗一挪/换了书签 -> 差分变大 -> 老实重读 ✓。
                    cached = getattr(self, "_safespot_cache", None)
                    if cached is not None:
                        old_patch, old_row = cached
                        if (getattr(old_patch, "shape", None) == patch.shape
                                and float(cv2.absdiff(old_patch, patch).mean()) < 1.5):
                            row = old_row
                            self.say("   安全点行用上次记下的 ✓（窗没变 ✓ 省一次 OCR ✓）")
                    if row is None:
                        items = self.ocr.read(img, region=tuple(box))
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
                            self._safespot_cache = (patch.copy(), row)   # 下次直接用 ✓
                            self.say(f"   瞄到：{_tp!r} ✓")
            except Exception as exc:
                self.say(f"   （读安全点窗失败：{exc} ✗）")
            if row is None and has_safespot:
                self.say("   安全点窗里没读到行 ✗（窗关着？）—— 换友军窗 ✓")
            mark("找目标")                       # ⏱（读安全点窗 OCR 是大头 ✓）
            if row is not None and escape_steps(row):
                self.say("✅ 跃迁指令已发（安全点）")
                return finish(True)
            if row is not None:
                # 点了没成 -> 记住的行框**作废** ✓（窗挪了/书签变了 ✓ 下次老实重读 ✓）
                self._safespot_cache = None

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
                mark("找目标")               # ⏱
                if escape_steps(row):
                    self.say("✅ 跃迁指令已发（友军窗最近的建筑）")
                    return finish(True)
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
                return finish(False)
            cand = [r for r in rows if "星门" not in r["文本"]]
            # 贴脸的（< 1000 km）跳了也不动 ✗ —— 先挑远一点的 ✓
            far = [r for r in cand
                   if anomalies.distance_au(str(r["距离"])) > 0.0067]
            cand = far or cand
            if not cand:
                self.alarm(f"「跃迁」窗里没有能跳的建筑（{len(rows)} 行 ✗）—— **手动跳** ✗")
                return finish(False)
            r0 = cand[0]
            b = r0["框"]
            mid = (b[1] + b[3]) // 2
            row = ScanRow(index=0, top=mid - 6, bottom=mid + 6,
                          x1=b[0], x2=b[2])
            self.say(f"   最近目标：{r0['距离']} {r0['文本'][:24]} ✓")
            mark("找目标")                   # ⏱
            if escape_steps(row):
                self.say("✅ 跃迁指令已发（「跃迁」窗最近的建筑）")
                return finish(True)
            self.alarm("建筑那条也没点到 —— **手动跳** ✗")
            return finish(False)

    # ================= 挑目标 / 等（监视）=================

    def pick_anomaly(self, *, attempts: int = 3, press_allowed: bool = True) -> dict | None:
        """读扫描器 -> 挑**最近的**要刷的那种 ✓（没有就重扫重试 ✓）

        挑站按距离 ✓，但**跳过刚被人占过的站** ✗（:attr:`cooldown` ✓）——
        不然就是死循环：跳过去 -> 落地发现有人 -> 跳走 -> 下一轮又挑它 ✗。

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
                free, held = self.cooldown.filtered(keepers)
                if held:
                    names = "、".join(site_key(r) for r in held[:4])
                    self.say(f"   跳过刚被人占过的站 {len(held)} 个：{names} ✓")
                if not free:
                    self.say(f"⚠️ 要刷的 {len(keepers)} 个站**全在冷却里** ✗ —— "
                             f"这轮不跳（等人走 / 等冷却过期 ✓）")
                    return None
                t = free[0]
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
        * 给了 ``tick`` 就每 ``settings.心跳秒数``（默认 1 秒 ✓）顺手跑一下 ✓
          （刷怪用它在"无人机空闲"时主动锁定 + 派机攻击 ✓、不在环绕就补一发 ✓；
          不动键鼠的轮次它自己会跳过 ✓）。**四个状态通道都带缓存 ✓ 跑一遍 2~20 ms ✓**
        * 设了 :attr:`should_stop` 且它返回 ``True`` -> 立刻返回 ``"cancelled"`` ✓
        """
        if red_interval is None:
            red_interval = float(getattr(self.settings, "红名检查间隔", 1.0))
        if mod_interval is None:
            mod_interval = float(getattr(self.settings, "装备复查秒数", 60.0))
        # **顺手动作的节奏** ✓（用户 2026-10-22 02:1x："环绕/无人机/敌对/刷怪栏要加实时检测吗" ✓）
        # 四个通道都带缓存/模板 ✓ 跑一遍 2~20 ms ✓ -> 原来写死 6 秒太钝 ✗（怪死了要等 6~8 秒 ✓）。
        # 别塞 fresh 重读 ✗（0.2~0.5 s × 每秒 = 白烧 ✓），也别 < 0.5 秒 ✓（循环本来 sleep(0.25) ✓）。
        tick_interval = max(0.5, float(getattr(self.settings, "心跳秒数", 1.0)))
        t0 = time.monotonic()
        t_red = t0
        t_mod = t0 + mod_interval
        t_log = t0 + 30
        t_stop = t0 + stop_after               # 至少等这么久才许判"结束" ✓
        t_tick = t0 + tick_interval              # 顺手动作（补环绕/补锁/派机 ✓）
        t_hostile = t0 + 2.0                     # 敌对总览窗（没建窗就自动跳过 ✓）
        # **不设上限** ✓（``seconds <= 0`` / ``inf``）—— 用户 2026-10-20：
        # "没有 900s 上限，只看 20s 刷怪窗口还有没有怪" ✓
        # -> 打怪只由 ``stop_when``（空窗 20 秒 ✓）或红名/取消结束 ✓，
        # 不再"时间到就收工" ✗（那样还有怪也会跳走 ✗）。
        unlimited = not (seconds > 0) or seconds == float("inf")
        self.say((f"一直盯（{what}）—— **没有时长上限** ✓（只看判据）✓"
                  if unlimited else
                  f"等 {seconds:g} 秒（{what}）")
                 + f" —— 期间每 {red_interval:g} 秒看一眼本地 ✓")
        while True:
            if self.should_stop is not None and self.should_stop():
                self.say(f"被要求停下（{what}）✓")
                return "cancelled"
            now = time.monotonic()
            left = float("inf") if unlimited else t0 + seconds - now
            if left <= 0:
                return "done"
            if now >= t_hostile:
                t_hostile = now + float(getattr(self.settings, "敌对检查间隔", 5.0))
                # **打怪期间只看本地列表** ✓（用户 2026-10-22 17:1x：
                # "**敌对总览只有启动跑路流程后才监控，1s1次**" ✓）——
                # 敌对总览只给**跑路**用 ✓（要不要等无人机 / 直接跳 ✓ 见 `escape` ✓）；
                # 这里 5 秒一次的窗口扫描已经去掉了 ✓（窗口挪了还会误报 ✗ 16:40 那次 65 秒 ✓）。
                # 本地红名那边是 **1 秒一次** ✓ 才是第一道防线 ✓。
                pass
            if tick is not None and now >= t_tick:
                t_tick = now + tick_interval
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
                if unlimited:
                    self.say(f"  （{what}中… 已 {now - t0:.0f} 秒 ✓ 没上限 ✓）")
                else:
                    self.say(f"  （{what}还剩 {max(0.0, left):.0f} 秒）")
                # **顺便报一行稳定性** ✓（长等待时最需要看见"有没有在退化" ✓）
                try:
                    line = self.health_line()
                    if line and line != "（还没有动作 ✓）":
                        self.say(f"     稳定性：{line}")
                except Exception:
                    pass
                t_log = now + 60
            time.sleep(0.25)

    @tagged("落地")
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
        期间照旧：**本地红名每 1 秒** ✓（红 -> ``"red"`` ✓）；
        敌对总览**不在这里扫** ✗（用户 2026-10-22 17:1x："敌对总览只有启动跑路流程后才监控" ✓）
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
                # **跃迁途中也只靠本地红名** ✓（用户 2026-10-22 17:1x：
                # "敌对总览只有启动跑路流程后才监控" ✓ —— 这里不再扫敌对窗 ✓）
                pass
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
        # **现场认到几个**要说清楚 ✓ —— ``wins`` 里混着"档案/老坐标兜底"的 ✓，
        # 只看 8/8 会以为全认到了（2026-10-20 用户就是被这个误导的 ✗）。
        live = [winfind.CLASS_CN.get(c, c) for c in winfind.CLASSES
                if c in self._detected]
        defaulted = [n for n in got if n not in live]
        if defaulted:
            self.say(f"   现场认到 {len(live)} 个；其余 {len(defaulted)} 个用"
                     f"档案/老坐标兜底：{'、'.join(defaulted)}")
            if "安全点" in defaulted:
                self.say("   → 跑路① 会**直接跳过**「安全点」✗（别在逃命时白等 ✓）；"
                         "想用它：把窗开着 -> 重启面板重认 ✓")
        else:
            self.say(f"   现场认到 {len(live)} 个（全部 ✓）")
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

        # **采样先开出去** ✓ —— 下面读扫描器（OCR 几秒）的工夫它就采完了 ✓
        # （2026-10-20 用户："装备检测和异常检测之间差了 4 秒" ✓）
        st_task = self.module_status_async()
        t_mod = time.monotonic()

        rows = self.read_anomalies()
        keepers = sorted((r for r in rows if r["keep"]),
                         key=lambda r: anomalies.distance_au(r["距离"]))
        self.say(f"扫描器读到 {len(rows)} 条，要刷的有 {len(keepers)} 个：")
        for i, r in enumerate(keepers[:5]):
            self.say(f"   {'★最近' if i == 0 else '     '} {r['距离']:<10} "
                     f"{r['ID']:<8} {r['名字']}")
        if len(keepers) > 5:
            self.say(f"   …… 还有 {len(keepers) - 5} 个")

        ready = st_task.done
        t_scan = time.monotonic() - t_mod
        t_wait0 = time.monotonic()
        st = st_task.result() or []
        waited = time.monotonic() - t_wait0
        if st:
            # 采样和读扫描器是**并行**的 ✓ —— 把实情打出来 ✓（一眼看出省没省 ✓）
            self.say(f"   （扫描器用了 {t_scan:.1f} 秒；装备采样"
                     + ("已并行采完 ✓ 没额外占时间 ✓" if ready
                        else f"又等了 {waited:.1f} 秒 ✗") + "）")
        for i, d in enumerate(st):
            self.say(f"   装备#{i + 1}  峰值 {d['peak']:>4d}px / 波动 {d['spread']:>3d}px / "
                     f"转动 {d.get('motion', 0):>3d}  "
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


def lock_wait_seconds(km: float) -> float:
    """**等锁定最多多久** ✓（秒 ✓）—— 越远锁得越慢 ✓

    用户 2026-10-20：锁定上限 **63 km** ✓。固定等 6 秒在 56km 上会**不够** ✗
    （锁还没完成就按 F = 空按 ✗，2026-10-19 的旧日志就是这么翻的 ✓）。
    规则：20km 以内 6 秒；往上**每 6km 多等 1 秒**，最多 +6 秒（12 秒封顶 ✓）。

    >>> lock_wait_seconds(10)
    6.0
    >>> lock_wait_seconds(56)
    12.0
    """
    return 6.0 + min(6.0, max(0.0, float(km) - 20.0) / 6.0)


def menu_rect(x: int, y: int, w: int, h: int, *, width: int = 300,
              height: int = 330) -> tuple:
    """**预测**菜单面板大概在哪 ✓ -> ``(left, top, right, bottom)`` ✓

    EVE 的右键菜单是**贴着光标**开的 ✓，而且会被屏幕边"夹住" ✓（实测两发）：

    * 刷怪窗（右键 x≈467 ✓）：菜单 x≈470~600 ✓ —— 左边 ≈ 光标 ✓
    * 跃迁窗（右键 x≈1660 ✓）：菜单 x≈1640~1920 ✓ —— **右边缘贴屏幕** ✓，
      左边缘 = ``1920 - 宽度`` ✓（不是从光标往右硬撑 ✗）

    纵向：菜单顶 ≈ 光标 y ✓，往下长 ✓（底下放不下才往上翻 ✓ 那属于少数情况 ✓，
    走 :func:`menu_read_region` 的 ``wide`` 兜底 ✓）。

    .. important::
       2026-10-21 00:5x 用户："**这个识别右键菜单还是太慢了**" ✓ ——
       实测：原来第一层读 760×390 ✓，里面大半是**背后的总览窗**（86 个文字块 ✗），
       一次 OCR **5.6~8.4 秒** ✗；而菜单本身只有 ~300×260（21 块 ✓，**1.8~2.1 秒** ✓）。
       也就是说：**贵在被背景行拖累** ✓，不是菜单难认 ✓。
    """
    right = min(w, x + width)
    left = max(0, right - width)
    top = max(0, y - 8)
    bottom = min(h, top + height)
    return left, top, right, bottom


def menu_sub_region(parent: tuple, w: int, h: int, *, wide: bool = False) -> tuple:
    """**子菜单**读哪一块 ✓ —— 它贴着「跃迁至」**那一块**开 ✓（2026-10-21 量了两次 ✓）

    ``parent`` = 父项那块的**画面坐标** ``(x1, y1, x2, y2)`` ✓

    实测：
      * 刷怪（父项块 504~594 ✓）：子菜单在**右**边 601~720 ✓（紧贴父项右边 ✓）
      * 跑路（父项块 1702~1780 ✓，菜单贴屏幕右边缘 ✓）：子菜单在**左**边 1560~1660 ✓
        （用户："因为贴近屏幕右边距离不够所以往左边显示" ✓）
    —— 所以：**哪边放得下就用哪边** ✓，只需要读那一条 260px 的窄带 ✓
    （比原来"两边一起读 1180px" ✗ 快一倍多 ✓）。
    """
    x1, y1, x2, _y2 = parent
    if wide:                                   # 兜底：两边都读 ✓（慢但一定包得住 ✓）
        return (max(0, x1 - 560), max(0, y1 - 80),
                min(w, x2 + 620), min(h, y1 + 400))
    if x2 + 260 <= w:                          # 右边放得下 -> 子菜单在右 ✓
        rx0, rx1 = max(0, x2 - 12), min(w, x2 + 260)
    else:                                      # 贴右边缘 -> 子菜单在左 ✓
        rx0, rx1 = max(0, x1 - 260), min(w, x1 + 12)
    return rx0, max(0, y1 - 40), rx1, min(h, y1 + 340)


def menu_read_region(x: int, y: int, w: int, h: int, *, sub: bool = False,
                     wide: bool = False) -> tuple:
    """菜单 OCR 该读哪一块 ✓（画面坐标 ✓）

    * **第一层**：只读**菜单面板那一块**（预测 + 40px 余量 ✓）—— 快 ✓
    * **子菜单**：贴在哪边取决于"哪边放得下" ✓（2026-10-21 实弹两次 ✓）：
      菜单在左（刷怪 x≈470 ✓）-> 子菜单在**右** ✓；
      菜单贴右边缘（跃迁 x≈1640 ✓）-> 子菜单在**左** ✓（用户："因为贴近屏幕右边
      距离不够所以往左边显示" ✓）。所以按预测的菜单边缘算，只读那一侧 ✓。
    * ``wide=True``：**兜底**用的大区域 ✓（预测失败时用 ✓ 慢但一定包得住 ✓）

    .. important::
       2026-10-20 的两次"猜错边"教训照旧 ✓：预测只是**省钱** ✓，
       读不到就会退到 ``wide`` ✓ —— 宁可慢一次，不能瞎 ✓。
    """
    if wide:                                   # 兜底：大区域，一定能包住 ✓
        if sub:
            rx0, rx1 = max(0, x - 560), min(w, x + 620)
        else:
            rx0, rx1 = max(0, x - 380), min(w, x + 380)
        if y > h - 260:
            ry0, ry1 = max(0, y - 390), min(h, y + 44)
        else:
            ry0, ry1 = max(0, y - 44), min(h, y + 390)
        return rx0, ry0, rx1, ry1

    left, top, right, bottom = menu_rect(x, y, w, h)
    if sub:
        if right + 240 <= w:                   # 右边放得下 -> 子菜单在右 ✓
            rx0, rx1 = max(0, right - 40), min(w, right + 240)
        else:                                  # 贴右边缘 -> 子菜单在左 ✓
            rx0, rx1 = max(0, left - 240), min(w, left + 40)
    else:
        rx0, rx1 = max(0, left - 40), min(w, right + 40)
    ry0, ry1 = max(0, top - 24), min(h, bottom + 24)
    return rx0, ry0, rx1, ry1


_WARP_ATTACHED_RE = re.compile(r"跃迁至\D{0,8}(\d[\d.,]*)\s*(au|km|k|m)", re.I)
"""「跃迁至」**紧贴着**的距离 ✓（隔着 8 个以内的非数字字符也算 ✓ 防 OCR 塞字 ✓）"""

_WARP_INNER_RE = re.compile(r"(\d[\d.,]*)\s*(au|km|k|m)\s*内", re.I)
"""子菜单里的 "50 km 内" ✓（不带「跃迁至」✓）"""


def warp_parent_hover_point(parent_rows: list, rx0: int, ry0: int):
    """在「跃迁至 ▶」**父项**的行里挑**悬停点** ✓ -> ``(xl, xr, ymid)`` 或 ``None`` ✓

    为什么不能拿整行中点 ✗
    ----------------------
    2026-10-20 实弹日志::

        单击目标那一行（选中 ✓）…
        右键 -> 找「跃迁至…」（默认距离 ✓）…
        直项里没有 —— **悬停**带 ▶ 的那一项，等子菜单 ✓
        ⚠️ 菜单里没有和「默认跃迁距离」一致的距离项 ✗

    现场截图（``menu_shot_20261020_214353_3.png``）证明：菜单开在**扫描器窗正上方** ✓，
    OCR 把背景扫描器行和菜单项**并成一行** ✗（那一行横跨 x 174~594 ✓）——
    整行中点 ≈ x 340 **在扫描器列表里** ✗ -> 悬停不到菜单 ✗ -> 子菜单永远不开 ✗。

    为什么还要**避开带数字的「跃迁至」** ✗
    --------------------------------------
    同一个菜单里还有一项 **「跃迁至 0 m 内」**（= 游戏当前默认距离 ✓，
    它和「跃迁至 ▶」上下只差 23px ✓，OCR 一样会被背景行污染 ✗）。
    悬停"直接项"只会高亮 ✓，**子菜单不开** ✗ —— 只有带 ▶ 的**那一块**才开 ✓。
    所以：先找**不含数字**的「跃迁至」块 ✓；一块都没有才退回带数字的 ✓。
    """
    if not parent_rows:
        return None

    def _clean(row) -> bool:
        return any("跃迁至" in t2 and not re.search(r"\d", t2) for _y, t2, _b in row)

    row = next((r for r in parent_rows if _clean(r)), parent_rows[0])
    hit = next(((t2, bx) for _y, t2, bx in row
                if "跃迁至" in t2 and not re.search(r"\d", t2)), None)
    if hit is None:
        hit = next(((t2, bx) for _y, t2, bx in row if "跃迁至" in t2), None)
    if hit is not None:
        bx = hit[1]
        return rx0 + bx[0], rx0 + bx[2], ry0 + (bx[1] + bx[3]) // 2
    return (min(rx0 + c[2][0] for c in row),
            max(rx0 + c[2][2] for c in row),
            ry0 + (min(c[2][1] for c in row) + max(c[2][3] for c in row)) // 2)


def warp_km_in_line(flat: str, *, allow_inner: bool = False):
    """这一行菜单文字里**「跃迁至」紧贴着**的距离（km ✓）；没有就 ``None`` ✓

    ``flat`` 是去掉空格的整行文字 ✓。

    .. important::
       **只认「跃迁至」后面那个数** ✓（2026-10-20 二次血案 ✗）：

       菜单开在扫描器窗上时，OCR 会把**背景扫描器那一行和菜单项并成一行** ✗::

           对势力盘踞的地52.73AUUQG-880废弃的古跃迁至0m内

       老代码取整行**第一个**"数+单位"= ``52.73AU`` ✗ ->
       单位是 au -> 整行被当成"子菜单父项"跳过 ✗ ->
       真菜单项「跃迁至 0 m 内」永远认不出来 ✗，
       而且这行还被记成父项 ✗ -> 悬停落在**直接项**上 ✗ -> 子菜单不开 ✗✗。

       改成锚定「跃迁至」后，同一行读出来是 ``0`` ✓。

    :param allow_inner: 子菜单（已经悬停过 ✓）里那些**不带「跃迁至」**的
        "50 km 内" 也认 ✓（``"50km内"`` ✓）
    :return: km ✓；``au``/``k`` 这种"系统距离"不算 ✗ -> ``None`` ✓
    """
    m = _WARP_ATTACHED_RE.search(flat)
    if m is None and allow_inner:
        m = _WARP_INNER_RE.search(flat)
    if m is None:
        return None
    unit = m.group(2).lower()
    if unit in ("au", "k"):
        return None       # 「对势力盘踞的地 52.73 AU」= 星系距离 ✗ 不是跃迁项 ✓
    try:
        val = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return val / 1000.0 if unit == "m" else val


def menu_target_km(pick: str, *, param: float | None, warp_default: float) -> float | None:
    """菜单里**要点的距离** ✓ —— 只有跃迁这一类才换算 ✓（别的原样返回 ✓）

    .. important::
       2026-10-22 实弹（02:01~02:06）血案：``click_menu_text`` 里原来**无条件**写

       .. code-block:: python

           want_km = 0.0 if pick == "warp_0m" else float(默认跃迁距离_km)

       -> 环绕（``pick="orbit"``）也被当成"要挑距离子菜单" ✗ ->
       只敢**悬停**「环绕（50km）」等子菜单 ✗（实弹：悬停两次什么都没弹 ✓）->
       **一次环绕都没点成** ✗（日志"残骸和怪都没点到" ✗、菜单 12 连败 8% ✗）。
       现在只有 ``warp_default`` / ``warp_0m`` 才算距离 ✓：
       环绕 / 朝向 / 锁定一律用调用方给的值（``None`` = 直接点那一项 ✓）。
    """
    if pick == "warp_0m":
        return 0.0
    if pick == "warp_default":
        return float(warp_default)
    return param


def warp_item_matches(flat: str, pick: str, want_km: float) -> bool:
    """这一行菜单文字是不是**要点的那个跃迁项** ✓（严格 ✓ 2026-10-20 血案后加 ✓）

    ``flat`` 是**去掉空格**的整行文字 ✓（调用方已经并好行 ✓）。

    为什么不能只看"距离换算相等" ✗
    ------------------------------
    实弹日志（2026-10-20 16:18）::

        跑路③ … 候选：V-1M
        菜单点中：'V-1M' ✓
        ⚠️ 点完了但没看到跃迁迹象 —— 当没跳成

    "V-1M" 是**背景窗口里的地名** ✓ 被 OCR 和菜单并进了同一行 ✗：

        · 行里有「跃迁至」（菜单那头的 ✓）-> 老代码认成"跃迁项" ✗
        · 行里有 "1M" -> 按"1 米"换算 = 0.001 km -> 正好落在 0 m 的容差里 ✗
        · 于是**点到了背景文字那张嘴**上 ✗ —— 菜单里那一下可能点到任何一项（危险 ✗✗）

    所以现在要求「跃迁至」/「内」和距离**挨在一起** ✓（中间最多几个非数字字符 ✓）：
    不挨着 = 不是这一项 = 不认 ✗（宁可不点、报警手动跳 ✓ 也绝不乱点 ✗）。
    """
    if pick == "warp_0m":
        return bool(re.search(r"跃迁至\D{0,8}0m", flat)
                    or re.search(r"0m内", flat))
    num = f"{want_km:g}"
    return bool(re.search(rf"跃迁至\D{{0,8}}{re.escape(num)}km", flat)
                or re.search(rf"{re.escape(num)}km内", flat))


def _longest_run(bools, *, min_len: int = 60, max_len: int = 760):
    """一维布尔数组里**最长的一段连续 True** ✓ -> ``(长度, 起点, 终点)`` / ``None``

    （菜单边框是 1px 的**长直线** ✓，中间会被字/图标打断一点 ✓ 所以看"最长连续段" ✓）
    """
    best = None
    start = None
    for i, v in enumerate(bools):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if best is None or i - start > best[0]:
                best = (i - start, start, i - 1)
            start = None
    if start is not None:
        n = len(bools) - start
        if best is None or n > best[0]:
            best = (n, start, len(bools) - 1)
    if best is None or not (min_len <= best[0] <= max_len):
        return None
    return best


def menu_rect_by_black_box(img, x: int, y: int, *, pad: int = 10):
    """按「**连续黑底 + 一圈亮线**」框菜单 ✓ -> ``(x1, y1, x2, y2)`` / ``None``

    用户（2026-10-21）："不同总览菜单右键**长度和宽度可能不同** ✓，
    窗口是**连续黑色**且边框是**一条白线**" ✓ —— 现场量了一遍，两条都对得上：

    * 菜单内部：**中位亮度 11** ✓、暗像素(<30) 占 **77%** ✓（其余是白字 ✓）= 连续黑底 ✓
    * 那一圈边框：中位 **37**（= ``(36,35,34)`` ✓），但**夹着亮到 194~200 的白段** ✓
      （>130 占比 16~21% ✓）—— 肉眼看就是"一条白线" ✓

    **不要认颜色** ✗（不同 UI 主题/缩放下白段多少会变 ✓），认**相对亮度** ✓：
    内部很暗 ✓ + 外圈明显更亮 ✓ + 尺寸/位置合理 ✓。

    尺寸**不做死** ✗：用户说了不同菜单长宽不同 ✓ —— 只要求
    ``60~900 × 40~900`` ✓，并且**矩形贴着右键点** ✓（EVE 把菜单开在光标旁 ✓）。

    :param img: **菜单已经打开**的那一帧 ✓（不需要"右键前那一帧" ✓）
    """
    try:
        h, w = img.shape[:2]
        x0, y0 = max(0, x - 440), max(0, y - 60)
        x1, y1 = min(w, x + 440), min(h, y + 460)
        roi = img[y0:y1, x0:x1]
        if roi.size == 0:
            return None
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        dark = (gray < 30).astype(np.uint8)
        n, _labels, stats, _c = cv2.connectedComponentsWithStats(dark, 8)
        best = None
        for i in range(1, n):
            bx, by, bw, bh, area = (int(v) for v in stats[i])
            if not (60 <= bw <= 900 and 40 <= bh <= 900):
                continue
            fill = area / float(bw * bh)
            if fill < 0.5:                      # 菜单内部是**实心黑** ✓（洞太少别认 ✗）
                continue
            ax0, ay0 = x0 + bx, y0 + by
            ax1, ay1 = ax0 + bw, ay0 + bh
            # 菜单贴着右键点 ✓（光标在菜单里或紧贴边缘 ✓）
            if not (ax0 - 60 <= x <= ax1 + 60 and ay0 - 60 <= y <= ay1 + 60):
                continue
            if not (6 <= (ax1 - ax0) and 6 <= (ay1 - ay0)):
                continue
            # **外圈是不是比内部亮** ✓（不认具体颜色 ✗）
            gy0, gy1 = max(0, ay0 - y0 - 1), min(roi.shape[0], ay0 - y0 + 2)
            gx0, gx1 = max(0, ax0 - x0 - 1), min(roi.shape[1], ax0 - x0 + 2)
            try:
                ring = np.concatenate([
                    gray[gy0:gy1, max(0, ax0 - x0 - 1):min(roi.shape[1], ax1 - x0 + 1)].ravel(),
                    gray[max(0, ay1 - y0 - 1):min(roi.shape[0], ay1 - y0 + 2),
                         max(0, ax0 - x0 - 1):min(roi.shape[1], ax1 - x0 + 1)].ravel(),
                    gray[max(0, ay0 - y0):min(roi.shape[0], ay1 - y0), gx0:gx1].ravel(),
                    gray[max(0, ay0 - y0):min(roi.shape[0], ay1 - y0),
                         max(0, ax1 - x0 - 1):min(roi.shape[1], ax1 - x0 + 2)].ravel(),
                ])
            except ValueError:
                continue
            if ring.size == 0:
                continue
            inner_med = float(np.median(gray[by:by + bh, bx:bx + bw]))
            ring_p90 = float(np.percentile(ring, 90))
            if ring_p90 <= inner_med + 15:      # 边框不明显 -> 不是菜单 ✗
                continue
            score = fill * 1000 - (bw * bh) / 1000.0   # 实心优先 ✓ 小的优先 ✓
            if best is None or score > best[0]:
                best = (score, ax0, ay0, ax1, ay1)
        if best is None:
            return None
        _s, ax0, ay0, ax1, ay1 = best
        return (max(0, ax0 - pad), max(0, ay0 - pad),
                min(w, ax1 + pad), min(h, ay1 + pad))
    except Exception:
        return None


def menu_rect_by_border(img, x: int, y: int, *, pad: int = 2):
    """**按边框色**框出菜单面板 ✓ -> ``(x1, y1, x2, y2)`` / ``None``

    用户（2026-10-21）："右键打开窗口边缘有**一层白框**" ✓ —— 量了一下：
    那圈边框是 **``(36,35,34)``** ✓，**和 EVE 窗口边框同一个色** ✓
    （实测左边缘 x=474、右边缘 x=605 都是它 ✓；框外紧挨着的是 ``(0,127,0)``
    的**选中行高亮** ✓）。

    为什么不用 :func:`autobot.winfind.find_boxes` 直接找它：
    那边要求边框构成**闭合的洞**（``RETR_CCOMP`` 的 hole ✓）而且
    ``MIN_W/MIN_H = 150/140`` ✓ —— 菜单只有 1px 边框、偶尔有一条边断开 ✗，
    实测 7 个窗全认出来了、**菜单漏掉了** ✗。

    这里改成**局部扫描**（比闭合轮廓稳 ✓）：
    只在右键点附近 ±380×±420 里找该颜色的**长横线 / 长竖线** ✓，
    取"能围成一块 80~700 × 40~700 的矩形"的最外圈 ✓。全流程 3~8 ms ✓。

    :param img: **菜单已经打开**的那一帧 ✓
    :param x, y: 右键点（画面坐标 ✓）
    """
    try:
        h, w = img.shape[:2]
        x0, y0 = max(0, x - 380), max(0, y - 40)
        x1, y1 = min(w, x + 380), min(h, y + 420)
        roi = img[y0:y1, x0:x1]
        if roi.size == 0:
            return None
        lo = np.array((36, 35, 34), dtype=np.uint8) - 3
        hi = np.array((36, 35, 34), dtype=np.uint8) + 3
        m = cv2.inRange(roi, lo, hi) > 0
        rh, cw = roi.shape[:2]
        # **看每行/每列的"最长连续段"** ✓ —— 菜单边框就是一条 ~150px 的长直线 ✓
        # （不能按"整行有多少个这色像素"算 ✗ 菜单只占 ROI 的一小段 ✓ 会被阈值淹掉 ✗）
        h_edges = []          # (y, x_start, x_end) ✓ 横向边
        for yy in range(rh):
            run = _longest_run(m[yy], min_len=70, max_len=720)
            if run is not None:
                h_edges.append((yy, run[1], run[2]))
        v_edges = []          # (x, y_start, y_end) ✓ 纵向边
        for xx in range(cw):
            run = _longest_run(m[:, xx], min_len=40, max_len=720)
            if run is not None:
                v_edges.append((xx, run[1], run[2]))
        if len(h_edges) < 2 or len(v_edges) < 2:
            return None
        # 取"贴着右键点、围出合理大小"的那一组合 ✓
        best = None
        for ty, tx0, tx1 in h_edges:
            for by, bx0, bx1 in h_edges:
                if not (40 <= by - ty <= 700):
                    continue
                for lx, ly0, ly1 in v_edges:
                    for rx, ry0, ry1 in v_edges:
                        if not (80 <= rx - lx <= 700):
                            continue
                        if not (lx - 6 <= tx0 and tx1 <= rx + 6):
                            continue              # 上下边要和左右边对得上 ✓
                        if not (ly0 <= ty + 6 and ly1 >= by - 6):
                            continue
                        ax0, ay0 = x0 + lx, y0 + ty
                        ax1, ay1 = x0 + rx, y0 + by
                        if not (ax0 - 40 <= x <= ax1 + 40
                                and ay0 - 40 <= y <= ay1 + 40):
                            continue
                        area = (ax1 - ax0) * (ay1 - ay0)
                        if best is None or area < best[0]:
                            best = (area, ax0, ay0, ax1, ay1)
        if best is None:
            return None
        _area, ax0, ay0, ax1, ay1 = best
        return (max(0, ax0 - pad), max(0, ay0 - pad),
                min(w, ax1 + pad), min(h, ay1 + pad))
    except Exception:
        return None


def menu_rect_by_diff(before, after, x: int, y: int, *, pad: int = 8):
    """**右键前后两张图一比，菜单面板的矩形就在那儿** ✓ -> ``(x1, y1, x2, y2)`` / ``None``

    用户（2026-10-21）："不能在压缩**第一次** OCR 时间嘛" ✓ ——
    第一次认菜单慢在两条：① 区域里混着**背后的总览行**（67 块 ✗）；
    ② rec 逐块认字（2.9 秒 ✗）。区域一收紧，块数直接从 67 掉到 10 上下 ✓。

    菜单是**新画上去的** ✓，所以「右键前」抓一张、「菜单开后」抓一张，
    一减就知道它盖在哪 ✓（``absdiff`` + 阈值 + 膨胀把字缝起来 + 找连通块 ✓，
    整个流程 2~5 ms ✓）。取**包含右键点、面积最大**的那块 ✓。

    :param before, after: 同尺寸的 BGR 图 ✓
    :param x, y: 右键点（画面坐标 ✓）—— 菜单一定压在它旁边 ✓
    :param pad: 四边各留多少余量 ✓（菜单边框/阴影 ✓）
    """
    try:
        if before is None or after is None:
            return None
        if before.shape != after.shape:
            return None
        diff = cv2.absdiff(after, before)
        gray = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)
        _thr, mask = cv2.threshold(gray, 24, 255, cv2.THRESH_BINARY)
        mask = cv2.dilate(mask, np.ones((5, 5), np.uint8), iterations=1)
        n, _labels, stats, _cents = cv2.connectedComponentsWithStats(mask, 8)
        best = None
        for i in range(1, n):
            bx, by, bw, bh, area = (int(v) for v in stats[i])
            if area < 1500 or bw < 60 or bh < 30:
                continue
            # 菜单一定贴着右键点 ✓（允许 +/- 60 px 的误差 ✓）
            if not (bx - 60 <= x <= bx + bw + 60 and by - 60 <= y <= by + bh + 60):
                continue
            if best is None or area > best[4]:
                best = (bx, by, bw, bh, area)
        if best is None:
            return None
        bx, by, bw, bh, _area = best
        h, w = after.shape[:2]
        return (max(0, bx - pad), max(0, by - pad),
                min(w, bx + bw + pad), min(h, by + bh + pad))
    except Exception:
        return None


def pick_orbit_distance(options, target: float):
    """从菜单里读到的**环绕距离项**里挑最接近目标的一个 ✓ -> ``(km, 差)`` / ``None``

    用户（2026-10-21 23:5x）："距离就是船与残骸的距离，最少 10KM，
    15km 就是菜单中的可选择项" ✓
    又（22 日 00:4x）："**10 15 20 25 30 这几个**" ✓ —— 菜单里就这几档 ✓。

    所以：目标 48km 但菜单最高 30km -> 点 **30km** ✓（差 18km ✓ 也认 ✓）；
    目标 12km -> 点 **15km** ✓（不是 10 ✓ 更接近 ✓）；一样近取小的 ✓（别冲太近 ✗）。
    """
    best = None
    for km in options or ():
        try:
            k = float(km)
        except (TypeError, ValueError):
            continue
        if k != k or k == float("inf"):
            continue
        d = abs(k - float(target))
        if best is None or d < best[1] or (d == best[1] and k < best[0]):
            best = (k, d)
    return best


def orbit_distance_km(wreck_km, *, floor: float = 10.0) -> float:
    """绕残骸的**距离** ✓ = 船与残骸的距离 ✓，最少 ``floor`` ✓

    用户（2026-10-21 23:5x）："有残骸环绕最近的，**距离就是船与残骸的距离**，
    **最少 10KM**，15km 就是菜单中的可选择项" ✓
    """
    try:
        km = float(wreck_km)
    except (TypeError, ValueError):
        return float(floor)
    if km != km or km == float("inf"):        # nan / inf ✓
        return float(floor)
    return max(km, float(floor))


def rows_in_lock_range(rows, limit_km: float) -> list:
    """总览行里**锁得到**的那些 ✓（按距离从近到远 ✓；读不出距离的**不算** ✗）

    用户 2026-10-21："怪在锁定范围之外需要去主动环绕怪" ✓ ——
    它同时是"能不能锁"的闸 ✓ 和逼近循环的收工条件 ✓（一处实现两处用 ✓，
    免得流程里一套、逼近里一套，迟早两边不一致 ✗）。
    """
    out: list = []
    for r in rows or ():
        km = anomalies.distance_km(str(r.get("距离", "")))
        if km is None or km == float("inf"):
            continue
        if km <= float(limit_km):
            out.append((km, r))
    out.sort(key=lambda kr: kr[0])
    return [r for _km, r in out]


def migrate_glyph_bank(root, name: str) -> bool:
    """把老的 ``default/`` 模板库**拷成** ``<name>/`` ✓ -> 拷没拷（``bool``）

    为什么会有这个 ✓：2026-10-22 之前 `_glyph_profile()` 一直返回 ``"default"`` ✗
    （它调用了不存在的方法 ✓ 见那里 ✓），学过的词全堆在 ``default/`` 里 ✓。
    现在档案名按分辨率（``1920x1032`` ✓）—— 不迁移的话等于**从头再学一遍** ✗
    （用户的机器上那是一大堆真机样本 ✓ 丢了可惜 ✓）。

    只在**目标不存在**时拷 ✓（已有新档案就不动它 ✗）。
    """
    import shutil
    from pathlib import Path

    root = Path(root)
    src = root / "default"
    dst = root / str(name)
    if not str(name or "").strip() or name == "default":
        return False
    if not src.is_dir() or dst.exists():
        return False
    try:
        shutil.copytree(src, dst)
        return True
    except Exception:
        return False


_FRIENDLY_JUNK = ("距离", "名字", "类型", "没有发现", "发现任何",
                  "友军", "刷怪", "生产", "本地", "跃迁", "无人机", "安全点")
"""「友军」窗里那些**不是人**的字 ✓ —— 表头 / 空窗提示 / **窗标题** ✓

2026-10-22 15:1x 实弹踩过 ✗：为了让"距离读不出来也算有人" ✓
把没有距离的行留下来 ✓，结果**窗口标题「友军」**也被当成一行 ✗ ->
`（「友军」距离没读出来 —— 按有人算）` ✗ -> 连判 3 个站"有人" ✓（用户："还是误检" ✓）。
所以：没距离的行要**再筛一道** ✓ —— 短词/表头词一律不算 ✓。
"""


def table_rows_from_items(items, *, keep_nodist: bool = False) -> list:
    """OCR 块 -> 行 ✓（``_table_rows`` 和「敌对」窗共用 ✓）

    :param keep_nodist: 没读出距离的行也留着 ✓（安全窗 ✓ 见 :func:`friendly_row_ok` ✓）
    """
    out = []
    for row in anomalies.group_rows(items):
        dist = ""
        rest: list = []
        boxes: list = []
        for text, _s, b in row:
            t = text.strip()
            if not dist:
                got = anomalies.split_distance(t)
                if got is not None:
                    dist, tail = got
                    if tail:
                        rest.append(tail)
                    boxes.append(b)
                    continue
            rest.append(t)
            boxes.append(b)
        if not dist:
            if not keep_nodist or not boxes:
                continue
            txt = " ".join(rest).strip()
            if not friendly_row_ok("", txt):
                continue
            bb = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                  max(b[2] for b in boxes), max(b[3] for b in boxes))
            out.append({"距离": "", "文本": txt, "y": bb[1], "框": bb})
            continue
        bb = (min(b[0] for b in boxes), min(b[1] for b in boxes),
              max(b[2] for b in boxes), max(b[3] for b in boxes))
        out.append({"距离": dist, "文本": " ".join(rest), "y": bb[1], "框": bb})
    return out


def looks_like_overview(raw: str, title: str = "") -> bool:
    """这块区域**真的是那扇总览窗**吗 ✓（标题 / 表头在不在 ✓）

    2026-10-22 16:4x 用户："**没有敌对但是识别到了敌对**" ✗ ——
    `hostiles_on_grid` 用的是**固定区域** ✓（敌对视窗区域 ✓），
    窗被挪走/关掉/换成别的窗时 ✗ 那块区域照样能读到一堆字 ✓ ->
    "9 行" ✗ -> 白跑一次（跑路 65 秒 ✓）。所以先验一下表头 ✓。
    """
    t = str(raw or "")
    if title and title in t:
        return True
    return "距离" in t and ("名字" in t or "类型" in t)


_NPC_WORDS = ("皮特", "皮塔提斯", "灾难", "金星", "加达里", "古斯塔斯",
              "避难所", "圣坛", "老巢", "残骸", "艾克诺", "双多特")
"""**NPC / 残骸**的名字特征 ✓ —— 敌对窗里出现这些**不是玩家** ✗

2026-10-22 17:2x 用户："**我怀疑怪的红色影响到了敌对框**" ✓ ——
对 ✓：EVE 的「敌对」总览如果过滤器放宽了 ✓ 海盗（NPC）也会列进去 ✓，
而且它们本来就是**红色** ✓ —— 于是"9 行"被当成"有人" ✗（16:40 白跑 65 秒 ✓）。
这些词来自刷怪窗里的怪名 / 异常点名字 ✓（2026-10-22 现场 ✓）。
"""


def npc_like(text: str) -> bool:
    """这一行像**NPC / 残骸**吗 ✓（像 -> 不算"有人" ✗）"""
    t = str(text or "")
    return any(w in t for w in _NPC_WORDS)


def friendly_row_ok(dist: str, text: str) -> bool:
    """这一行算不算**真的有人** ✓（给 :meth:`BotClient.friendly_rows` 用 ✓）

    * 有距离 -> 算 ✓（正常行 ✓）
    * 没距离 -> 只有在**像名字**时才勉强算 ✓（长度 ≥ 3 ✓ 且不是表头/标题词 ✗）
      —— 宁可漏掉一个 2 字名字 ✗，也不能把窗标题当成"有人" ✗（误检的代价是白扔一个点 ✓）
    """
    if str(dist or "").strip():
        return True
    t = str(text or "").strip()
    if len(t) < 3:
        return False
    return not any(k in t for k in _FRIENDLY_JUNK)


def menu_state_path(profile_dir) -> Path:
    """菜单动作记忆存哪 ✓ —— ``ui_profiles/yolo/menu_plan.json`` ✓

    （模块函数而不是方法 ✓：替身/测试只要给个 ``profile_dir`` 就能用 ✓）
    """
    return Path(profile_dir) / "yolo" / "menu_plan.json"


def format_escape_timing(marks, total: float) -> str:
    """把跑路各阶段耗时拼成一行 ✓（用户 2026-10-22 10:1x："**看一下来敌对时的跃迁速度**" ✓）

    :param marks: ``[(阶段名, 距开始多少秒), …]`` ✓（按发生顺序 ✓）
    :param total: 从"发现敌对"到"确认起跳"一共多少秒 ✓

    例::

        ⏱ 跑路总耗时 **7.8 秒**（找目标 2.4s / 朝向 2.6s / 收机 0.3s / 跃迁 2.5s）
    """
    parts = [f"{name} {sec:.1f}s" for name, sec in (marks or ())]
    head = f"⏱ 跑路总耗时 **{float(total):.1f} 秒**"
    return head + ("（" + " / ".join(parts) + "）" if parts else "")


def info_close_point(box) -> tuple[int, int]:
    """「信息」窗**底部蓝色「关闭」按钮**该点哪 ✓ -> ``(x, y)``（画面坐标 ✓）

    用户 2026-10-22 02:4x："**信息框可以点关闭按钮，下面那个蓝色的**" ✓ ——
    比标题栏那个小 × 好点多了 ✓（按钮 ~270x35 ✓，× 只有十几像素 ✗）。

    按**窗口比例**算 ✓，不写死像素（窗口会随分辨率/UI 缩放变 ✓）：

    * 实测那扇窗：``(750, 285)`` ~ ``(1130, 675)`` = **380x390** ✓
    * 蓝色「关闭」按钮 ≈ ``(778, 620)`` ~ ``(1048, 655)`` ✓ 中心 ≈ ``(913, 638)`` ✓
    * 比例：``x = x1 + 0.5w`` ✓（940 落在按钮里 ✓ 偏右 27px 也无所谓 ✓）
      / ``y = y1 + 0.905h`` ✓（= 638 ✓ 正好在按钮中线 ✓）
    """
    x1, y1, x2, y2 = box
    return int(x1 + (x2 - x1) * 0.5), int(y1 + (y2 - y1) * 0.905)


def info_x_point(box) -> tuple[int, int]:
    """「信息」窗**标题栏右上角 ×** 该点哪 ✓（「关闭」没点中时的兜底 ✓）"""
    x1, y1, x2, _y2 = box
    return int(x2 - 16), int(y1 + 12)


def stray_window_boxes(boxes, known, *, min_w: int = 150, min_h: int = 100) -> list:
    """EVE 窗框里**不属于已知那几扇**的 ✓（多出来的 = 「信息」/人物/… ✓）

    用户（2026-10-21 23:0x 截图）：双击总览条目会弹出 EVE 的「信息」窗 ✗ ——
    它挡视线、挡点击 ✓，得能认出来 ✓。

    "属于已知窗"的判据用**中心点落在已知框内** ✓（同一扇窗两次测出来的框会差几像素 ✗，
    但中心不会跑 ✓）；太小的一律不当窗 ✓（按钮/角标 ✓）。
    """
    out = []
    for b in boxes or ():
        x1, y1, x2, y2 = b
        if (x2 - x1) < min_w or (y2 - y1) < min_h:
            continue
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        if any(k and k[0] <= cx <= k[2] and k[1] <= cy <= k[3] for k in known or ()):
            continue
        out.append(b)
    return out


def _nearest_km(rows) -> float | None:
    """总览那几行里**最近**的一个有多远（km ✓）；读不出距离就 ``None`` ✓

    ``rows`` 是 :meth:`BotClient._table_rows` 的输出 ✓（``[{距离, 文本, ...}]`` ✓），
    总览按距离升序 ✓，但还是老老实实扫一遍 ✓（别信排序 ✗）。
    """
    best = None
    for r in rows or ():
        km = anomalies.distance_km(str(r.get("距离", "")))
        if km is None or km == float("inf"):
            continue
        if best is None or km < best:
            best = km
    return best


def make_ocr_client(profile_dir=None) -> ocr_mod.OcrClient:
    """按标准路径建一个 OCR 客户端 ✓（:class:`BotClient` 和面板预热共用 ✓）

    stderr 落到 ``ui_profiles/yolo/ocr_worker_stderr.log`` ✓（排障用 ✓）。
    """
    d = Path(profile_dir) if profile_dir else _default_profile_dir()
    return ocr_mod.OcrClient(stderr_log=d / "yolo" / "ocr_worker_stderr.log")


def _default_profile_dir() -> Path:
    """``ui_profiles/``（仓库根下 ✓）"""
    return REPO_DIR / "ui_profiles"
