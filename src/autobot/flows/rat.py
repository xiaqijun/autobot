"""刷怪流程（废弃古斯塔斯老巢）—— 一轮：读名单 -> 跃迁 -> 放机 -> 打 -> 收机 ✓

从 ``scripts/farm_loop.py`` 搬进来的 ✓（那边现在只剩转发壳子 ✓）。

一轮（cycle）是什么
-------------------
    ⓪ 初始化（**一个会话只做一次** ✓）：认窗 + **开主动防御装备** ✓
       （用户口径 2026-10-20："初始化：识别窗口-开主动防御装备" ✓）
    ① 读扫描器（OCR ✓ 不动键鼠）-> 挑**最近的废弃古斯塔斯老巢**（跳过刚被人占过的 ✓）
    ② 点那一行 -> 右键 -> 跃迁至 ``settings.默认跃迁距离_km``（50 km ✓）内
    ③ 途中：开防御装备 ★（**先看状态**，已开的不按 ✓）
    ④ 等落地（最多 --travel 秒 ✓ 判据：状态「跃迁中」-> **<50km 一类距离字** ✓ / 速度归零 ✓）—— 期间每 1 秒盯本地（红名 -> 应急 ✓）
    ④.4 **落地先看「友军」窗** ✓ —— 有人 = 这个点被占了 -> **不进入**：
        拉黑这个站（``settings.占点冷却秒数`` 默认 10 分钟 ✓）+ **立刻跃迁走** ✓
        （用户口径 2026-10-20："只有有人才判断为不进入" ✓ ——
         刷怪窗空**不算**被占 ✗，那只是这站没货 ✓）
    ⑤ 放无人机（Shift+F）
    ⑥ 攻击装备（``settings.攻击装备`` 填了才开 ✓）
    ⑦ 打（--farm 秒）—— 每 1 秒盯本地、每 60 秒复查防御 ✓
       **目标死了船会停** -> tick 里发现"不在环绕"就**重新绕**（有残骸绕残骸 ✓）
       （用户："环绕怪 - 怪消失，环绕残骸" ✓）
    ⑧ 收无人机（Shift+R）-> 回 ①
       打完判据：刷怪窗**连续空 15 秒**（``settings.空窗收工秒数`` ✓）-> 跳下一个点 ✓

每一步失败了怎么办（可持续的关键）
----------------------------------
    读名单失败 / 没有目标   -> 重扫 / 等一会再读 ✓ 不退出 ✓（``bot.pick_anomaly`` ✓）
    没点到「跃迁至 0 m 内」 -> 报警 + 这轮不跳，下一轮重选 ✓
    落地发现有人占着       -> 拉黑这个站 + 回主循环直接选别的 ✓（``vacant`` ✓）
    防御装备掉了           -> 报警 + 自动重开 ✓
    本地出现红名           -> 应急：**先收无人机** + 跑路（不等回舱 ✓）
    任何异常               -> 打印 + 睡 15 秒 + 接着转 ✓（不整个崩掉 ✓）
"""

from __future__ import annotations

import time
import traceback

from .. import anomalies
from ..site_cooldown import site_key
from .base import Flow


def _s(bot, attr: str, default):
    """settings 里读一个值（缺了就用默认 ✓）"""
    return getattr(bot.settings, attr, default)


def _defense_keys(bot) -> list:
    return [k for k in _s(bot, "防御装备", ("alt+f1", "alt+f2")) if k]


def _stopped(bot) -> bool:
    """**用户要求停下**了吗 ✓（用户 2026-10-22 15:2x："按停无法停止" ✗）

    为什么单独包一层 ✓：``bot.should_stop`` 可能是 ``None`` ✓（命令行跑的时候 ✓），
    也可能是个会抛异常的回调 ✓ —— 停不下来是**最**要命的那种 bug ✗，
    所以这里一律兜住 ✓，永远给个 bool ✓。
    """
    try:
        cb = getattr(bot, "should_stop", None)
        return bool(cb is not None and cb())
    except Exception:
        return False


def _wait_not_warping(bot, timeout: float | None = None) -> bool:
    """**等上一条跃迁落地** ✓ —— 跑路跳出去之后别立刻开始下一轮 ✗

    用户 2026-10-22 12:3x："**怎么跳到了空间站，还进入了刷怪进程**" ✗

    现场（`panel_log.txt` 12:27 ✓）：跑路跳到「阿塔诺」（建筑 ✓ 就是用户说的"空间站"）——
    跃迁指令 12:27:29 才发 ✓，10 秒后（12:27:39）流程就开了**第 2 轮** ✓，
    可那时**船还在跃迁里** ✗：新那一发右键菜单点不动（游戏不接 ✓），
    船最后落到建筑旁边 ✓，而 `wait_landing` 又拿"距目的地 49km"当落地 ✓
    -> 机器人就在**空间站旁边**开始放无人机/刷怪了 ✗。

    所以：每一轮开跑之前，先确认**船不在跃迁中、速度也掉下来了** ✓（最多等
    ``settings.跃迁收尾等待秒数`` ✓ 默认 90 秒 ✓）。

    :return: 停了 ``True`` ✓ / 超时 ``False``（照样往下走，日志会提醒 ✓）
    """
    timeout = float(timeout if timeout is not None
                    else _s(bot, "跃迁收尾等待秒数", 90.0))
    t0 = time.monotonic()
    waited = False
    while time.monotonic() - t0 < timeout:
        stop = getattr(bot, "should_stop", None)
        if stop is not None and stop():
            return False
        try:
            warping = bot.is_warping()
        except Exception:
            warping = False
        try:
            speed, unit = bot.hud_speed()
        except Exception:
            speed, unit = None, ""
        # **只等"还在跃迁"** ✓ —— 判据是 HUD 状态 / 速度单位还是 AU/s ✓
        # 用户 2026-10-22 13:2x："船还在飞（224 m/s ✓）—— 等它停稳再开下一轮 ✓
        # **是在环绕**" ✗ —— 对 ✓：**环绕时速度就是 200~300 m/s** ✓，
        # 拿"速度 < 200 m/s"当落地会**永远等不到** ✗（在环绕的船不减速 ✓）。
        if warping or str(unit or "").lower() == "au/s":
            if not waited:
                waited = True
                extra = ""
                if speed is not None and str(unit or "").lower() == "au/s":
                    extra = f"（{speed:g} au/s ✓）"
                bot.say(f"   还在跃迁里{extra} —— **等它落地再开下一轮** ✓")
            time.sleep(1.0)
            continue
        if waited:
            bot.say(f"   ✅ 落地了（等了 {time.monotonic() - t0:.1f} 秒 ✓）—— 开下一轮 ✓")
        return True
    if waited:
        bot.say(f"   ⚠️ 等了 {timeout:g} 秒**还在跃迁** ✗ —— 照样往下走"
                f"（这一轮可能白跑 ✓）")
    return False


def _reorbit_gap(bot) -> float:
    """补环绕的**最小间隔** ✓（``settings.补环绕间隔秒数`` ✓ 默认 3 秒 ✓）

    用户 2026-10-22 02:1x："环绕状态…要不要加实时检测" ✓ —— 心跳压到 1 秒之后，
    这里的节流也该跟着松 ✓（原来写死 8 秒 ✗：怪死了要等 6~8 秒才补上 ✓）；
    但也别太松到"每 2 秒开一次右键菜单" ✗（菜单 OCR 一次 1.5~3 s ✓）。
    """
    return float(_s(bot, "补环绕间隔秒数", 3.0))


def _drones_still_fighting(drones) -> bool:
    """无人机还在「战斗中」= **还有活怪** ✓ —— 收工判据的交叉确认 ✓

    ``drones`` 是 :meth:`autobot.client.BotClient.drones_status` 的返回值 ✓
    （``{"in_space": 架数, "attacking": bool, ...}`` ✓）；``None`` / 读不到 -> ``False`` ✓。

    .. important::
       2026-10-20 22:24 用户："还有怪，但是检测已经结束了" ✗ ——
       那一刻**总览真的是空的**（连读 1 分钟 0 行 ✓），但太空里还有怪 ✓。
       EVE 总览只列**过滤器内**的对象 ✗ -> 总览空 ≠ 没怪 ✗。
       无人机窗是另一条独立证据 ✓：还在"战斗中"就说明有活着的目标 ✓ -> 不许结案 ✓。
    """
    if not drones:
        return False
    try:
        return int(drones.get("in_space") or 0) > 0 and bool(drones.get("attacking"))
    except (TypeError, ValueError, AttributeError):
        return False


def _already_fighting(bot) -> int:
    """**我们现在是不是已经在刷怪点里打着** ✓ -> 刷怪窗里的怪数（0 = 不在 ✓）

    用户（2026-10-20）："**如果正在刷怪，恢复不了**" ✗ ——
    面板一重启（或按了停再按跑），这一轮就废了 ✗：船明明还在点上、无人机还在外面、
    怪还在周围，但 flow 又从"选点 -> 跃迁"开始 ✗ —— 等于把正在打的这一轮**扔掉** ✓。

    判据**只看现场**（不存盘 ✗ —— 存了也跟现实脱节 ✓）：
      * 刷怪窗里**有怪** ✓ = 我们正站在一个没打完的点上 ✓（只有身在其中才看得见 ✓）
      * HUD **不在跃迁** ✓（在通道里的话总览是空的 ✓ 也不该判"在打" ✓）

    总览会被过滤器挡住 ✗ —— 但那种时候本来也打不到怪 ✓，交给正常流程跳下一个点 ✓。
    """
    try:
        rows = bot.spawn_rows(fresh=True)     # 不吃缓存 ✓（重启后缓存是空的 ✓）
    except Exception:
        return 0
    if not rows:
        return 0
    try:
        warping, _text, _d = bot.hud_status()
        if warping:
            return 0
    except Exception:
        pass                              # 读不到 HUD 就当没在跃迁 ✓
    return len(rows)


def _prepare(bot) -> None:
    """初始化（**一个会话只做一次** ✓）：认窗 + **开主动防御装备** ✓

    用户口径（2026-10-20）："初始化：识别窗口-开主动防御装备" ✓
    —— 防御装备**开局就开**（以前是等跃迁途中才开 ✓ 现在提前 ✓，
    途中那一发仍然留着当复查 ✓ 反正 ``ensure_modules`` 看状态、开着的不按 ✓）。

    做过的标记存在 ``bot._rat_prepared`` 上 ✓ —— GUI 点「跑一轮」是直接调
    :meth:`RatFlow.cycle`（不走 ``run`` ✓），所以这个检查放在 ``cycle`` 里也有一份 ✓。
    """
    if getattr(bot, "_rat_prepared", False):
        return
    bot.say("初始化：认窗 + 开主动防御装备 ✓")
    try:
        bot.windows()
    except Exception as exc:
        bot.say(f"   认窗失败（{exc}）—— 接着干（用档案坐标兜底）✓")
    try:
        bot.ensure_modules(_defense_keys(bot), what="主动防御装备（开局就开）")
    except Exception as exc:
        bot.say(f"   开防御装备失败（{exc}）—— 接着干 ✓")
    try:
        bot._rat_prepared = True
    except Exception:
        pass


def _in_lock_range(bot, rows) -> tuple:
    """挑出**锁定距离内**的怪 ✓ -> ``(能锁的, 最近的多远 km, 最近那一行)``

    用户 2026-10-20：**无人机控制距离 80 km** ✓（不是这个卡住的 ✓）。
    真正卡住的是**舰船锁定距离** ✗：实弹日志里怪在 **53~56 km**，
    机器人每 15 秒锁一次、按一次 F，**一次都没"锁定成功"** ✓（图标始终是空 ✓），
    无人机就一直空闲 ✗；成功的那几次都在 **25~32 km** ✓。
    所以：比 ``settings.锁定距离_km`` 远的**不去锁** ✓（锁不上还按 F 是空转 ✗）。

    2026-10-21 用户："**怪在锁定范围之外需要去主动环绕怪**" ✓ ——
    所以现在**也要把"最近那一行"带回去** ✓：``lock_and_attack`` 会先环绕它逼近 ✓
    （光说"等它们靠近"没用 ✗：怪不会自己飞过来 ✓）。
    """
    limit = float(_s(bot, "锁定距离_km", 50.0))
    keep: list = []
    nearest = float("inf")
    nearest_row = None
    for r in rows:
        km = anomalies.distance_km(str(r.get("距离", "")))
        if km < nearest:
            nearest, nearest_row = km, r
        if km <= limit:
            keep.append(r)
    return keep, nearest, nearest_row


def _occupied(bot) -> list:
    """这个点**有人占着**吗 ✓ -> 有人时返回那几行 ✓（空 = 没人 ✓）

    **只在落地那一刻判** ✓（用户 2026-10-21："**后进友军不用管**" ✓）——
    打怪途中有人进来**不换点** ✗（按用户口径 ✓ 别自作聪明 ✗）。

    但**落地那一下**必须读准 ✓：
    * 刚落地那一秒总览可能还是**上一格的残影** ✓ -> 读到有人就隔 1 秒再看一次 ✓
      （两次都有人才算 ✓）
    * **反过来更坑** ✗：落地时窗**还没刷出来**（空的 ✓）-> 直接当"没人" ✗ 就漏了 ✗
      （用户 2026-10-21 抓到的就是这个 ✓）。所以空的时候也要**再读几次** ✓
      （``settings.友军复查次数`` 次 ✓ 间隔 ``settings.友军复查间隔秒数`` ✓）。
    读失败一律当"没人" ✓（不因为 OCR 抽风就白扔一个站 ✓）。
    """
    tries = max(1, int(getattr(bot.settings, "友军复查次数", 3)))
    gap = float(getattr(bot.settings, "友军复查间隔秒数", 1.2))
    who: list = []
    for i in range(tries):
        try:
            who = bot.friendlies_in_friendly_window()
        except Exception as exc:
            bot.say(f"看「友军」窗失败（{exc}）—— 当没人 ✓")
            return []
        if who:
            break
        if i < tries - 1:
            time.sleep(gap)          # 刚落地窗还没刷出来 ✓ 等它一下再读 ✓
    if not who:
        if tries > 1:
            bot.say(f"   友军窗连读 {tries} 次都是空的 ✓ —— 当没人 ✓")
        return []
    time.sleep(1.0)
    try:
        again = bot.friendlies_in_friendly_window()
    except Exception as exc:
        bot.say(f"复查「友军」窗失败（{exc}）—— 按第一次的结果算 ✓")
        return who
    if not again:
        bot.say("   复查了一下：友军窗又空了 ✓ —— 刚才那一下是刷新的残影，"
                "照常打 ✓")
        return []
    return again


def _hostiles_gate(bot, *, no_escape: bool = False) -> str:
    """**有敌对就别再跳进异常** ✓（用户 2026-10-22 09:5x："有敌对时不要再继续跳到异常里面" ✓）

    为什么要在**跳之前**拦：跃迁是"一头扎进去"✓ —— 到了那个点、船还在通道里，
    对面已经能看见你了 ✗；跑路也得先落地 ✓（`wait_landing` 里那段跑路是被动的 ✓）。
    所以能拦就拦在起跳前 ✓。

    分两种敌对，处理不一样 ✓：

    * **本地有红名**（同一个星系 ✓ 可能很远）-> **先不跳** ✓，
      每 ``敌对等待间隔秒数`` 复查一次 ✓（最多 ``敌对等待次数`` 次 ✓）：
        - 走了 -> 照常跳 ✓
        - 一直在 -> **跑路**（去安全点）✓，这一轮不跳 ✓（下一轮再看 ✓）

    .. important::
       用户 2026-10-22 17:1x："**敌对总览只有启动跑路流程后才监控，1s1次**" ✓ ——
       所以这里**不再看敌对总览** ✗，只看**本地列表**（第一道防线 ✓）。
       敌对总览那扇窗只在 `escape`（跑路）里用 ✓。

    :return: ``"clear"``（可以跳 ✓）/ ``"escaped"``（已跑路，这轮不跳 ✓）/
             ``"cancelled"``（用户按停 ✓）
    """
    tries = max(0, int(_s(bot, "敌对等待次数", 6)))
    gap = float(_s(bot, "敌对等待间隔秒数", 10.0))
    for i in range(tries + 1):
        try:
            rows = bot.enemies_in_local()
        except Exception:
            rows = []
        if not rows:
            if i:
                bot.say("   本地红名走了 ✓ —— 照常跳异常 ✓")
            return "clear"
        stop = getattr(bot, "should_stop", None)
        if stop is not None and stop():
            return "cancelled"
        n = sum(b - a + 1 for a, b, _ in rows)
        bot.say(f"   本地有红名（{len(rows)} 段 / {n} 行扫描线）✗ —— "
                f"**不跳进异常** ✓，等 {gap:g} 秒再看"
                f"（{i + 1}/{tries + 1}）")
        if i < tries:
            time.sleep(gap)
    bot.alarm(f"敌对在本地一直没走（等了 {tries * gap:.0f} 秒）✗ —— "
              f"**不跳异常，先跑路** ✓")
    try:
        bot.escape(no_escape=no_escape)
    except Exception as exc:
        bot.say(f"   跑路没成（{exc}）—— 这轮就此打住 ✓")
    return "escaped"


class RatFlow(Flow):
    """刷怪主循环 ✓"""

    name = "rat"
    title = "刷怪：废弃古斯塔斯老巢 -> 跃迁 -> 无人机 -> 打 -> 收机"

    def add_args(self, ap) -> None:
        ap.add_argument("--cycles", type=int, default=0,
                        help="跑几轮就停（0 = 一直转 ✓）")
        ap.add_argument("--travel", type=float, default=None,
                        help="跃迁后等多少秒（默认 settings.跃迁等待秒数 ✓）")
        ap.add_argument("--farm", type=float, default=None,
                        help="打多少秒（默认 settings.打怪秒数 ✓；0 = **不设上限** ✓）")
        ap.add_argument("--no-escape", action="store_true",
                        help="红名只收无人机 + 报警，**不跑路**")
        ap.add_argument("--no-attack", action="store_true",
                        help="不开攻击装备（临时关掉 ✓）")
        ap.add_argument("--no-friendly", action="store_true",
                        help="落地不看「友军」窗（别人占着也照刷 ✗ 只在调试时用 ✓）")
        ap.add_argument("--no-resume", action="store_true",
                        help="**不恢复**：即使现场已经在刷也重新选点跃迁（调试用 ✓）")

    def fill_defaults(self, bot, args) -> None:
        if args.travel is None:
            args.travel = float(_s(bot, "跃迁等待秒数", 45.0))
        if args.farm is None:
            args.farm = float(_s(bot, "打怪秒数", 0.0))
        # **0 / 负数 = 不设上限** ✓（用户 2026-10-20："没有 900s 上限，
        # 只看 20s 刷怪窗口还有没有怪" ✓）—— 打怪只由空窗判据收工 ✓
        if args.farm is not None and args.farm <= 0:
            args.farm = float("inf")

    # ---------------- 演练 ----------------

    def dry_run(self, bot, args) -> int:
        """演练：读目标 + 念一遍动作 ✓（**不按键、不点鼠标** ✗）"""
        bot.say("演练（只读 + 念动作 —— 不按键、不点鼠标 ✗）")
        target = bot.pick_anomaly(press_allowed=False)
        if not target:
            bot.say("演练：当前没有目标 —— 真跑会重扫/等待，然后继续 ✓")
            return 0
        row = bot.row_box(target)
        bot.say(f"演练：会单击 ({row.x1},{row.top})-({row.x2},{row.bottom}) 那一行，"
                f"再右键 -> 跃迁至 0 m 内")
        bot.say(f"演练：跃迁途中开防御装备 {_defense_keys(bot)}（先看状态 ✓）")
        bot.say(f"演练：等 {args.travel:g} 秒（期间每 {_s(bot, '红名检查间隔', 1.0):g} 秒"
                f"盯本地 ✓）")
        bot.say(f"演练：落地先看「友军」窗 —— 有人（<= "
                f"{_s(bot, '友军距离阈值_km', 100.0):g} km）就不进入，"
                f"拉黑 {_s(bot, '占点冷却秒数', 600.0):g} 秒 + 跃迁走 ✓")
        bot.say(f"演练：放无人机（{_s(bot, '放无人机', 'shift+f')}）")
        atk = list(_s(bot, "攻击装备", ()))
        if atk and not args.no_attack:
            bot.say(f"演练：开攻击装备 {atk}")
        bot.say(("演练：打 **不设上限** ✓（只看刷怪窗空 "
                 f"{_s(bot, '空窗收工秒数', 20.0):g} 秒 ✓）")
                if args.farm == float("inf") else
                f"演练：打 {args.farm:g} 秒")
        bot.say(f"演练：（每 {_s(bot, '装备复查秒数', 60.0):g} 秒复查防御 ✓）")
        bot.say(f"演练：收无人机（{_s(bot, '收无人机', 'shift+r')}）")
        bot.say("演练到此为止 ✓ —— 上面这些真做会**真的按下去** ✓ 确认无误再加 --yes")
        return 0

    # ---------------- 真跑 ----------------

    def run(self, bot, args) -> int:
        """真跑：主循环 ✓（除非 --cycles 跑满或者 Ctrl+C，不退出 ✓）"""
        _prepare(bot)                       # ⓪ 认窗 + 开主动防御装备 ✓
        bot.say("主循环开跑 ✓（Ctrl+C 停）"
                + (f"   —— 跑 {args.cycles} 轮" if args.cycles else "   —— 一直转"))
        done = 0

        def stopped() -> bool:
            """用户 2026-10-22 15:2x："**按停无法停止**" ✗ —— 统一问一次 ✓"""
            try:
                cb = getattr(bot, "should_stop", None)
                return bool(cb is not None and cb())
            except Exception:
                return False

        try:
            while True:
                # **每轮开头先看"是不是被要求停下"** ✓
                # （老的毛病：`cycle` 返回 `skipped` ✗ -> 只睡 10 秒又开一轮 ✗ -> 停不下来 ✓）
                if stopped():
                    bot.say("被要求停下 —— 收工 ✓")
                    return 0
                done += 1
                print()
                bot.say(f"════════ 第 {done} 轮 ════════")
                try:
                    outcome = self.cycle(bot, args)
                    bot.say(f"这一轮：{outcome}")
                    if outcome == "cancelled":
                        bot.say("被要求停下 —— 收工 ✓")
                        return 0
                    if outcome == "vacant":
                        # 有人占着 -> 已拉黑 -> **不睡**，立刻回 ① 选下一个站 ✓
                        bot.say("这个点有人 —— 直接换下一个站 ✓")
                    elif outcome in ("skipped", "escaped"):
                        # 睡 10 秒也要**能被打断** ✓（1 秒一醒 ✓）
                        for _ in range(10):
                            if stopped():
                                bot.say("被要求停下 —— 收工 ✓")
                                return 0
                            time.sleep(1.0)
                except KeyboardInterrupt:
                    raise
                except Exception as exc:
                    bot.alarm(f"这一轮出岔子（{type(exc).__name__}: {exc}）"
                              f"—— 睡 15 秒接着转 ✓")
                    traceback.print_exc()
                    for _ in range(15):
                        if stopped():
                            return 0
                        time.sleep(1.0)
                if args.cycles and done >= args.cycles:
                    bot.say(f"跑满 {args.cycles} 轮，收工 ✓")
                    return 0
        except KeyboardInterrupt:
            bot.say("Ctrl+C —— 收工 ✓（游戏里的状态保持原样 ✓）")
            return 0

    # ---------------- 一轮 ----------------

    def _takeoff(self, bot, args) -> tuple:
        """①~④.4：挑站 -> 跃迁 -> 等落地 -> **看这个点有没有人** ✓

        「有人」**不算这一轮失败** ✗ —— 用户口径："如果有友军就**跳去刷下一个点**" ✓，
        所以这里**当场就再挑一个站跳过去** ✓（最多 ``settings.占点换站次数`` 次 ✓）。

        .. important::
           2026-10-20 实弹踩过 ✗：这部分原来只在 ``cycle`` 里跑一次，
           而 GUI 的「跑一轮」调的就是 **单次 cycle** ✗ —— 于是"发现有人 -> 拉黑 ->
           返回 vacant"之后就**停在原地不动** ✗（用户："没有自动跃迁走" ✓）。
           现在换站放进这个循环里 ✓，点一次按钮也会连着跳几个站 ✓。

        :return: ``(target, why)`` —— ``why == "ok"`` 时 target 就是能刷的站 ✓；
                 ``vacant`` = 试了几个站都有人（已全部拉黑 ✓）；其它 = 已有结局 ✓
        """
        max_tries = max(1, int(_s(bot, "占点换站次数", 3)))
        target = None
        for attempt in range(1, max_tries + 1):
            # ---- ⓪.8 **有敌对就别跳进去** ✓（用户 2026-10-22 09:5x ✓）----
            # 放在挑站**之前** ✓：真要等，就别白扫一遍扫描器（5~10 秒 ✗）。
            gate = _hostiles_gate(bot, no_escape=getattr(args, "no_escape", False))
            if gate == "cancelled":
                return None, "cancelled"
            if gate == "escaped":
                return None, "escaped"

            # ---- ① 挑目标 ----
            target = bot.pick_anomaly()
            if target is None:
                # **是被停下来的就别当成"这轮没得刷"** ✗（否则主循环睡 10 秒又开 ✗）
                return None, ("cancelled" if _stopped(bot) else "skipped")

            # ---- ② 跃迁（+ ③ 途中复查防御 ★）----
            try:
                if not bot.warp_to_anomaly(target):
                    bot.alarm("没点到「跃迁至…」项 —— 这轮不跳，下一轮重选 ✗")
                    return target, "skipped"
            except RuntimeError as exc:
                bot.alarm(f"{exc} —— 这轮不跳 ✗")
                return target, "skipped"
            bot.ensure_modules(_defense_keys(bot), what="防御装备（途中复查 ★）")

            # ---- ④ 等落地（速度/距离判据 ✓ 见 BotClient.wait_landing ✓）----
            why = bot.wait_landing(args.travel, assume_warping=True)
            if why == "cancelled":
                return target, "cancelled"
            if why == "red":
                bot.escape(no_escape=args.no_escape)
                return target, "escaped"
            if why == "no_warp":
                bot.alarm("⚠️ 没确认跃迁（船一直没动 ✗）—— 这轮不算跳成 ✗")
                return target, "skipped"

            # ---- ④.05 **落地先关掉「信息」窗** ✓ ----
            # 用户 2026-10-22 02:3x（截图）："**这个框再跃迁后需要关掉**" ✓
            # 那扇 EVE「信息」窗双击总览行就弹 ✓（跃迁前后都可能被点出来 ✗），
            # 它挡视线/挡点击 ✓。`close_info_window` **只认标题写着「信息」的** ✓，
            # 没有这扇窗时只花 ~10ms ✓（窗框检测 ✓ 不 OCR ✓）。
            try:
                bot.close_info_window()
            except Exception as exc:
                bot.say(f"   关「信息」窗失败（{exc}）—— 接着干 ✓")

            # ---- ④.4 **落地先看「友军」窗** ✓ —— 有人 = 被占了 -> 不进入 ✓ ----
            # 用户口径（2026-10-20）：只有"有人"才判"不进入" ✓ ——
            # 刷怪窗空**不算**（那只是这站没货 ✓）；**友军窗有人**才是 ✓。
            if getattr(args, "no_friendly", False):
                return target, "ok"
            who = _occupied(bot)
            if not who:
                return target, "ok"
            near = "、".join(f"{w['距离']} {w['文本'][:14]}" for w in who[:3])
            more = f" 等 {len(who)} 条" if len(who) > 3 else ""
            bot.say(f"⛔ 这个点**有人在**（{near}{more}）—— 不进入 ✓")
            key = site_key(target)
            try:
                bot.cooldown.block(key, note="有人占点")
                left = bot.cooldown.remaining(key)
                bot.say(f"   拉黑「{key or '这个站'}」{left:.0f} 秒"
                        f"（settings.占点冷却秒数 ✓）")
            except Exception as exc:
                bot.say(f"⚠️ 拉黑失败（{exc}）—— 照样换站 ✓")
            if attempt < max_tries:
                bot.say(f"   → 换下一个站（第 {attempt + 1}/{max_tries} 次）✓")
                continue
        bot.say(f"⚠️ 连试 {max_tries} 个站都有人 ✗ —— 这轮不打了 ✓")
        return target, "vacant"

    def cycle(self, bot, args) -> str:
        """跑完整一轮 ✓ 返回结局：``done`` / ``skipped`` / ``escaped`` / ``vacant``

        ``vacant`` = 连着试了几个站都有人 ✓（都已拉黑 ✓）这轮不打了 ✓
        """
        _prepare(bot)                       # ⓪ 第一次进来就认窗 + 开防御 ✓

        # ---- ⓪.4 **上一跳没落地就别开始** ✓（用户 2026-10-22 12:3x："怎么跳到了空间站，
        #      还进入了刷怪进程" ✗ —— 跑路跳到建筑上还没落地，下一轮就开跑了 ✓）----
        _wait_not_warping(bot)
        if _stopped(bot):
            bot.say("被要求停下 —— 这一轮不开了 ✓")
            return "cancelled"

        # ---- ⓪.5 **恢复**：已经在点上打着就接着打 ✓（用户："如果正在刷怪，恢复不了" ✓）----
        # 面板重启 / 按停再按跑 之后，船还在点上、无人机还在外面、怪还在周围 ✓ ——
        # 这时候再从"选点 -> 跃迁"走一遍 = 把这一轮白扔掉 ✗（还会白跳一次 ✓）。
        resumed = 0
        if not getattr(args, "no_resume", False):
            resumed = _already_fighting(bot)
        if resumed:
            # ---- ⓪.55 **恢复也要看「友军」窗** ✓ ----
            # 用户 2026-10-22 15:0x："**怎么没有检测到友军**" ✗ ——
            # 恢复这条路原来**完全跳过**占点检查 ✗：14:55:45 就是"现场有 3 只怪 -> 接着刷"，
            # 而那一刻友军窗里正有个 58km 的 **Avery Cain 伊什塔级** ✓（14:54:18 明明读到过 ✗）——
            # 结果刚被判"有人、换站"的点，第二轮又被**恢复**回去接着刷了 ✗✗。
            if not getattr(args, "no_friendly", False):
                who = _occupied(bot)
                if who:
                    near = "、".join(f"{w['距离']} {w['文本'][:14]}" for w in who[:3])
                    bot.alarm(f"⛔ 恢复时发现这个点**有人**（{near}）—— "
                              f"**不刷了，先走** ✓")
                    try:
                        bot.escape(no_escape=getattr(args, "no_escape", False))
                    except Exception as exc:
                        bot.say(f"   跑路没成（{exc}）—— 这轮就此打住 ✓")
                    return "vacant"
            bot.say(f"🔁 **恢复**：现场已经有 {resumed} 只怪 ✓ —— "
                    f"跳过选点/跃迁，**接着刷** ✓")
            # 无人机还在外面就别再按 Shift+F 了 ✗（重复放没意义 ✓）
            try:
                st = bot.drones_status()
                if int(st.get("in_space") or 0) > 0:
                    bot.say(f"   无人机已经在太空 {st['in_space']} 架 ✓ —— 不重复放 ✓")
                else:
                    bot.launch_drones()
            except Exception:
                try:
                    bot.launch_drones()
                except Exception as exc:
                    bot.say(f"放无人机失败（{exc}）—— 继续 ✓")
        else:
            # ---- ①~④.4 挑站 -> 跃迁 -> 落地 -> 查占点（有人就**当场换站** ✓）----
            target, why = self._takeoff(bot, args)
            if why != "ok":
                return why

            # ---- ④.5 **落地第一件事：放无人机** ✓（用户：检测到落地直接释放无人机 ✓）----
            try:
                bot.launch_drones()
            except Exception as exc:
                bot.say(f"放无人机失败（{exc}）—— 继续 ✓")

        # ---- ⑤ 锁定第一只 -> 派机攻击（F ✓，Ctrl 只按一下 ✓）----
        #（放出来的无人机会打**已锁定**的那只 ✓；不锁它们就发呆 ✗）
        # fresh=True：总览会按距离重排 ✓ 缓存的**行框**可能点到另一只 ✗
        rows0: list = []
        try:
            rows0 = bot.spawn_rows(fresh=True)
            in_range, nearest, nearest_row = _in_lock_range(bot, rows0)
            if in_range:
                bot.say(f"先锁定：{in_range[0]['距离']} {in_range[0]['文本'][:20]} ✓")
                bot.lock_and_attack(in_range[0])
            elif nearest_row is not None:
                # 用户 2026-10-21："**怪在锁定范围之外需要去主动环绕怪**" ✓ ——
                # 交给 `lock_and_attack`：它先环绕最近那只 -> 等进圈 -> 再锁 ✓；
                # 逼近不成就返回 False ✓ **绝不会隔着几十公里空按 F** ✓
                bot.say(f"刷怪窗有 {len(rows0)} 只，最近 {nearest:.0f}km 在锁定距离"
                        f"（{_s(bot, '锁定距离_km', 50.0):g}km）外 ✗ "
                        f"—— **主动环绕逼近** ✓")
                bot.lock_and_attack(nearest_row)
            else:
                bot.say("刷怪窗还没怪 —— 波次来了会自动锁 ✓")
        except Exception as exc:
            bot.say(f"先锁定没成（{exc}）—— 继续 ✓")

        # ---- ⑤.5 环绕（有残骸绕残骸 ✗，没有绕第一只怪 ✓ 环绕距离用游戏默认 ✓）----
        try:
            bot.orbit_first()
        except Exception as exc:
            bot.say(f"环绕没成（{exc}）—— 继续 ✓（不影响打怪 ✓）")

        # ---- ⑥ 攻击装备 ----
        atk = list(_s(bot, "攻击装备", ()))
        if atk and not args.no_attack:
            bot.ensure_modules(atk, what="攻击装备")

        # ---- ⑦ 打（盯本地 + 复查装备 ✓）----
        def defense_off() -> list:
            want = set(_defense_keys(bot))
            return [d["key"] for d in bot.module_status()
                    if (not d["on"]) and d["key"] in want]

        def reopen() -> None:
            bot.ensure_modules(_defense_keys(bot), what="防御装备（掉了重开）")

        empty_since = 0.0
        last_engage = time.monotonic()      # ⑤ 刚锁过 ✓ -> 30 秒补锁从此刻算 ✓
        last_count = len(rows0)             # 别把第一帧当"新一波"再锁一遍 ✗

        last_drone_state = None
        idle_since = 0.0                    # 无人机**连续空闲**从哪一刻开始 ✓（短暂空闲不算 ✓）
        idle_confirmed = False              # 这一次空闲已经报过"确认"了吗 ✓（别刷屏 ✓）
        last_info = 0.0                     # 上次顺手查「信息」窗的时间 ✓（5 秒一次 ✓）
        last_orbit = 0.0
        last_target_idx = 0
        last_far = 0.0                      # 上次打"都在锁定距离外"的时间 ✓（30 秒刷一次 ✓）

        def keep_orbiting() -> None:
            """**目标死了船会停** ✗ -> 重新环绕 ✓（有残骸就绕残骸 ✓）

            用户口径（2026-10-20）："环绕怪 - 怪消失，环绕残骸" ✓ ——
            怪死掉之后环绕目标没了，船会**停下** ✗，所以要补一发 ✓。
            :meth:`BotClient.orbit_first` 自己就是"先残骸、再怪"✓，
            而且**已经在环绕时什么都不做** ✓（用户：在环绕就不做别的 ✓），
            所以这里只要判断"不在环绕"就够 ✓。
            读 HUD 走缓存 ✓（画面没变 ≈0ms ✓）；``settings.补环绕间隔秒数``（默认 3 秒 ✓）
            内不重复试 ✓（原来写死 8 秒 ✗ —— 怪死了要等 6~8 秒才补上 ✓ 用户 02:1x 嫌慢 ✓）。

            .. important::
               用户 2026-10-22 16:0x："**有怪在 80KM 内就不用主动换环绕目标**" ✓ ——
               80 km 是**无人机控制距离** ✓（之前的实测口径 ✓）：只要圈里还有怪 ✓
               无人机自己能扑上去 ✓ 没必要让船**再转个方向**去绕别人 ✗（白开一次菜单 +
               船变向 + 无人机重新找目标 ✓）。所以：**圈里有怪就不补环绕** ✓，
               ``settings.不换目标距离_km``（默认 80 ✓）。
            """
            nonlocal last_orbit
            now = time.monotonic()
            if now - last_orbit < _reorbit_gap(bot):
                return
            try:
                if bot.is_orbiting():
                    return
            except Exception:
                return
            # **80 km 内还有怪 -> 不换环绕目标** ✓（用户 16:0x ✓）
            near_km = float(_s(bot, "不换目标距离_km", 80.0))
            try:
                rows = bot.spawn_rows()          # 缓存 ✓ 0ms ✓
            except Exception:
                rows = []
            ks = [anomalies.distance_km(str(r.get("距离", ""))) for r in rows]
            ks = [k for k in ks if k is not None and k != float("inf")]
            if ks and min(ks) <= near_km:
                last_orbit = now               # 也算"刚看过" ✓ 3 秒内别再看 ✓
                return
            last_orbit = now
            bot.say("   不在环绕了（目标死了？）—— 重新环绕（残骸优先）✓")
            try:
                bot.orbit_first()
            except Exception as exc:
                bot.say(f"   重新环绕没成（{exc}）—— 接着打 ✓")

        def engage_keeper() -> None:
            """**无人机空闲就主动锁定 + 派它们打** ✓

            用户："如果无人机空闲，则需要主动锁定，然后派出无人机攻击" ✓
            + "要检测无人机是否处于攻击中" ✓ —— 现在读**真状态**（无人机窗 ✓）：
                攻击中（太空区有红色标记 ✓）-> 不打扰 ✓
                空闲（在太空但没红标 ✗）-> 锁定第一只 + 派机 ✓
                还在舱里（0 架 ✓）-> 只跟"新一波 / 30 秒"走 ✓
            识别失败也保留老兜底 ✓（新一波 / 30 秒补一发 ✓）

            2026-10-20：加上**重新环绕** ✓（怪死了要绕残骸 ✓）——
            放在最前面：即使刷怪窗空了（这一波打完了 ✓）也要先把环绕续上 ✓。

            2026-10-20（用户口径 ✓）："**中途检测到无人机空闲、且有怪存在，需要锁定、
            攻击一轮怪**" ✓ —— 就是这里的 idle 分支 ✓。补了一条：**轮着锁** ✓ ——
            老代码每次都锁 ``rows[0]`` ✗，万一那只够不着（无人机不动 = 还是空闲 ✗），
            就对着同一只空转 ✗；现在每次换下一只 ✓（绕一圈再回头 ✓）。
            """
            nonlocal last_engage, last_count, last_drone_state, last_target_idx, last_far
            nonlocal idle_since, idle_confirmed, last_info
            # **顺手看一眼有没有多出来的「信息」窗** ✓（用户 02:3x："这个框再跃迁后需要关掉" ✓）
            # 每 5 秒一次 ✓ —— 没有这扇窗时只花 ~10ms ✓（窗框检测 ✓ 不 OCR ✓）。
            # 打怪途中被误点出来也清掉 ✓（挡视线/挡点击 ✗）。
            now0 = time.monotonic()
            if now0 - last_info >= 5.0:
                last_info = now0
                try:
                    bot.close_info_window()
                except Exception:
                    pass                       # 关不掉不影响打怪 ✓
            keep_orbiting()
            try:
                rows = bot.spawn_rows()
            except Exception:
                return
            if not rows:
                last_count = 0
                idle_since = 0.0
                return
            now = time.monotonic()
            new_wave = last_count == 0
            last_count = len(rows)
            st = None
            try:
                st = bot.drones_status()
            except Exception:
                st = None
            idle_now = False
            if st is not None:
                key = (st.get("in_space"), st.get("attacking"))
                if key != last_drone_state:
                    if (st.get("attacking") and last_drone_state is not None
                            and not last_drone_state[1]):
                        bot.say("   ✅ 锁定成功：无人机打起来了（战斗中 ✓）")
                    last_drone_state = key
                    snippet = str(st.get("text", ""))[-36:]
                    bot.say(f"   无人机：太空 {st.get('in_space')} 架 / "
                             f"红 {float(st.get('red', 0.0)) * 100:.1f}% -> "
                             f"{'攻击中 ✓' if st.get('attacking') else '空闲（短暂不算 ✗ 要看连续）'}"
                             f"（窗文尾：{snippet}）")
                idle_now = int(st.get("in_space") or 0) > 0 and not st.get("attacking")
            # **短暂空闲不算空闲** ✓（用户 2026-10-22："无人机可能有短暂的空闲" ✓）——
            # 打死一只、正飞向下一只、窗刚刷新那一帧，都会有一两秒"空闲" ✓；
            # 拿这一帧就去补锁 = 白开一次右键菜单（1.5~3 s ✗）+ 菜单连败风险 ✗，
            # 还可能把正在转场的机分配乱 ✓。要**连续空闲**够
            # ``settings.无人机空闲确认秒数``（默认 3 秒 ✓）才动手 ✓。
            if idle_now:
                if not idle_since:
                    idle_since = now
                idle = (now - idle_since) >= float(_s(bot, "无人机空闲确认秒数", 3.0))
                if idle and not idle_confirmed:
                    idle_confirmed = True
                    bot.say(f"   无人机连续空闲 {now - idle_since:.1f} 秒 ✓ —— "
                            f"不是转场那一下，**补锁 + 派机** ✓")
            else:
                idle_since = 0.0
                idle_confirmed = False
                idle = False
            stale = (now - last_engage) > 30.0
            # **无人机已经在打 -> 一律不锁** ✓（用户 2026-10-22 02:4x：
            # "**检测到无人机在攻击了就不用锁定怪了**" ✓）——
            # 老逻辑只在"不是新一波"时让路 ✗（`and not new_wave` ✓），新一波照样补锁 ✗；
            # 而且 30 秒补锁也会在打着的时候插一脚 ✗ —— 无人机有活干就别去打扰 ✓
            # （多余的锁定只会让它们换目标 ✓ 反而拖慢清怪 ✓）。
            if st is not None and st.get("attacking"):
                return
            if not (new_wave or idle or stale):
                return
            if now - last_engage < 8.0:
                return                      # 别刷屏 ✓
            reason = "新一波" if new_wave else ("无人机空闲" if idle else "补锁")
            # 点击前**现场重读** ✓（总览按距离重排 ✗ 缓存的 row 框会点错 ✗）
            try:
                fresh_rows = bot.spawn_rows(fresh=True)
            except Exception:
                fresh_rows = []
            cands = fresh_rows or rows
            # **锁定距离**这道闸 ✓：锁不上的怪不锁 ✗（用户 2026-10-20，见 _in_lock_range ✓）
            in_range, nearest, nearest_row = _in_lock_range(bot, cands)
            if not in_range:
                # 用户 2026-10-21："怪在锁定范围之外需要去主动环绕怪" ✓ ——
                # 以前这里只会说"等它们靠近" ✗，而怪**根本不会自己靠近** ✗（白等一整轮 ✓）。
                # 现在：环绕最近那只 -> 进圈 -> 再锁 ✓（`lock_and_attack` 里做 ✓）。
                # 仍留 30 秒节流 ✓：逼近失败时别每 3 秒重下一次环绕命令 ✗
                if nearest_row is None or now - last_far <= 30.0:
                    return
                last_far = now
                bot.say(f"   都在锁定距离外 ✗（最近 {nearest:.0f}km > "
                        f"{_s(bot, '锁定距离_km', 50.0):g}km）—— **主动环绕逼近** ✓")
                try:
                    bot.lock_and_attack(nearest_row)     # 内含 环绕 -> 等进圈 -> 锁定 ✓
                except Exception as exc:
                    bot.say(f"   逼近/锁定没成（{exc}）—— 下一轮再试 ✓")
                last_engage = time.monotonic()
                return
            # **轮着锁** ✓：用户（2026-10-20）"无人机空闲 + 有怪 -> 锁定、攻击一轮怪" ✓ ——
            # 老代码每次都锁 ``cands[0]`` ✗：那只要是够不着（无人机不扑 = 还是空闲 ✗），
            # 就会对着同一只一直空转 ✗。现在每次换下一只 ✓（绕一圈再回头 ✓）。
            cand = in_range[last_target_idx % len(in_range)]
            last_target_idx += 1
            bot.say(f"   锁定 + 派机攻击（{reason} ✓）："
                    f"{cand['距离']} {cand['文本'][:16]}")
            try:
                bot.lock_and_attack(cand)
            except Exception as exc:
                bot.say(f"   锁定没成（{exc}）—— 下一轮换一只 ✓")
            last_engage = time.monotonic()
            # 锁完再看一眼 ✓：**还是空闲**就说明这只没派上（太远/锁没上 ✓）-> 下一轮换 ✓
            try:
                after = bot.drones_status()
            except Exception:
                after = None
            if (after is not None and int(after.get("in_space") or 0) > 0
                    and not after.get("attacking")):
                bot.say("   还是没打起来 ✗ —— 下一轮换一只试试 ✓")

        # ---- 打怪途中**不再看「友军」窗** ✓（用户 2026-10-21："后进友军不用管" ✓）----
        # （做过一版"途中每 10 秒复查 -> 有人就换点" ✗ 按用户口径**撤掉** ✓：
        #   只有**落地那一刻**有人才算被占 ✓，之后进来的不管 ✓）
        def all_done() -> bool:
            """打完的判据（**用户拍板 ✓**）：刷怪窗**连续空 15 秒** = 刷完了 ✓

            用户口径（2026-10-20）："等待怪全部刷完 —— **15s 内无怪，就跳走刷下一个点**" ✓
            （原来写死 20 秒 ✗ -> 现在读 ``settings.空窗收工秒数`` ✓）

            怪有多波次 ✗ —— 波次间隙通常短 ✓；真空满 15 秒 = 真没下文了 ✓
            「打怪秒数」还留着当最终上限 ✓

            .. warning::
               **「刷怪窗空」≠「没怪了」** ✗（2026-10-20 22:24 用户："还有怪，但是检测
               已经结束了" ✓）。实测那一刻：总览那一栏写着「没有发现任何东西」✓
               连读 1 分钟 0 行 ✓ —— 但太空里还有怪 ✓。
               原因：**EVE 总览只列过滤器内的对象** ✗（范围 / 状态 / 类型都算 ✓），
               远处的怪、或者已经不打你的怪，会被过滤掉 ✗ -> 机器人**瞎了** ✓。

               所以结案前先问一句无人机 ✓（便宜且一定准 ✓）：
               还在「战斗中」= 有活着的目标 ✗ -> **不结案** ✓，重新数 15 秒 ✓。
               （无人机回舱/空闲 + 总览空 -> 才认"刷完了" ✓）
               真正治本还是**把总览过滤放宽** ✓ —— 见 ``docs/handover.md`` §6.9 ✓。
            """
            nonlocal empty_since
            gap = float(_s(bot, "空窗收工秒数", 15.0))
            try:
                empty = bot.rat_count() == 0
            except Exception:
                return False
            now = time.monotonic()
            if empty:
                if not empty_since:
                    empty_since = now
                    bot.say(f"   刷怪窗空了（可能只是波次间隙 ✗ 先数 {gap:g} 秒 ✓）")
                elif now - empty_since >= gap:
                    # **别急着结案** ✗：无人机还在打 = 还有活怪 ✓（总览可能是过滤掉了 ✓）
                    try:
                        d = bot.drones_status()
                    except Exception:
                        d = None
                    if _drones_still_fighting(d):
                        bot.say("   ⚠️ 总览空了但**无人机还在战斗中** ✗ —— 还有怪 ✓ "
                                "不算刷完，重新数时间 ✓")
                        empty_since = now
                        return False
                    bot.say(f"   刷怪窗连续空 {gap:g} 秒 ✓ —— 当刷完了 ✓")
                    bot.say("   （若太空里其实还有怪 ✗：总览过滤把远处的怪挡掉了 ✓ "
                            "-> 把「刷怪」总览范围改成「全部」✓）")
                    return True
            else:
                empty_since = 0.0
            return False

        # 每 3 秒问一次"打完了吗" ✓（默认 6 秒会让 15 秒空窗量化到 ~21 秒 ✗）；
        # 5 秒后才许判结束 ✓（刚进这里时窗口可能还没刷出来 ✗）——
        # 就算误判了也会被"有怪就清零"救回来 ✓（``all_done`` 里 else 分支 ✓）
        #
        # **周期性复查** ✓（用户 2026-10-20："周期性检测不就行了" ✓）：
        # 空满 15 秒只是"看着像打完了" ✓ —— 总览里的怪会**时有时无** ✗
        # （跑到过滤器范围外就消失 ✓），一次性判据必然误杀 ✓。
        # 所以"当刷完了"之后**先别走** ✗：隔一会儿**现场重读**（``fresh=True`` ✓ 不吃缓存 ✗）
        # + 问一句无人机（还在"战斗中" = 有活怪 ✓）；有就**接着打** ✓。
        # 复查次数 = ``settings.收工复查次数`` ✓（0 = 老行为：空满就走 ✓）。

        def still_fighting() -> bool:
            """现场重读：**还有没有怪** ✓（不吃缓存 ✗ + 无人机交叉确认 ✓）"""
            try:
                if bot.spawn_rows(fresh=True):
                    return True
            except Exception as exc:
                bot.say(f"   （重读刷怪窗失败：{exc} —— 当没读到 ✓）")
            try:
                return _drones_still_fighting(bot.drones_status())
            except Exception:
                return False

        max_rechecks = int(_s(bot, "收工复查次数", 2))
        rechecks = 0
        while True:
            why = bot.watch(args.farm, what="打怪", mod_check=defense_off,
                            on_mod_off=reopen, stop_when=all_done, tick=engage_keeper,
                            stop_after=5.0, stop_interval=3.0)
            if why != "done" or rechecks >= max_rechecks:
                break
            rechecks += 1
            bot.say(f"   收工前复查 {rechecks}/{max_rechecks}：现场重读一遍 ✓")
            empty_since = 0.0            # 让下一轮重新数满 15 秒 ✓（也算复查间隔 ✓）
            if still_fighting():
                bot.say("   还有怪 ✗ —— **接着打** ✓（刚才那是总览过滤掉了 ✓）")
                continue
            bot.say("   还是没有 ✓")
        if why == "cancelled":
            return "cancelled"
        if why == "red":
            bot.escape(no_escape=args.no_escape)
            return "escaped"

        # ---- ⑧ 收无人机 ----
        bot.recall_drones()
        return "done"
