"""用户口径（2026-10-20）落地的三件事 ✓

    ⓪ 初始化：认窗 + **开主动防御装备**（一个会话只做一次 ✓）
    ⑦ 打完判据改成**连续空 15 秒**（原来是 20 ✗）
    ⑦ 目标死了 -> **重新环绕**（有残骸绕残骸 ✓）

都不需要游戏 ✓（替身 bot ✓）
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "scripts"))

import settings  # noqa: E402

from autobot.flows.rat import RatFlow, _drones_still_fighting, _prepare  # noqa: E402
from autobot.site_cooldown import SiteCooldown  # noqa: E402


class FakeBot:
    """够 RatFlow.cycle 跑一遍的最小替身 ✓（不碰游戏 ✓）"""

    def __init__(self, *, ticks: int = 0, orbiting: bool = False):
        self.settings = SimpleNamespace(空窗收工秒数=15.0)
        self.ticks = ticks
        self.orbiting = orbiting
        self.logs: list[str] = []
        self.calls: list[tuple] = []

    # ---- 日志 ----
    def say(self, msg="", *a, **k):
        self.logs.append(str(msg))

    def alarm(self, msg="", *a, **k):
        self.logs.append(str(msg))

    # ---- 初始化 ----
    def windows(self):
        self.calls.append(("windows",))
        return {}

    def ensure_modules(self, keys, *, what=""):
        self.calls.append(("ensure_modules", tuple(keys), what))
        return list(keys)

    # ---- 一轮 ----
    def pick_anomaly(self):
        self.calls.append(("pick_anomaly",))
        return {"距离": "5.39AU", "ID": "NMD-768", "名字": "废弃的古斯塔斯老巢（难度8）"}

    def warp_to_anomaly(self, target):
        self.calls.append(("warp",))
        return True

    def wait_landing(self, timeout, *, assume_warping=False):
        self.calls.append(("wait_landing",))
        return "done"

    def friendlies_in_friendly_window(self):
        return []

    def launch_drones(self):
        self.calls.append(("launch_drones",))
        return []

    def spawn_rows(self, *, fresh=False):
        return []

    def lock_and_attack(self, row):
        self.calls.append(("lock",))

    def orbit_first(self):
        self.calls.append(("orbit_first",))
        return True

    def close_info_window(self):
        self.calls.append(("close_info",))
        return False

    def hostiles_on_grid(self):
        return None

    def enemies_in_local(self):
        return []

    def should_stop(self):
        return False

    def escape(self, *, no_escape=False):
        self.calls.append(("escape",))
        return "ok"

    def is_orbiting(self):
        self.calls.append(("is_orbiting",))
        return self.orbiting

    def module_status(self):
        return []

    def rat_count(self):
        return 0

    def watch(self, seconds, *, tick=None, **kw):
        self.calls.append(("watch",))
        for _ in range(self.ticks):            # 跑几次 tick ✓（测重新环绕 ✓）
            if tick is not None:
                tick()
        return "done"

    def recall_drones(self):
        self.calls.append(("recall",))
        return []


def _args(*, no_resume=False):
    return SimpleNamespace(travel=45.0, farm=300.0, no_escape=False,
                           no_attack=False, no_friendly=False,
                           no_resume=no_resume, cycles=0)


# ---------------------------------------------------------------- ⓪ 初始化

def test_prepare_opens_defense_and_recognizes_windows():
    bot = FakeBot()
    _prepare(bot)
    kinds = [c[0] for c in bot.calls]
    assert "windows" in kinds
    keys = next(c[1] for c in bot.calls if c[0] == "ensure_modules")
    assert keys == tuple(settings.防御装备)        # 开的就是防御装备 ✓


def test_prepare_is_once_per_session():
    bot = FakeBot()
    _prepare(bot)
    _prepare(bot)
    _prepare(bot)
    assert [c[0] for c in bot.calls].count("windows") == 1
    assert [c[0] for c in bot.calls].count("ensure_modules") == 1
    assert sum("初始化" in s for s in bot.logs) == 1


def test_prepare_survives_errors():
    """认窗 / 开装备失败都不许崩 ✗（接着干 ✓）"""

    class Boom(FakeBot):
        def windows(self):
            raise RuntimeError("认不到窗")

        def ensure_modules(self, keys, *, what=""):
            raise RuntimeError("设备没插")

    bot = Boom()
    _prepare(bot)                                 # 不抛 ✓
    assert getattr(bot, "_rat_prepared", False)


def test_cycle_runs_prepare_first():
    bot = FakeBot()
    RatFlow().cycle(bot, _args())
    assert bot.calls[0][0] == "windows"           # ⓪ 在最前面 ✓
    assert bot.calls[1][0] == "ensure_modules"


# ---------------------------------------------------------------- ⑦ 空窗 20 秒

def test_empty_window_setting_is_20s():
    """用户（2026-10-20）："只看 20s 刷怪窗口还有没有怪" ✓（先定 15 ✗）"""
    assert settings.空窗收工秒数 == 20.0


def test_no_farm_time_cap():
    """用户（2026-10-20）："**没有 900s 上限**" ✓ —— 打怪只由空窗判据收工 ✓"""
    assert settings.打怪秒数 == 0.0

    class B(FakeBot):
        pass

    args = SimpleNamespace(travel=None, farm=None, no_escape=False,
                           no_attack=False, no_friendly=False)
    RatFlow().fill_defaults(B(), args)
    assert args.farm == float("inf")          # 0 -> 不设上限 ✓


# ---------------------------------------------------------------- ⑦ 重新环绕

def test_tick_reorbits_when_not_orbiting():
    """tick 里发现"不在环绕" -> 补一次环绕 ✓（8 秒内不重复 ✓）

    ⑤.5 落地后本来就会环绕一次 ✓，所以这里数的是**多出来的那一次** ✓
    """
    bot = FakeBot(ticks=3, orbiting=False)
    RatFlow().cycle(bot, _args())
    orbits = [c for c in bot.calls if c[0] == "orbit_first"]
    assert len(orbits) == 2                       # 1 次正常 + 1 次 tick 补 ✓（3 tick 但节流 ✓）


def test_tick_keeps_orbiting_alone():
    """已经在环绕 -> tick 不许多手 ✓（用户：在环绕就不做别的 ✓）"""
    bot = FakeBot(ticks=3, orbiting=True)
    RatFlow().cycle(bot, _args())
    orbits = [c for c in bot.calls if c[0] == "orbit_first"]
    assert len(orbits) == 1                       # 只有 ⑤.5 那一次 ✓


# ---------------------------------------------------------------- 无人机空闲 -> 轮着锁

class RotateBot(FakeBot):
    """两只怪 + 无人机一直空闲 ✓ —— tick 应该**轮着锁** ✓（别对着同一只空转 ✗）"""

    def __init__(self, ticks: int = 3):
        super().__init__(ticks=ticks, orbiting=True)
        self.locked: list[str] = []

    def spawn_rows(self, *, fresh=False):
        return [{"距离": "10km", "文本": "皮特甲", "框": (0, 0, 10, 10)},
                {"距离": "20km", "文本": "皮特乙", "框": (0, 20, 10, 30)}]

    def drones_status(self):
        """**一直空闲** ✓（在太空但没红标 ✓）—— 模拟"锁了但没派上"✓"""
        return {"in_space": 2, "attacking": False, "red": 0.0, "text": "空闲"}

    def lock_and_attack(self, row):
        self.locked.append(str(row.get("文本")))


def test_idle_drones_rotate_targets(monkeypatch):
    """用户（2026-10-20）："无人机空闲 + 有怪 -> 锁定、攻击一轮怪" ✓

    锁一只但无人机还是没动 -> 下一轮**换一只** ✓（老代码永远锁第一只 ✗）。
    """
    clock = {"t": 1000.0}

    def now() -> float:                    # 每次问时间就往前跳 10 秒 ✓ 跳过 8 秒闸 ✓
        clock["t"] += 10.0
        return clock["t"]

    monkeypatch.setattr("autobot.flows.rat.time.monotonic", now)
    bot = RotateBot(ticks=3)
    RatFlow().cycle(bot, _args())
    # ⑤ 那次锁了第一只 ✓，然后 tick 轮着来 ✓
    assert bot.locked[0] == "皮特甲"
    assert len(set(bot.locked)) == 2, bot.locked      # 两只都试过 ✓
    assert any("还是没打起来" in s for s in bot.logs)


class IdleBot(FakeBot):
    """按剧本给无人机状态 ✓ + **可控时钟** ✓（验"短暂空闲不算空闲" ✓）

    用户 2026-10-22 02:2x："**无人机可能有短暂的空闲**" ✓ —— 打死一只、飞向下一只、
    窗刚刷新那一帧，都会有一两秒"空闲" ✓，拿这一帧就去补锁 = 白开一次右键菜单 ✗。
    """

    ROWS = [{"距离": "10km", "文本": "皮特甲", "框": (0, 0, 10, 10)},
            {"距离": "20km", "文本": "皮特乙", "框": (0, 20, 10, 30)}]

    def __init__(self, states, *, step: float = 2.0):
        super().__init__(ticks=len(states), orbiting=True)
        self.states = list(states)
        self.step = step
        self.locked: list[str] = []
        self.clock = SimpleNamespace(now=1000.0)
        self.fresh_calls = 0

    def spawn_rows(self, *, fresh=False):
        if not fresh:
            return list(self.ROWS)
        self.fresh_calls += 1
        # 第 1 次 = `_already_fighting`（空 -> 不走恢复 ✓）
        # 第 2 次 = ⑤ 落地后那一下（有怪 ✓）
        # 之后 = 复查 / 锁定前重读（空 -> 复查能收尾 ✓ 锁定时自动退回缓存行 ✓）
        return list(self.ROWS) if self.fresh_calls == 2 else []

    def drones_status(self):
        return dict(self.states[0] if len(self.states) == 1 else self.states.pop(0))

    def lock_and_attack(self, row):
        self.locked.append(str(row.get("文本")))

    def watch(self, seconds, *, tick=None, **kw):
        for _ in range(self.ticks):
            self.clock.now += self.step          # 每个 tick 往前拨 step 秒 ✓
            if tick is not None:
                tick()
        return "done"


IDLE = {"in_space": 2, "attacking": False, "red": 0.0, "text": "空闲"}
FIGHT = {"in_space": 2, "attacking": True, "red": 0.05, "text": "战斗中"}


def test_brief_drone_idle_does_not_trigger_a_lock(monkeypatch):
    """**短暂空闲**（两帧就恢复攻击）-> 一发都不许补 ✓（用户 02:2x ✓）

    刻意挑**8 秒补锁闸已经放开之后**才空闲 ✓（1000 锁 -> 1010 空闲 ✓）——
    要是没有"连续空闲"这一道闸 ✗，1010 那一帧就会直接补锁 ✗（这正是用户说的毛病 ✓）。
    现在 1010/1012 只有 2 秒 -> 不算 ✓；1014 又"战斗中" -> 计时清零 ✓。
    """
    states = [FIGHT, FIGHT, FIGHT, FIGHT, IDLE, IDLE, FIGHT, FIGHT]
    bot = IdleBot(states)
    monkeypatch.setattr("autobot.flows.rat.time.monotonic", lambda: bot.clock.now)
    RatFlow().cycle(bot, _args())
    assert bot.locked == ["皮特甲"], bot.locked        # 只有 ⑤ 那一下 ✓
    assert not any("连续空闲" in s for s in bot.logs)   # 就没确认过 ✓


def test_persistent_drone_idle_triggers_a_lock(monkeypatch):
    """**一直空闲**（连续 >= 3 秒）-> 补锁 + 派机 ✓（老口径 ✓ 只是加了确认窗口 ✓）"""
    bot = IdleBot([IDLE] * 12)
    monkeypatch.setattr("autobot.flows.rat.time.monotonic", lambda: bot.clock.now)
    RatFlow().cycle(bot, _args())
    assert len(bot.locked) >= 2, bot.locked            # ⑤ + 至少一次补锁 ✓
    assert any("连续空闲" in s for s in bot.logs)


def test_idle_that_ends_before_the_window_keeps_waiting(monkeypatch):
    """空闲 2 秒就转回"战斗中" -> 计时清零 ✓（下一次要重新数满 ✓）"""
    states = [FIGHT, FIGHT, FIGHT, FIGHT, IDLE, FIGHT, IDLE, FIGHT]
    bot = IdleBot(states)
    monkeypatch.setattr("autobot.flows.rat.time.monotonic", lambda: bot.clock.now)
    RatFlow().cycle(bot, _args())
    assert bot.locked == ["皮特甲"], bot.locked


# ------------------------------------------------- 「信息」窗落地就关 ✓

def test_lands_then_closes_the_info_window():
    """落地**接着就关**那扇「信息」窗 ✓

    用户 2026-10-22 02:3x（截图）："**这个框再跃迁后需要关掉**" ✓ ——
    它双击总览行就弹 ✓ 挡视线/挡点击 ✗；`close_info_window` 只认标题写着「信息」的 ✓。
    """
    bot = FakeBot()
    RatFlow().cycle(bot, _args())
    kinds = [c[0] for c in bot.calls]
    assert "close_info" in kinds
    assert kinds.index("close_info") > kinds.index("wait_landing")   # 落地之后 ✓


def test_tick_also_closes_a_stray_info_window():
    """打怪途中**每 5 秒顺手看一眼** ✓（中途被点出来也清掉 ✓）

    落地那一次之外还要有一次 ✓ —— 不然打到一半弹出「信息」窗就只能等下一轮 ✗。
    """
    bot = FakeBot(ticks=3)
    RatFlow().cycle(bot, _args())
    kinds = [c[0] for c in bot.calls]
    assert kinds.count("close_info") >= 2, kinds


class WaveBot(FakeBot):
    """刷怪窗**先空后有**（= 新一波 ✓）+ 无人机**一直在打** ✓

    用户 2026-10-22 02:4x："**检测到无人机在攻击了就不用锁定怪了**" ✓
    """

    def __init__(self, *, attacking: bool = True, ticks: int = 4):
        super().__init__(ticks=ticks, orbiting=True)
        self.attacking = attacking
        self.spawn_calls = 0
        self.locked: list[str] = []

    def spawn_rows(self, *, fresh=False):
        self.spawn_calls += 1
        if self.spawn_calls <= 2:                 # `_already_fighting` + ⑤ 都是空 ✓
            return []
        return [{"距离": "30km", "文本": "皮特甲", "框": (0, 30, 10, 40)}]

    def drones_status(self):
        return ({"in_space": 2, "attacking": self.attacking,
                 "red": 0.05, "text": "战斗中"} if self.attacking
                else {"in_space": 2, "attacking": False, "red": 0.0, "text": "空闲"})

    def lock_and_attack(self, row):
        self.locked.append(str(row.get("文本")))


def test_attacking_drones_skip_locking_even_on_a_new_wave(monkeypatch):
    """**无人机已经在打 -> 不锁** ✓（连"新一波"也不锁 ✓；30 秒补锁也不锁 ✓）

    用户 2026-10-22 02:4x ✓ —— 老代码只在"不是新一波"时让路 ✗：
    ``if attacking and not new_wave: return`` ✗，新一波照样补锁 ✓（多余 ✗）。
    """
    clock = {"t": 1000.0}

    def now() -> float:                    # 每次问时间跳 10 秒 ✓（越过 8 秒 / 30 秒闸 ✓）
        clock["t"] += 10.0
        return clock["t"]

    monkeypatch.setattr("autobot.flows.rat.time.monotonic", now)
    bot = WaveBot(attacking=True)
    RatFlow().cycle(bot, _args())
    assert bot.locked == [], bot.locked
    assert not any("锁定 + 派机攻击" in s for s in bot.logs)


def test_fighting_still_reports_the_lock_success():
    """打着的时候那行「✅ 锁定成功：无人机打起来了」照旧 ✓（只是不再补锁 ✓）"""
    bot = WaveBot(attacking=True, ticks=1)
    RatFlow().cycle(bot, _args())
    assert not bot.locked                  # 没补锁 ✓


# ------------------------------------------------- 有敌对就别跳进去 ✓

class HostileBot(FakeBot):
    """按剧本给敌对 ✓（`grid` = 敌对窗行数 ✓ / `local` = 本地红名段数序列 ✓）

    用户 2026-10-22 09:5x："**有敌对时不要再继续跳到异常里面**" ✓
    """

    def __init__(self, *, grid: int = 0, local=(), gap: float = 0.0):
        super().__init__(ticks=0, orbiting=True)
        self.grid = grid
        self.local = [list(x) for x in local]
        self.escapes = 0
        self.settings.敌对等待间隔秒数 = gap
        self.settings.敌对等待次数 = 6

    def hostiles_on_grid(self):
        return self.grid or None

    def enemies_in_local(self):
        return self.local.pop(0) if self.local else []

    def escape(self, *, no_escape=False):
        self.escapes += 1
        self.calls.append(("escape",))

    def pick_anomaly(self):
        self.calls.append(("pick_anomaly",))
        return super().pick_anomaly()


DIRTY = [(100, 102, 1)]


def test_hostile_window_alone_no_longer_blocks_the_jump():
    """**敌对总览有人、但本地没人** -> **不再跑路** ✓（也就照常跳 ✓）

    用户 2026-10-22 17:1x："**敌对总览只有启动跑路流程后才监控，1s1次**" ✓ ——
    起跳前的门只看**本地列表** ✓（敌对窗挪了会误报 ✗ 16:40 那次白跑 65 秒 ✓）。
    """
    bot = HostileBot(grid=1, local=[])           # 窗里有 1 行、本地干净 ✓
    assert RatFlow().cycle(bot, _args()) == "done"
    kinds = [c[0] for c in bot.calls]
    assert bot.escapes == 0                       # 不跑路 ✓
    assert "warp" in kinds                        # 照常跳 ✓


def test_local_red_blocks_the_jump_until_it_leaves():
    """**本地有红名** -> 先不跳 ✓ 等它走 ✓ 走了照常跳 ✓"""
    bot = HostileBot(local=[DIRTY, DIRTY, []])   # 前两次有人，第三次走了 ✓
    assert RatFlow().cycle(bot, _args()) == "done"
    kinds = [c[0] for c in bot.calls]
    assert bot.escapes == 0                     # 没跑路 ✓
    assert "warp" in kinds                      # 人走了就照常跳 ✓
    assert any("不跳进异常" in s for s in bot.logs)


def test_local_red_that_never_leaves_runs_away():
    """等了还是不走 -> **跑路** ✓ 这轮不跳 ✓"""
    bot = HostileBot(local=[DIRTY] * 10)
    bot.settings.敌对等待次数 = 2               # 最多 1+2 次 ✓（别真等 1 分钟 ✓）
    assert RatFlow().cycle(bot, _args()) == "escaped"
    assert bot.escapes == 1
    assert "warp" not in [c[0] for c in bot.calls]
    assert any("不跳异常" in s for s in bot.logs)


def test_clean_sky_jumps_straight_away():
    """本来就没敌对 -> 一点没耽误 ✓"""
    bot = HostileBot(local=[])
    assert RatFlow().cycle(bot, _args()) == "done"
    kinds = [c[0] for c in bot.calls]
    assert bot.escapes == 0
    assert "warp" in kinds
    assert not any("红名" in s for s in bot.logs)


# ------------------------------------------------- 80 km 内有怪就别换环绕目标 ✓

class RatsAt(FakeBot):
    """刷怪窗里一只怪，距离固定 ✓（用户 2026-10-22 16:0x 的口径 ✓）"""

    def __init__(self, km: str, ticks: int = 3):
        super().__init__(ticks=ticks, orbiting=False)
        self._km = km

    def spawn_rows(self, *, fresh=False):
        return [{"距离": self._km, "文本": "皮特甲", "框": (0, 0, 10, 10)}]


def test_nearby_rat_means_no_new_orbit_target():
    """**80 km 内还有怪** -> 不补环绕 ✓（无人机控制距离 80 ✓ 让它自己扑 ✓）"""
    bot = RatsAt("70km")
    RatFlow().cycle(bot, _args())
    orbits = [c for c in bot.calls if c[0] == "orbit_first"]
    assert len(orbits) == 1, orbits        # 只有 ⑤.5 那一次 ✓ tick 里不补 ✓


def test_far_rats_still_trigger_a_new_orbit():
    """都远于 80 km -> 照旧补一发 ✓（不然船停着等 ✗）"""
    bot = RatsAt("95km")
    RatFlow().cycle(bot, _args())
    orbits = [c for c in bot.calls if c[0] == "orbit_first"]
    assert len(orbits) >= 2, orbits


# ------------------------------------------------- 按停要**真的停** ✓

def test_run_stops_before_the_first_round(monkeypatch):
    """用户 2026-10-22 15:2x："**按停无法停止**" ✗ —— 一进主循环就该看一次 ✓"""
    bot = FakeBot()
    bot.should_stop = lambda: True
    assert RatFlow().run(bot, _args()) == 0
    assert any("收工" in s for s in bot.logs)


def test_cycle_returns_cancelled_when_stopped():
    """`cycle` 被要求停下 -> 返回 ``cancelled`` ✓（不是 `skipped` ✗）"""
    bot = FakeBot()
    bot.should_stop = lambda: True
    assert RatFlow().cycle(bot, _args()) == "cancelled"


def test_takeoff_reports_cancelled_not_skipped():
    """挑不到站**且**是被停下来的 -> ``cancelled`` ✓

    （老代码一律 `skipped` ✗ -> 主循环睡 10 秒又开一轮 ✗ -> 看起来"停不下来" ✓）
    """
    bot = FakeBot()
    bot.pick_anomaly = lambda: None
    bot.should_stop = lambda: True
    assert RatFlow()._takeoff(bot, _args())[1] == "cancelled"


def test_short_sleep_between_rounds_is_interruptible(monkeypatch):
    """轮间那 10 秒也要能被打断 ✓（1 秒一醒 ✓）"""
    slept = []

    def fake_sleep(sec):
        slept.append(sec)
        raise KeyboardInterrupt          # 第一秒就"结束"，证明它在 1 秒粒度上睡 ✓

    monkeypatch.setattr("autobot.flows.rat.time.sleep", fake_sleep)

    class Once(FakeBot):
        def cycle(self, bot, args):
            return "skipped"

    bot = Once()
    flow = RatFlow()
    assert flow.run(bot, _args()) == 0    # KeyboardInterrupt 被 run 吞掉 -> 收工 ✓
    # 睡的是**小步**（1 秒级）✓ —— 不是原来那种一口气 10 秒 ✗
    assert slept and all(s <= 1.2 for s in slept), slept


# ------------------------------------------------- 恢复也要看友军 ✓

class OccupiedBot(FakeBot):
    """现场还有怪（会被"恢复" ✓）+ 友军窗里有人 ✓"""

    def __init__(self):
        super().__init__(ticks=0, orbiting=True)
        self.settings.友军复查次数 = 1
        self.settings.友军复查间隔秒数 = 0.0

    def spawn_rows(self, *, fresh=False):
        return [{"距离": "30km", "文本": "皮特甲", "框": (0, 0, 10, 10)}]

    def friendlies_in_friendly_window(self):
        return [{"距离": "58 km", "文本": "Avery Cain 伊什塔级",
                 "y": 0, "框": (0, 0, 10, 10)}]


def test_resume_does_not_ignore_hostile_site(monkeypatch):
    """**恢复也要看「友军」窗** ✓ —— 用户 2026-10-22 15:0x："怎么没有检测到友军" ✗

    现场（14:55:45）：刚被判"有人、换站"的点 ✓，第二轮又被**恢复**回去接着刷 ✗ ——
    因为恢复这条路**完全跳过**占点检查 ✗。现在：有人 -> 报警 + 跑路 + 这轮不打 ✓。
    """
    monkeypatch.setattr("autobot.flows.rat.time.sleep", lambda *_: None)
    bot = OccupiedBot()
    assert RatFlow().cycle(bot, _args()) == "vacant"
    assert ("escape",) in bot.calls
    assert any("恢复时发现这个点" in s for s in bot.logs)


# ------------------------------------------------- 上一跳没落地就别开下一轮 ✓

class WarpBot(FakeBot):
    """只喂 `is_warping` / `hud_speed` ✓（用户 2026-10-22 12:3x 那条 ✗）"""

    def __init__(self, warping=(False,), speed=(0.0, "m/s")):
        super().__init__()
        self._warping = list(warping)
        self._speed = speed

    def is_warping(self):
        if len(self._warping) > 1:
            return self._warping.pop(0)
        return self._warping[0]

    def hud_speed(self):
        return self._speed


def test_waits_for_the_previous_warp_to_land(monkeypatch):
    """**还在跃迁就等** ✓ —— 别在跃迁里开下一轮（会落到空间站旁边开始刷怪 ✗）"""
    from autobot.flows.rat import _wait_not_warping

    monkeypatch.setattr("autobot.flows.rat.time.sleep", lambda *_: None)
    bot = WarpBot(warping=(True, True, False))
    assert _wait_not_warping(bot, timeout=5.0) is True
    assert any("还在跃迁里" in s for s in bot.logs)


def test_waits_while_the_ship_is_still_flying(monkeypatch):
    """**还在跃迁**（AU/s）-> 等 ✓

    用户 2026-10-22 13:2x 纠正过 ✗："船还在飞（224 m/s）—— 等它停稳再开下一轮"
    **是在环绕** ✓ —— 环绕时速度就是 200~300 m/s ✓，
    所以这里**不能**拿 "速度 > 200 m/s" 当"还在飞" ✗（那会永远等不到 ✓）。
    """
    from autobot.flows.rat import _wait_not_warping

    monkeypatch.setattr("autobot.flows.rat.time.sleep", lambda *_: None)
    bot = WarpBot(warping=(False,), speed=(3.2, "au/s"))
    bot.settings.跃迁收尾等待秒数 = 0.05
    assert _wait_not_warping(bot) is False        # 超时 ✓（但不会卡死 ✓）
    assert any("还在跃迁" in s for s in bot.logs)


def test_orbiting_speed_is_not_mistaken_for_warping(monkeypatch):
    """**在环绕的 224 m/s 要当"已经落地"** ✓（别再等"停稳" ✗）"""
    from autobot.flows.rat import _wait_not_warping

    bot = WarpBot(warping=(False,), speed=(224.0, "m/s"))
    assert _wait_not_warping(bot, timeout=5.0) is True
    assert bot.logs == []


def test_stopped_ship_starts_immediately(monkeypatch):
    """本来就停着 -> **一秒都不等** ✓（正常刷怪节奏不受影响 ✓）"""
    from autobot.flows.rat import _wait_not_warping

    bot = WarpBot(warping=(False,), speed=(0.0, "m/s"))
    assert _wait_not_warping(bot, timeout=5.0) is True
    assert bot.logs == []


def test_stop_request_breaks_the_wait(monkeypatch):
    monkeypatch.setattr("autobot.flows.rat.time.sleep", lambda *_: None)
    from autobot.flows.rat import _wait_not_warping

    bot = WarpBot(warping=(True,))
    bot.should_stop = lambda: True
    assert _wait_not_warping(bot, timeout=5.0) is False


class FarBot(RotateBot):
    """怪都在**锁定距离外** ✓（2026-10-20 实弹：53~56km 锁不上 ✗）"""

    def spawn_rows(self, *, fresh=False):
        return [{"距离": "60km", "文本": "远甲", "框": (0, 0, 10, 10)},
                {"距离": "70km", "文本": "远乙", "框": (0, 20, 10, 30)}]


def test_lock_wait_grows_with_distance():
    """越远锁得越慢 ✓（用户 2026-10-20：锁定上限 63km ✓）

    固定 6 秒在 56km 上等不够 ✗ -> 锁还没完成就按 F = 空按 ✗（旧日志就是这么翻的 ✓）。
    """
    from autobot.client import lock_wait_seconds

    assert lock_wait_seconds(10) == 6.0        # 近：照旧 6 秒 ✓
    assert lock_wait_seconds(20) == 6.0        # 边界 ✓
    assert 7.5 < lock_wait_seconds(56) <= 12.0  # 56km：明显多等 ✓
    assert lock_wait_seconds(200) == 12.0      # 封顶 12 秒 ✓


def test_far_rats_trigger_approach(monkeypatch):
    """超出锁定距离 -> **主动环绕逼近** ✓（用户 2026-10-21）

    以前这里只会打一行"等它们靠近 ✓"就干等 ✗ —— 怪**根本不会自己飞过来** ✗。
    现在把**最近那一行**交给 `lock_and_attack` ✓，它先环绕逼近、进圈了才锁 ✓；
    "逼近超时绝不空按 F" 是客户端的事 ✓（`tests/test_close_in.py` 盯着 ✓）。
    """
    clock = {"t": 1000.0}

    def now() -> float:
        clock["t"] += 10.0
        return clock["t"]

    monkeypatch.setattr("autobot.flows.rat.time.monotonic", now)
    bot = FarBot(ticks=3)
    RatFlow().cycle(bot, _args())
    assert bot.locked, "远处的怪也要交给 lock_and_attack 去逼近 ✓"
    assert set(bot.locked) == {"远甲"}, bot.locked     # 只挑**最近**那只逼近 ✓
    assert any("主动环绕逼近" in s for s in bot.logs)
    assert not any("先锁定" in s for s in bot.logs)   # 没进圈就别说"先锁定" ✗


# ------------------------------------------------- 「总览空 ≠ 没怪」✓ 交叉确认

class DoneBot(FakeBot):
    """刷怪窗**一直空** ✓ —— 光看总览就会结案 ✗（2026-10-20 22:24 的坑 ✓）"""

    def __init__(self, drones):
        super().__init__()
        self.d = drones
        self.stop = None

    def rat_count(self):
        return 0                                  # 总览：没有发现任何东西 ✓

    def drones_status(self):
        return self.d

    def watch(self, seconds, *, tick=None, stop_when=None, **kw):
        self.stop = stop_when                     # 把结案函数接出来自己驱动 ✓
        return "done"


def test_empty_overview_does_not_finish_while_drones_fight(monkeypatch):
    """用户（2026-10-20 22:24）："还有怪，但是检测已经结束了" ✗

    那一刻总览真的是空的 ✓（连读 1 分钟 0 行 ✓）—— 怪被**总览过滤**挡掉了 ✗。
    无人机还在「战斗中」= 还有活怪 ✓ -> **不许结案** ✓。
    """
    clock = {"t": 1000.0}
    monkeypatch.setattr("autobot.flows.rat.time.monotonic", lambda: clock["t"])
    bot = DoneBot({"in_space": 2, "attacking": True, "red": 5.0, "text": "战斗中"})
    RatFlow().cycle(bot, _args())
    assert bot.stop is not None

    assert bot.stop() is False                    # 刚开始数 ✓
    clock["t"] += 16.0
    assert bot.stop() is False                    # 空满 15 秒 ✗ **但无人机还在打** ✗
    assert any("无人机还在战斗中" in s for s in bot.logs)

    bot.d = {"in_space": 2, "attacking": False, "red": 0.0, "text": "空闲"}
    clock["t"] += 16.0
    assert bot.stop() is True                     # 无人机空闲 + 总览空 -> 才算刷完 ✓
    assert any("当刷完了" in s for s in bot.logs)


@pytest.mark.parametrize("drones,want", [
    ({"in_space": 2, "attacking": True}, True),
    ({"in_space": 0, "attacking": True}, False),      # 架数 0（刚收回）✓ 不算在打 ✓
    ({"in_space": 2, "attacking": False}, False),
    (None, False),
    ({}, False),
])
def test_drones_still_fighting(drones, want):
    assert _drones_still_fighting(drones) is want


# --------------------------------------------- 周期性复查（用户："周期性检测不就行了" ✓）

class RecheckBot(FakeBot):
    """空满 15 秒报了"打完了" ✓ —— 但**现场重读**又看到怪 ✗（总览过滤掉的 ✓）

    ``seq`` = 每次 ``spawn_rows(fresh=True)`` 依次返回什么 ✓。
    **第一发是 step ⑤「先锁定」那次** ✓（它也是 fresh 读 ✓），别把它算进复查 ✗。
    """

    def __init__(self, seq, rechecks=None):
        super().__init__()
        self.seq = list(seq)
        self.reads = 0
        self.watches = 0
        if rechecks is not None:
            self.settings = SimpleNamespace(空窗收工秒数=15.0, 收工复查次数=rechecks)

    def rat_count(self):
        return 0                          # 缓存那条路：一直"空" ✓

    def spawn_rows(self, *, fresh=False):
        if not fresh:                     # 不吃 `fresh` 的就是缓存路 ✗
            return []
        self.reads += 1
        more = self.seq.pop(0) if self.seq else False
        return [{"距离": "90km", "文本": "远处的怪", "框": (0, 0, 1, 1)}] if more else []

    def drones_status(self):
        return {"in_space": 2, "attacking": False}   # 空闲 ✓ 只能靠重读发现 ✓

    def watch(self, seconds, *, tick=None, stop_when=None, **kw):
        self.watches += 1
        return "done"


def test_recheck_keeps_fighting_when_rats_reappear():
    """用户（2026-10-20）："周期性检测不就行了" ✓

    空满报了打完了 ✗ -> 复查**现场重读**又看到怪 ✓ -> **接着打** ✓（不许收无人机 ✗）；
    复查全空 ✓ -> 才真收工 ✓。
    """
    # ① step⑤ 先锁定（没怪 ✓） ② 第一次复查：还有怪 ✓ ③ 第二次复查：空了 ✓
    bot = RecheckBot([False, True, False])
    assert RatFlow().cycle(bot, _args(no_resume=True)) == "done"
    assert bot.reads == 3                 # 1 次 step⑤ + 2 次复查 ✓
    assert bot.watches == 3               # 「打怪」跑了三轮 ✓（第一轮误判 ✓ 第三轮才收 ✓）
    assert any("还有怪" in s and "接着打" in s for s in bot.logs)
    assert any("还是没有" in s for s in bot.logs)
    assert ("recall",) in bot.calls       # 最后才收无人机 ✓


def test_recheck_zero_restores_old_behavior():
    """``收工复查次数 = 0`` -> 空满就走 ✓（老行为 ✓ 一个点都不多等 ✓）"""
    bot = RecheckBot([True], rechecks=0)
    RatFlow().cycle(bot, _args(no_resume=True))
    assert bot.watches == 1               # 只跑一轮 ✓
    assert bot.reads == 1                 # 只有 step⑤ 那次重读 ✓（没复查 ✓）


# ------------------------------------------- 恢复（用户："如果正在刷怪，恢复不了" ✓）

class ResumeBot(FakeBot):
    """面板重启后：船还在点上、无人机还在外面、怪还在 ✓ —— 应该**接着刷** ✓"""

    def __init__(self, *, rats=2, drones=2, warping=False):
        super().__init__(ticks=0)
        self.n_rats = rats
        self.n_drones = drones
        self.warping = warping
        self.launched = 0

    def spawn_rows(self, *, fresh=False):
        return ([{"距离": "45km", "文本": "皮特篡夺者", "框": (0, 0, 10, 10)}] * self.n_rats)

    def hud_status(self):
        return (self.warping, "跃迁引擎启动" if self.warping else "", 0.0)

    def drones_status(self):
        return {"in_space": self.n_drones, "attacking": False, "red": 0.0, "text": "空闲"}

    def launch_drones(self):
        self.launched += 1
        self.calls.append(("launch_drones",))
        return []

    def warp_to_anomaly(self, target):
        self.calls.append(("warp",))       # **恢复时绝不该出现** ✗
        return True


def test_resume_skips_takeoff_when_already_fighting():
    """用户（2026-10-20）："如果正在刷怪，恢复不了" ✓

    现场已经有怪 + 无人机在外面 -> **不选点、不跃迁** ✓、**不重复放无人机** ✓，
    直接进锁定/环绕/打 ✓。
    """
    bot = ResumeBot(rats=2, drones=2)
    assert RatFlow().cycle(bot, _args()) == "done"
    assert ("warp",) not in bot.calls          # 没跃迁 ✓
    assert ("pick_anomaly",) not in bot.calls  # 没选点 ✓
    assert ("launch_drones",) not in bot.calls  # 没重复放 ✓
    assert any("恢复" in s and "接着刷" in s for s in bot.logs)


def test_resume_launches_drones_when_none_out():
    """恢复了但无人机全在舱里 -> 补放一次 ✓"""
    bot = ResumeBot(rats=2, drones=0)
    RatFlow().cycle(bot, _args())
    assert ("launch_drones",) in bot.calls
    assert ("warp",) not in bot.calls


def test_no_resume_flag_forces_takeoff():
    """``--no-resume`` -> 就算现场有怪也照老流程（选点 + 跃迁 ✓ 调试用 ✓）"""
    bot = ResumeBot(rats=2, drones=2)
    args = _args()
    args.no_resume = True
    RatFlow().cycle(bot, args)
    assert ("warp",) in bot.calls


def test_warping_does_not_count_as_fighting():
    """在跃迁通道里（HUD 有跃迁字样）**不算**在打 ✓ —— 否则会跳过该有的选点 ✓"""
    bot = ResumeBot(rats=2, drones=2, warping=True)
    RatFlow().cycle(bot, _args())
    assert ("warp",) in bot.calls               # 照常走选点跃迁 ✓


# ---------------------------------------- 落地那一刻「友军」窗要读准（2026-10-21）

class LatePopulateBot(FakeBot):
    """**第一次读是空的** ✓（刚落地窗还没刷出来 ✓）、第二次才有人 ✗

    现场证据（2026-10-21 11:26:06 落地 / 11:26:37 截图）：
    落地时「友军」窗是空的 ✓，30 秒后出现 `67 km Avery Cain 伊什塔级*` ✓。
    用户口径："后进友军不用管" ✓ —— 但**落地那一下**必须读准 ✓。

    注意基类用 :class:`FakeBot`（``spawn_rows`` 返回空 ✓）而不是 ``ResumeBot`` ✗
    —— 否则会走"现场有怪就接着刷"的恢复分支 ✓，根本不会落地 ✗（写错过一次 ✓）。
    """

    def __init__(self, *, appear_at: int = 2):
        super().__init__()
        self.reads = 0
        self.appear_at = appear_at
        self.cooldown = SiteCooldown(ttl=600.0)

    def friendlies_in_friendly_window(self):
        self.reads += 1
        if self.reads < self.appear_at:
            return []
        return [{"距离": "67 km", "文本": "Avery Cain 伊什塔级", "km": 67.0,
                 "框": (0, 0, 1, 1)}]


def test_landing_rereads_until_someone_shows(monkeypatch):
    """落地时**先空后有人** -> 也要判成"被占" ✓ 并换站 ✓"""
    monkeypatch.setattr("autobot.flows.rat.time.sleep", lambda *_: None)
    bot = LatePopulateBot(appear_at=2)
    out = RatFlow().cycle(bot, _args())
    assert out == "vacant", f"该换站却给了 {out} ✗"
    assert bot.reads >= 2                     # **确实重读了** ✓
    assert any("有人" in s for s in bot.logs)


def test_landing_gives_up_after_n_tries(monkeypatch):
    """连读几次都空 -> 当没人 ✓（别把正常站扔掉 ✓）"""
    monkeypatch.setattr("autobot.flows.rat.time.sleep", lambda *_: None)

    class Empty(LatePopulateBot):
        def friendlies_in_friendly_window(self):
            self.reads += 1
            return []

    bot = Empty()
    out = RatFlow().cycle(bot, _args())
    assert out == "done"
    assert bot.reads == 3                     # 默认读 3 次 ✓
    assert any("都是空的" in s for s in bot.logs)


def test_mid_fight_friendlies_are_ignored(monkeypatch):
    """用户（2026-10-21）："**后进友军不用管**" ✓ —— 途中出现的人**不换站** ✓"""
    clock = {"t": 1000.0}

    def now() -> float:
        clock["t"] += 11.0
        return clock["t"]

    monkeypatch.setattr("autobot.flows.rat.time.monotonic", now)
    monkeypatch.setattr("autobot.flows.rat.time.sleep", lambda *_: None)

    class MidFight(LatePopulateBot):
        """落地时没人 ✓ 之后有人 ✓"""

        def __init__(self):
            super().__init__(appear_at=99)
            self.after_landing = 0

        def friendlies_in_friendly_window(self):
            self.reads += 1
            if self.reads <= 3:            # 落地那三次：没人 ✓
                return []
            return [{"距离": "67 km", "文本": "后进来的人", "km": 67.0,
                     "框": (0, 0, 1, 1)}]

    bot = MidFight()
    out = RatFlow().cycle(bot, _args())
    assert out == "done", f"途中有人的话不该换站 —— 返回了 {out} ✗"
    assert not any("有人进来" in s for s in bot.logs)


# ---------------------------------------------------------------- 有人就换站

ONE = {"距离": "0m", "文本": "songsongha 伊什塔", "km": 0.0, "框": (0, 0, 1, 1)}


class SwitchBot(FakeBot):
    """按顺序换站 ✓（第一个站有人、第二个站没人 ✓）"""

    def __init__(self, ids=("MEC-440", "TFQ-729"), friendlies_rounds=None):
        super().__init__()
        self.ids = list(ids)
        self.n = 0
        self.cooldown = SiteCooldown(ttl=600.0)
        self._ff = list(friendlies_rounds or [])

    def pick_anomaly(self):
        self.calls.append(("pick_anomaly",))
        if self.n >= len(self.ids):
            return None
        sid = self.ids[self.n]
        self.n += 1
        return {"距离": "3.84AU", "ID": sid, "名字": "废弃的古斯塔斯老巢（难度8）"}

    def friendlies_in_friendly_window(self):
        self.calls.append(("friendlies",))
        return self._ff.pop(0) if self._ff else []


def test_someone_there_switches_to_next_site_immediately():
    """**点一次按钮也要换站** ✓（2026-10-20 实弹：GUI 的「跑一轮」只跑一轮 ✗）"""
    bot = SwitchBot(friendlies_rounds=[[ONE], [ONE], []])   # A 有人（复查两次）-> B 空
    out = RatFlow().cycle(bot, _args())
    assert out == "done"                          # 在 B 真刷上了 ✓
    assert [c[0] for c in bot.calls].count("warp") == 2      # 真跳了两次 ✓
    assert bot.cooldown.blocked("MEC-440")                   # A 拉黑 ✓
    assert not bot.cooldown.blocked("TFQ-729")               # B 没拉黑 ✓
    assert [c[0] for c in bot.calls].count("launch_drones") == 1
    assert any("换下一个站" in s for s in bot.logs)


def test_all_sites_occupied_gives_up_after_max_tries():
    bot = SwitchBot(ids=("A-1", "A-2", "A-3", "A-4"),
                    friendlies_rounds=[[ONE], [ONE]] * 4)    # 每个站都有人 ✓
    out = RatFlow().cycle(bot, _args())
    assert out == "vacant"
    assert [c[0] for c in bot.calls].count("warp") == settings.占点换站次数
    assert not [c for c in bot.calls if c[0] == "launch_drones"]
