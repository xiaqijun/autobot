"""拟人化操作模型。

目标不是"准"，而是"像人"：

鼠标
  · **轨迹弯曲**：人手不会走直线，用随机控制点的三次贝塞尔曲线
  · **速度曲线**：最小抖动（minimum-jerk）剖面 —— 慢起、中段快、慢收
  · **末端抖动**：叠加微小随机偏移，模拟手部震颤
  · **过冲回修**：有一定概率冲过目标再修正，这是人手最典型的特征
  · **反应时间**：起手前有随机停顿

键盘
  · **按键时长随机**（用 MODE_MANUAL 完全控制按下/弹起时机）
  · **击键间隔不等**：常见组合快、生僻组合慢，偶尔长停顿（像在思考）
  · **Shift 重叠**：先按 Shift，字母弹起后才松开 Shift（和人手一样）
  · **偶发纠错**：可选的打错-发现-退格重打

关于精度的说明：本设备只能相对移动，且系统对位移有非线性放大，
所以拟人轨迹是**开环**的，终点会有偏差；需要落点精确请再叠加闭环微调
（:func:`human_move_to` 已经这么做了，但容差取得比较宽松）。
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace

from .jdkey import JDKeyDevice, Mode, Modifier, MouseButton
from .jdkey import release_all as _release_all

__all__ = [
    "HumanProfile",
    "plan_move",
    "human_move",
    "human_move_to",
    "human_click",
    "human_pause",
    "human_key",
    "human_scroll",
    "human_type",
]


@dataclass
class HumanProfile:
    """拟人化参数（可整体调，也可单项覆写）。"""

    speed: float = 1.0
    """总体速度倍率。>1 更快，<1 更慢。"""

    path_curvature: float = 0.12
    """轨迹弯曲程度，相对移动距离的比例。0 = 直线，0.2 = 明显弧线。"""

    tremor: float = 0.4
    """末端抖动幅度（像素标准差的近似值）。"""

    interval_jitter: float = 0.35
    """报文间隔的随机抖动比例。"""

    overshoot_prob: float = 0.3
    """过冲概率。人手经常冲过目标再拉回来。"""

    overshoot_ratio: tuple[float, float] = (0.02, 0.08)
    """过冲比例范围（相对剩余距离）。"""

    reaction: tuple[float, float] = (0.08, 0.28)
    """起手反应时间范围（秒）。"""

    key_hold: tuple[float, float] = (0.035, 0.11)
    """单键按下时长范围（秒）。"""

    key_gap: tuple[float, float] = (0.045, 0.16)
    """相邻击键的间隔范围（秒）。"""

    think_prob: float = 0.08
    """击键间出现"停顿思考"的概率。"""

    think_pause: tuple[float, float] = (0.4, 1.4)
    """停顿的时长范围（秒）。"""

    typo_prob: float = 0.0
    """打错字并纠正的概率。默认关闭（会产生真实但不必要的误输入）。"""


_DEFAULT = HumanProfile()


# --------------------------------------------------------------------------
# 鼠标轨迹
# --------------------------------------------------------------------------


def _bezier(p0, p1, p2, p3, t: float) -> tuple[float, float]:
    mt = 1.0 - t
    a = mt * mt * mt
    b = 3 * mt * mt * t
    c = 3 * mt * t * t
    d = t * t * t
    return (
        a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
        a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1],
    )


def _min_jerk(t: float) -> float:
    """最小抖动时间剖面：首尾速度为 0，中段最快。"""
    return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))


def plan_move(
    dx: int,
    dy: int,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> list[tuple[int, int, float]]:
    """把一次相对位移规划成拟人轨迹。

    返回 ``[(step_dx, step_dy, interval_seconds), ...]``，可直接逐条发给设备。
    """
    p = profile or _DEFAULT
    rng = rng or random.Random()

    dist = math.hypot(dx, dy)
    if dist < 1.0:
        return []

    # **快到位时要收手。** 距离越短，轨迹越该干净：

    #   * 步数按距离收敛 —— 2px 的微调不该还走 6 步，那是在目标边上画圈
    #   * 手抖按距离打折 —— "手不稳"是**长距离**才需要的观感；短距离上
    #     同等的噪声会变成明显的抖动（实测反馈："接近目标时就不用太晃动"）
    steps = max(6, min(140, int(dist / 11) + 4))
    if dist < 24:
        steps = max(2, min(6, int(dist / 4) + 2))
    tremor = p.tremor * min(1.0, dist / 48.0)
    # 单步不能超过 int8；留出余量给曲线峰值和抖动
    while steps < 400 and max(abs(dx), abs(dy)) / steps > 55:
        steps += 8

    interval = 0.011 / max(0.05, p.speed)

    # 贝塞尔控制点：位于起终点连线的 1/3、2/3 处，再沿法向随机偏移形成弧线。
    #
    # 两个要点：
    #   1. 同一点的两个坐标必须用**同一个**比例系数，否则控制点会脱离连线，
    #      即使 path_curvature=0 也画不出直线（曾经的 bug）。
    #   2. 弧高取"带下限的随机值"，保证人手那种"必然有弧度"的特征，
    #      否则偶尔会抽到近乎直线的路径。
    length = dist
    nx, ny = -dy / length, dx / length
    side = rng.choice((-1.0, 1.0))
    bow = side * rng.uniform(0.35, 1.0) * p.path_curvature * length
    p0 = (0.0, 0.0)
    p3 = (float(dx), float(dy))
    u1 = rng.uniform(0.22, 0.38)
    u2 = rng.uniform(0.62, 0.78)
    v1 = rng.uniform(0.6, 1.0)
    v2 = rng.uniform(0.6, 1.0)
    p1 = (dx * u1 + nx * bow * v1, dy * u1 + ny * bow * v1)
    p2 = (dx * u2 + nx * bow * v2, dy * u2 + ny * bow * v2)

    # 采样轮廓
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / steps
        pts.append(_bezier(p0, p1, p2, p3, _min_jerk(t)))

    out: list[tuple[int, int, float]] = []
    carry_x = carry_y = 0.0
    for i in range(1, steps + 1):
        sdx = pts[i][0] - pts[i - 1][0]
        sdy = pts[i][1] - pts[i - 1][1]
        if tremor > 0:
            sdx += rng.gauss(0.0, tremor)
            sdy += rng.gauss(0.0, tremor)
        # 把上一步的取整残差结转过来，避免逐步取整导致轨迹整体漂移
        isx = round(sdx + carry_x)
        isy = round(sdy + carry_y)
        if isx == 0 and isy == 0:
            carry_x, carry_y = sdx + carry_x, sdy + carry_y
            continue  # 零位移报文没意义，累计到下一步
        isx = max(-127, min(127, isx))
        isy = max(-127, min(127, isy))
        carry_x = (sdx + carry_x) - isx
        carry_y = (sdy + carry_y) - isy
        jitter = 1.0 + rng.uniform(-p.interval_jitter, p.interval_jitter)
        out.append((isx, isy, interval * jitter))
    return out


def human_move(
    km: JDKeyDevice,
    dx: int,
    dy: int,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
    reaction: bool = True,
) -> None:
    """以拟人轨迹做一次相对移动（开环，终点会有偏差）。

    :param reaction: 起手要不要停顿"想一想"。**微调时关掉** ——
        贴到目标前的最后一小段再停一下，看起来像卡住。
    """
    rng = rng or random.Random()
    p = profile or _DEFAULT
    if reaction:
        time.sleep(rng.uniform(*p.reaction))
    for sdx, sdy, gap in plan_move(dx, dy, p, rng):
        km.mouse(0, sdx, sdy)
        time.sleep(max(0.0, gap - 0.001))  # 减去报文本身的 ~1ms 开销


OVERSHOOT_MIN = 60.0
"""误差小于它**不做过冲**（像素）。

过冲是**动量**的体现：手甩出去才冲过头。几十像素内挪一下还冲，那不是人味，
是抖 —— 而且冲完还得回来，白多一次微调。
"""

OVERSHOOT_FULL = 320.0
"""误差大于它按**全额概率**做过冲（像素）。中间线性过渡。"""


def _overshoot_chance(err: float, p: HumanProfile) -> float:
    """过冲概率 —— **随距离上升**，短距离直接为 0。

    :param err: 当前离目标还差多少像素（Chebyshev 距离，和调用方一致）。

    实测反馈："看距离来进行过冲"。原来只判断"离得还远不远"（``err > tolerance*2``），
    于是 12px 的微调也有 30% 概率"冲一下" —— 冲过去不到 1px 再拉回来，
    观感纯是抖。现在：60px 以内不冲，320px 以上按全额概率，中间线性过渡。
    幅度本来就是**比例**（``overshoot_ratio`` = 2%~8%），所以距离越远冲得越远 ✓。
    """
    if err <= OVERSHOOT_MIN:
        return 0.0
    t = min(1.0, (err - OVERSHOOT_MIN) / (OVERSHOOT_FULL - OVERSHOOT_MIN))
    return p.overshoot_prob * t


def human_move_to(
    km: JDKeyDevice,
    x: int,
    y: int,
    *,
    tolerance: int = 12,
    max_attempts: int = 6,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> int:
    """拟人地移动到绝对坐标，返回最终误差（像素）。

    先走一段拟人弧线，再用几段**短的**拟人微调收尾 —— 真人也是这样
    "大致到位再小幅修正"的，所以微调本身也是拟人的。
    """
    from . import cursor as _cursor

    p = profile or _DEFAULT
    rng = rng or random.Random()

    cx, cy = _cursor.position()
    # **快到位时收手。** 最后一小段用"稳手"参数：弧线几乎归零、手抖打折、
    # 不做过冲、也不再起手停顿 —— 真人贴到目标时就是一下稳稳靠上去的，
    # 不会在目标边上还画弧、还抖、还停一下（实测反馈："接近目标时就不用
    # 太晃动鼠标速度"）。
    settle = replace(p, path_curvature=p.path_curvature * 0.25,
                     tremor=p.tremor * 0.25, overshoot_prob=0.0)
    for _ in range(max_attempts):
        ex, ey = x - cx, y - cy
        err = max(abs(ex), abs(ey))
        if err <= tolerance:
            return err
        closing = err <= tolerance * 3
        prof = settle if closing else p
        # 过冲：有意冲过去一点，再回来。**概率与幅度都看距离** —— 见
        # :func:`_overshoot_chance`：60px 以内不冲，越远越可能冲、也冲得越远。
        if not closing and rng.random() < _overshoot_chance(err, p):
            k = 1.0 + rng.uniform(*p.overshoot_ratio)
            human_move(km, round(ex * k), round(ey * k), profile=prof, rng=rng)
        else:
            human_move(km, ex, ey, profile=prof, rng=rng,
                       reaction=not closing)
        time.sleep(rng.uniform(0.03, 0.09))
        cx, cy = _cursor.position()
    return max(abs(cx - x), abs(cy - y))


def human_click(
    km: JDKeyDevice,
    button: MouseButton = MouseButton.LEFT,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> None:
    """拟人点击：按下前有停顿、按住时长随机、松开后可能有微动。"""
    p = profile or _DEFAULT
    rng = rng or random.Random()
    time.sleep(rng.uniform(0.04, 0.18))          # 定位后到点击之间的停顿
    km.mouse(button)
    time.sleep(rng.uniform(0.05, 0.13))          # 按住时长
    km.mouse(0)
    if rng.random() < 0.25:                      # 偶尔松手后带一点尾动
        human_move(km, rng.randint(-6, 6), rng.randint(-4, 4), profile=p, rng=rng)


def human_pause(
    rng: random.Random | None = None,
    span: tuple[float, float] = (0.3, 1.8),
) -> None:
    """动作之间的随机停顿。"""
    rng = rng or random.Random()
    time.sleep(rng.uniform(*span))


def human_scroll(
    km: JDKeyDevice,
    notches: int,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> None:
    """拟人地滚轮滚 ``notches`` 格（**正 = 向上，负 = 向下**）。

    真人是"拨一下、停一停、再拨一下"，不是一口气滚 14 格::

        km.scroll(-14)                      # ❌ 游戏里一秒钟滚 14 格，一眼机器
        human_scroll(km, -14)               # ✅ 拆成 1~3 格的小段，段间随机停顿

    总量照给（段落是固定的），只是**拆开 + 加停顿**，所以滚动到的位置不变。
    """
    if notches == 0:
        return
    p = profile or _DEFAULT
    rng = rng or random.Random()
    sign = 1 if notches > 0 else -1
    remaining = abs(int(notches))
    time.sleep(rng.uniform(*p.reaction))
    while remaining:
        chunk = min(remaining, rng.choice((1, 1, 2, 2, 3)))
        km.scroll(sign * chunk)
        remaining -= chunk
        if remaining:
            time.sleep(rng.uniform(0.07, 0.24) / max(0.05, p.speed))


def human_key(
    km: JDKeyDevice,
    key: int | str,
    modifiers: int | Modifier | Iterable[int | Modifier] = 0,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> None:
    """拟人地按一次组合键（例如 ``Ctrl`` + ``C``）。

    和 :meth:`jdkey.JDKeyDevice.hotkey` 的区别::

        km.hotkey("c", modifiers=LCTRL)     # ❌ AUTO_10MS：10ms 内按下弹起，
                                            #    而且修饰键和主键**同时**松开
        human_key(km, "c", LCTRL)           # ✅ 按住时长随机，修饰键**包住**主键

    真人打字时修饰键总是"包住"主键的：修饰键先按下 -> 主键按下 -> 主键弹起 ->
    修饰键**稍晚**松开。固定 10ms 那种时序一眼就是机器。
    """
    from .jdkey import KEYS

    p = profile or _DEFAULT
    rng = rng or random.Random()
    if isinstance(key, str):
        name = key.lower()
        if name not in KEYS:
            raise ValueError(f"未知键名 {key!r}")
        usage = KEYS[name]
    else:
        usage = int(key)

    mask = 0
    if isinstance(modifiers, (Modifier, int)):
        mask = int(modifiers)
    else:
        for m in modifiers:
            mask |= int(m)

    hold = rng.uniform(*p.key_hold)
    time.sleep(rng.uniform(*p.reaction))
    try:
        km.keyboard(Mode.MANUAL, mask, [usage])
        time.sleep(hold)
        if mask:
            km.keyboard(Mode.MANUAL, mask, [])      # 主键先弹，修饰键还按着
            time.sleep(hold * rng.uniform(0.35, 0.75))
    finally:
        # **不管出没出岔子，最后都必须松修饰键** ✗✗
        #（实测血案：中途一断，Ctrl 就卡在"按住"状态 ✗ ——
        #  之后所有点击都变成 Ctrl+点击，全乱 ✗。宁可多松一次，绝不卡住 ✓）
        # 2026-10-20：用户反馈"alt 好像没松开" ✓ —— 一遍报文会**偶发丢包** ✗，
        # 所以这里**连发两遍** ✓（见 :func:`autobot.jdkey.release_all` ✓）
        _release_all(km, rounds=2)


# --------------------------------------------------------------------------
# 键盘
# --------------------------------------------------------------------------


def _tap(
    km: JDKeyDevice,
    usage: int,
    modifiers: int,
    hold: float,
    rng: random.Random,
) -> None:
    """按一次键并弹起。

    带修饰键时模拟人手的顺序：修饰键先按下 → 主键按下 → 主键弹起 →
    修饰键稍晚松开（真实打字时 Shift 总是"包住"字母键）。

    .. important::
       最后那发"全松"在 ``finally`` 里 ✗ —— 中途炸了也不能把修饰键卡住 ✓
       （实测血案：Ctrl 卡住后所有点击都变 Ctrl+点击 ✗）。
    """
    try:
        km.keyboard(Mode.MANUAL, modifiers, [usage])
        time.sleep(hold)
        if modifiers:
            km.keyboard(Mode.MANUAL, modifiers, [])
            time.sleep(hold * rng.uniform(0.35, 0.75))
    finally:
        _release_all(km, rounds=2)          # 同上：**发两遍** ✓ 丢一个包也不卡 ✓


def human_type(
    km: JDKeyDevice,
    text: str,
    *,
    profile: HumanProfile | None = None,
    rng: random.Random | None = None,
) -> None:
    """拟人地输入一段可见 ASCII 文本。

    非 ASCII 字符会被跳过（HID 键盘无法直接输入，需要配合剪贴板）。
    """
    from .jdkey import KEYS, _char_to_key

    p = profile or _DEFAULT
    rng = rng or random.Random()
    time.sleep(rng.uniform(*p.reaction))

    for ch in text:
        usage, mods = _char_to_key(ch)
        if usage is None:
            continue

        # 偶发打错：敲一个相邻键，停顿发现，退格，再重打
        if p.typo_prob > 0 and rng.random() < p.typo_prob:
            wrong = usage + rng.choice((-1, 1))
            if KEYS["a"] <= wrong <= KEYS["slash"]:
                _tap(km, wrong, mods, rng.uniform(*p.key_hold), rng)
                time.sleep(rng.uniform(0.15, 0.45))
                _tap(km, KEYS["backspace"], 0, rng.uniform(*p.key_hold), rng)
                time.sleep(rng.uniform(0.05, 0.15))

        _tap(km, usage, mods, rng.uniform(*p.key_hold), rng)

        gap = rng.uniform(*p.key_gap)
        if rng.random() < p.think_prob:
            gap += rng.uniform(*p.think_pause)
        time.sleep(gap / max(0.05, p.speed))
