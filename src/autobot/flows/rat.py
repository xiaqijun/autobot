"""刷怪流程（废弃古斯塔斯老巢）—— 一轮：读名单 -> 跃迁 -> 放机 -> 打 -> 收机 ✓

从 ``scripts/farm_loop.py`` 搬进来的 ✓（那边现在只剩转发壳子 ✓）。

一轮（cycle）是什么
-------------------
    ① 读扫描器（OCR ✓ 不动键鼠）-> 挑**最近的废弃古斯塔斯老巢**
    ② 点那一行 -> 右键 -> 跃迁至 0 m 内
    ③ 途中：开防御装备 ★（**先看状态**，已开的不按 ✓）
    ④ 等落地（最多 --travel 秒 ✓ 判据：状态「跃迁中」-> **<50km 一类距离字** ✓ / 速度归零 ✓）—— 期间每 1 秒盯本地（红名 -> 应急 ✓）
    ⑤ 放无人机（Shift+F）
    ⑥ 攻击装备（``settings.攻击装备`` 填了才开 ✓）
    ⑦ 打（--farm 秒）—— 每 1 秒盯本地、每 60 秒复查防御 ✓
    ⑧ 收无人机（Shift+R）-> 回 ①

每一步失败了怎么办（可持续的关键）
----------------------------------
    读名单失败 / 没有目标   -> 重扫 / 等一会再读 ✓ 不退出 ✓（``bot.pick_anomaly`` ✓）
    没点到「跃迁至 0 m 内」 -> 报警 + 这轮不跳，下一轮重选 ✓
    防御装备掉了           -> 报警 + 自动重开 ✓
    本地出现红名           -> 应急：收无人机 + 跑路 ✓
    任何异常               -> 打印 + 睡 15 秒 + 接着转 ✓（不整个崩掉 ✓）
"""

from __future__ import annotations

import time
import traceback

from .base import Flow


def _s(bot, attr: str, default):
    """settings 里读一个值（缺了就用默认 ✓）"""
    return getattr(bot.settings, attr, default)


def _defense_keys(bot) -> list:
    return [k for k in _s(bot, "防御装备", ("alt+f1", "alt+f2")) if k]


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
                        help="打多少秒（默认 settings.打怪秒数 ✓）")
        ap.add_argument("--no-escape", action="store_true",
                        help="红名只收无人机 + 报警，**不跑路**")
        ap.add_argument("--no-attack", action="store_true",
                        help="不开攻击装备（临时关掉 ✓）")

    def fill_defaults(self, bot, args) -> None:
        if args.travel is None:
            args.travel = float(_s(bot, "跃迁等待秒数", 45.0))
        if args.farm is None:
            args.farm = float(_s(bot, "打怪秒数", 300.0))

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
        bot.say(f"演练：放无人机（{_s(bot, '放无人机', 'shift+f')}）")
        atk = list(_s(bot, "攻击装备", ()))
        if atk and not args.no_attack:
            bot.say(f"演练：开攻击装备 {atk}")
        bot.say(f"演练：打 {args.farm:g} 秒（每 {_s(bot, '装备复查秒数', 60.0):g} 秒"
                f"复查防御 ✓）")
        bot.say(f"演练：收无人机（{_s(bot, '收无人机', 'shift+r')}）")
        bot.say("演练到此为止 ✓ —— 上面这些真做会**真的按下去** ✓ 确认无误再加 --yes")
        return 0

    # ---------------- 真跑 ----------------

    def run(self, bot, args) -> int:
        """真跑：主循环 ✓（除非 --cycles 跑满或者 Ctrl+C，不退出 ✓）"""
        bot.say("主循环开跑 ✓（Ctrl+C 停）"
                + (f"   —— 跑 {args.cycles} 轮" if args.cycles else "   —— 一直转"))
        done = 0
        try:
            while True:
                done += 1
                print()
                bot.say(f"════════ 第 {done} 轮 ════════")
                try:
                    outcome = self.cycle(bot, args)
                    bot.say(f"这一轮：{outcome}")
                    if outcome == "cancelled":
                        bot.say("被要求停下 —— 收工 ✓")
                        return 0
                    if outcome in ("skipped", "escaped"):
                        time.sleep(10.0)
                except KeyboardInterrupt:
                    raise
                except Exception as exc:
                    bot.alarm(f"这一轮出岔子（{type(exc).__name__}: {exc}）"
                              f"—— 睡 15 秒接着转 ✓")
                    traceback.print_exc()
                    time.sleep(15.0)
                if args.cycles and done >= args.cycles:
                    bot.say(f"跑满 {args.cycles} 轮，收工 ✓")
                    return 0
        except KeyboardInterrupt:
            bot.say("Ctrl+C —— 收工 ✓（游戏里的状态保持原样 ✓）")
            return 0

    # ---------------- 一轮 ----------------

    def cycle(self, bot, args) -> str:
        """跑完整一轮 ✓ 返回结局：``done`` / ``skipped`` / ``escaped``"""
        # ---- ① 挑目标 ----
        target = bot.pick_anomaly()
        if target is None:
            return "skipped"

        # ---- ② 跃迁（+ ③ 途中开防御 ★）----
        try:
            if not bot.warp_to_anomaly(target):
                bot.alarm("没点到「跃迁至…」项 —— 这轮不跳，下一轮重选 ✗")
                return "skipped"
        except RuntimeError as exc:
            bot.alarm(f"{exc} —— 这轮不跳 ✗")
            return "skipped"
        bot.ensure_modules(_defense_keys(bot), what="防御装备（跃迁途中提前开 ★）")

        # ---- ④ 等落地（速度/距离判据 ✓ 见 BotClient.wait_landing ✓）----
        why = bot.wait_landing(args.travel, assume_warping=True)
        if why == "cancelled":
            return "cancelled"
        if why == "red":
            bot.escape(no_escape=args.no_escape)
            return "escaped"
        if why == "no_warp":
            bot.alarm("⚠️ 没确认跃迁（船一直没动 ✗）—— 这轮不算跳成 ✗")
            return "skipped"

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
            if rows0:
                bot.say(f"先锁定：{rows0[0]['距离']} {rows0[0]['文本'][:20]} ✓")
                bot.lock_and_attack(rows0[0])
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

        def engage_keeper() -> None:
            """**无人机空闲就主动锁定 + 派它们打** ✓

            用户："如果无人机空闲，则需要主动锁定，然后派出无人机攻击" ✓
            + "要检测无人机是否处于攻击中" ✓ —— 现在读**真状态**（无人机窗 ✓）：
                攻击中（太空区有红色标记 ✓）-> 不打扰 ✓
                空闲（在太空但没红标 ✗）-> 锁定第一只 + 派机 ✓
                还在舱里（0 架 ✓）-> 只跟"新一波 / 30 秒"走 ✓
            识别失败也保留老兜底 ✓（新一波 / 30 秒补一发 ✓）
            """
            nonlocal last_engage, last_count, last_drone_state
            try:
                rows = bot.spawn_rows()
            except Exception:
                return
            if not rows:
                last_count = 0
                return
            now = time.monotonic()
            new_wave = last_count == 0
            last_count = len(rows)
            st = None
            try:
                st = bot.drones_status()
            except Exception:
                st = None
            idle = False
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
                            f"{'攻击中 ✓' if st.get('attacking') else '空闲 ✗'}"
                            f"（窗文尾：{snippet}）")
                idle = int(st.get("in_space") or 0) > 0 and not st.get("attacking")
            stale = (now - last_engage) > 30.0
            if st is not None and st.get("attacking") and not new_wave:
                return                      # 正在打 —— 不打扰 ✓
            if not (new_wave or idle or stale):
                return
            if now - last_engage < 8.0:
                return                      # 别刷屏 ✓
            reason = "新一波" if new_wave else ("无人机空闲" if idle else "补锁")
            bot.say(f"   锁定第一只怪 + 派机攻击（{reason} ✓）")
            # 点击前**现场重读** ✓（总览按距离重排 ✗ 缓存的 row 框会点错 ✗）
            try:
                fresh_rows = bot.spawn_rows(fresh=True)
            except Exception:
                fresh_rows = []
            bot.lock_and_attack((fresh_rows or rows)[0])
            last_engage = time.monotonic()

        def all_done() -> bool:
            """打完的判据（**用户拍板 ✓**）：**刷怪窗连续空 20 秒** = 刷完了 ✓

            怪有多波次 ✗ —— 波次间隙通常短 ✓；真空满 20 秒 = 真没下文了 ✓
            （要调这个秒数，就在这里改 ✗。「打怪秒数」还留着当最终上限 ✓）
            """
            nonlocal empty_since
            try:
                empty = bot.rat_count() == 0
            except Exception:
                return False
            now = time.monotonic()
            if empty:
                if not empty_since:
                    empty_since = now
                    bot.say("   刷怪窗空了（可能只是波次间隙 ✗ 先数 20 秒 ✓）")
                elif now - empty_since >= 20.0:
                    bot.say("   刷怪窗连续空 20 秒 ✓ —— 当刷完了 ✓")
                    return True
            else:
                empty_since = 0.0
            return False

        why = bot.watch(args.farm, what="打怪", mod_check=defense_off,
                        on_mod_off=reopen, stop_when=all_done, tick=engage_keeper)
        if why == "cancelled":
            return "cancelled"
        if why == "red":
            bot.escape(no_escape=args.no_escape)
            return "escaped"

        # ---- ⑧ 收无人机 ----
        bot.recall_drones()
        return "done"
