"""autobot 命令行工具。

    uv run autobot info                      查看设备接口
    uv run autobot key a                     按一次 a
    uv run autobot key a --shift             按 Shift+A
    uv run autobot text "Hello world"        输入一段文本
    uv run autobot hotkey ctrl shift esc     同按多个键
    uv run autobot hold w --seconds 1.5      按住 w 1.5 秒
    uv run autobot move 50 -20               相对移动鼠标
    uv run autobot click                     左键单击
    uv run autobot click right --count 2     右键双击
    uv run autobot press left                按住左键不放
    uv run autobot release                   松开所有鼠标键
"""

from __future__ import annotations

import argparse
import sys
import time

from .jdkey import (
    KEYS,
    PID,
    VID,
    DeviceNotFound,
    JDKeyDevice,
    JDKeyError,
    Mode,
    Modifier,
    MouseButton,
    release_all,
)

MOD_ALIASES: dict[str, Modifier] = {
    "ctrl": Modifier.LCTRL,
    "shift": Modifier.LSHIFT,
    "alt": Modifier.LALT,
    "win": Modifier.LGUI,
    "rctrl": Modifier.RCTRL,
    "rshift": Modifier.RSHIFT,
    "ralt": Modifier.RALT,
    "rwin": Modifier.RGUI,
}

MODE_ALIASES: dict[str, Mode] = {
    "auto10": Mode.AUTO_10MS,
    "fast": Mode.AUTO_10MS,
    "auto100": Mode.AUTO_100MS,
    "normal": Mode.AUTO_100MS,
    "human": Mode.HUMAN,
    "manual": Mode.MANUAL,
}

BUTTONS = {
    "left": MouseButton.LEFT,
    "right": MouseButton.RIGHT,
    "middle": MouseButton.MIDDLE,
}


def _mods(names: list[str]) -> int:
    m = 0
    for n in names:
        key = n.lower()
        if key not in MOD_ALIASES:
            raise JDKeyError(f"未知修饰键 {n!r}；可用: {', '.join(MOD_ALIASES)}")
        m |= int(MOD_ALIASES[key])
    return m


def _mode(name: str) -> Mode:
    if name not in MODE_ALIASES:
        raise JDKeyError(f"未知模式 {name!r}；可用: {', '.join(MODE_ALIASES)}")
    return MODE_ALIASES[name]


def cmd_info(_args: argparse.Namespace) -> int:
    ifaces = JDKeyDevice.enumerate()
    if not ifaces:
        print(f"未找到设备 VID=0x{VID:04X} PID=0x{PID:04X}")
        return 1
    print(f"找到 {len(ifaces)} 个 HID 接口（VID=0x{VID:04X} PID=0x{PID:04X}）:\n")
    control = None
    for i, d in enumerate(ifaces):
        up, u = d["usage_page"], d["usage"]
        is_control = up == 0xFFA0 and u == 0x00A2
        if is_control:
            control = d
        mark = "  <== 控制通道" if is_control else ""
        print(f"[{i}] 接口{d['interface_number']} "
              f"usage_page=0x{up:04X} usage=0x{u:04X}{mark}")
        print(f"    厂商={d['manufacturer_string']!r} 产品={d['product_string']!r}")
        print(f"    {d['path']!r}")
    print(f"\n键名示例: {', '.join(sorted(KEYS)[:12])} …（共 {len(KEYS)} 个）")
    return 0 if control else 2


def cmd_key(args: argparse.Namespace) -> int:
    with JDKeyDevice() as km:
        if args.hold is not None:
            km.key_down(args.name, _mods(args.mod))
            time.sleep(args.hold)
            km.key_up()
        else:
            km.keyboard(_mode(args.mode), _mods(args.mod), [args.name])
    return 0


def cmd_hotkey(args: argparse.Namespace) -> int:
    with JDKeyDevice() as km:
        km.keyboard(_mode(args.mode), 0, args.names)
    return 0


def cmd_hold(args: argparse.Namespace) -> int:
    with JDKeyDevice() as km:
        km.key_down(args.name, _mods(args.mod))
        try:
            time.sleep(args.seconds)
        finally:
            km.key_up()
    return 0


def cmd_text(args: argparse.Namespace) -> int:
    with JDKeyDevice() as km:
        if args.human:
            km.type_human(args.text)
        else:
            km.type_text(args.text, interval=args.interval)
    return 0


def cmd_move(args: argparse.Namespace) -> int:
    with JDKeyDevice() as km:
        for _ in range(args.repeat):
            if args.human:
                km.move_human(args.dx, args.dy)
            else:
                km.move(args.dx, args.dy, step_delay=args.step_delay)
    return 0


def cmd_moveto(args: argparse.Namespace) -> int:
    from . import cursor

    with JDKeyDevice() as km:
        before = cursor.position()
        if args.human:
            err = km.move_to_human(args.x, args.y, tolerance=max(2, args.tolerance))
            after = cursor.position()
            print(f"{before} -> {after}  目标 ({args.x}, {args.y})  拟人轨迹，误差 {err}px")
            return 0
        steps = km.move_to(args.x, args.y, tolerance=args.tolerance)
        after = cursor.position()
    print(f"{before} -> {after}  目标 ({args.x}, {args.y})  用了 {steps} 步")
    if abs(after[0] - args.x) > args.tolerance or abs(after[1] - args.y) > args.tolerance:
        print("未能收敛到目标（可能被屏幕边缘钳位）", file=sys.stderr)
        return 3
    return 0


def cmd_click(args: argparse.Namespace) -> int:
    btn = BUTTONS[args.button]
    with JDKeyDevice() as km:
        for _ in range(args.count):
            if args.human:
                km.click_human(btn)
            else:
                km.click(btn, hold=args.hold)
            if args.interval:
                time.sleep(args.interval)
    return 0


def cmd_press(args: argparse.Namespace) -> int:
    with JDKeyDevice() as km:
        km.button_down(BUTTONS[args.button])
    return 0


def cmd_release(_args: argparse.Namespace) -> int:
    """应急：**全松** ✓ —— 多打几遍 ✓（这设备会丢"松开"包 ✗，见 release_all ✓）

    两路都松 ✓：
        * HID（``release_all`` ✓）—— 我们自己发的键 ✓
        * 系统层（``release_os_modifiers`` ✓）—— ALT/CTRL/SHIFT/WIN ✓
          （HID 管不着系统层 ✓；2026-10-20 的"alt 卡住"就出在系统层 ✗）
    """
    from .window import release_os_modifiers

    with JDKeyDevice() as km:
        release_all(km, rounds=4)
    release_os_modifiers()
    print("全松已发（键盘修饰键 + 鼠标键，连发 4 遍；系统层修饰键也补了一发）")
    return 0


def cmd_switch(args: argparse.Namespace) -> int:
    """把 EVE 客户端切到前台 ✓（切屏热键的手动版 ✓）"""
    from . import window as _w

    ok = _w.activate_client(character=getattr(args, "character", None))
    if ok:
        print("切屏：游戏已经到前台了 ✓")
        return 0
    print(f"切屏：没拿到前台 ✗（最后一步：{_w._LAST_FOCUS_STEP}）—— "
          f"是不是最小化了 / 被别的程序占着？")
    return 1


def cmd_switchkey(args: argparse.Namespace) -> int:
    """只跑**全局切屏热键** ✓（面板可以不开 ✓；Ctrl+C 退出 ✓）

    做法和 EVE-O Preview 一样 ✓：``RegisterHotKey`` + 消息循环 ✓。
    """
    from .switchkey import GlobalHotkey
    from .window import activate_client

    spec = str(getattr(args, "spec", "ctrl+shift+f9") or "ctrl+shift+f9")
    try:
        hk = GlobalHotkey(spec, lambda: activate_client())
    except ValueError as exc:
        print(f"热键写法不对：{exc}")
        return 2
    if not hk.start():
        print(f"热键 {spec} 注册失败 ✗ —— 多半是别的程序占着这个组合，换一个 ✓")
        return 1
    print(f"热键 {spec} 已注册 ✓ —— 按它把游戏切到前台；Ctrl+C 退出")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n退出 ✓")
    finally:
        hk.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="autobot",
        description="JDKEY 自动键盘鼠标控制工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("info", help="列出设备的 HID 接口")
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("key", help="按一次键")
    sp.add_argument("name", help="键名，如 a / enter / f5 / KEY_ENTER")
    sp.add_argument("-m", "--mod", action="append", default=[], help="修饰键，可重复")
    sp.add_argument("--mode", default="fast", help="fast/normal/human/manual")
    sp.add_argument("--hold", type=float, default=None, help="按住指定秒数再松开")
    sp.set_defaults(func=cmd_key)

    sp = sub.add_parser("hold", help="按住某键一段时间（等价 key --hold）")
    sp.add_argument("name")
    sp.add_argument("-s", "--seconds", type=float, default=1.0)
    sp.add_argument("-m", "--mod", action="append", default=[])
    sp.set_defaults(func=cmd_hold)

    sp = sub.add_parser("hotkey", help="同时按下多个键")
    sp.add_argument("names", nargs="+", help="多个键名，如 ctrl shift esc")
    sp.add_argument("--mode", default="fast")
    sp.set_defaults(func=cmd_hotkey)

    sp = sub.add_parser("text", help="输入一段可见 ASCII 文本")
    sp.add_argument("text")
    sp.add_argument("-i", "--interval", type=float, default=0.03, help="按键间隔秒数")
    sp.add_argument("-H", "--human", action="store_true", help="拟人打字（间隔不等、偶发停顿）")
    sp.set_defaults(func=cmd_text)

    sp = sub.add_parser("move", help="相对移动鼠标（自动拆分超 ±127 的位移）")
    sp.add_argument("dx", type=int)
    sp.add_argument("dy", type=int)
    sp.add_argument("-r", "--repeat", type=int, default=1)
    sp.add_argument("--step-delay", type=float, default=0.0)
    sp.add_argument("-H", "--human", action="store_true", help="拟人轨迹（弯曲路径 + 变速 + 抖动）")
    sp.set_defaults(func=cmd_move)

    sp = sub.add_parser("moveto", help="绝对定位到屏幕坐标（闭环，误差几个像素内）")
    sp.add_argument("x", type=int)
    sp.add_argument("y", type=int)
    sp.add_argument("-t", "--tolerance", type=int, default=2, help="允许误差像素数")
    sp.add_argument("-H", "--human", action="store_true", help="拟人轨迹接近目标（容差放宽）")
    sp.set_defaults(func=cmd_moveto)

    sp = sub.add_parser("click", help="点击鼠标键")
    sp.add_argument("button", nargs="?", default="left", choices=sorted(BUTTONS))
    sp.add_argument("-c", "--count", type=int, default=1)
    sp.add_argument("--hold", type=float, default=0.05)
    sp.add_argument("--interval", type=float, default=0.1)
    sp.add_argument("-H", "--human", action="store_true", help="拟人点击（按住时长随机）")
    sp.set_defaults(func=cmd_click)

    sp = sub.add_parser("press", help="按住鼠标键不放")
    sp.add_argument("button", nargs="?", default="left", choices=sorted(BUTTONS))
    sp.set_defaults(func=cmd_press)

    sp = sub.add_parser("release", help="松开所有鼠标键和键盘键")
    sp.set_defaults(func=cmd_release)

    sp = sub.add_parser("switch", help="把 EVE 客户端切到前台（一次）")
    sp.add_argument("--character", default=None, help="多开时按角色名挑一个")
    sp.set_defaults(func=cmd_switch)

    sp = sub.add_parser("switchkey", help="只跑全局切屏热键（面板可以不开）")
    sp.add_argument("--spec", default="ctrl+shift+f9",
                    help="组合键，例：ctrl+shift+f9（默认；别用 alt+f9 —— 系统会最小化窗口 ✗）")
    sp.set_defaults(func=cmd_switchkey)

    return p


def main(argv: list[str] | None = None) -> int:
    # 命令行在**中文 Windows 控制台**里跑时 stdout 是 GBK ✓ ——
    # 打 `✓` 这种字符会直接 `UnicodeEncodeError` ✗（2026-10-20 踩过：
    # `autobot release` 明明已经松完了，最后一行 print 反而把退出码弄成 1 ✗）。
    # 这里退一步：编不出来的字符换成 `?`，**绝不因为一句日志崩掉** ✗
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except DeviceNotFound as exc:
        print(f"设备不可用: {exc}", file=sys.stderr)
        return 2
    except JDKeyError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
