"""EVE 机器人**客户端** —— 入口 ✓

    uv run python scripts/bot.py --list               # 有哪些流程
    uv run python scripts/bot.py --check              # 预检（只读 ✓）
    uv run python scripts/bot.py rat --dry-run        # 演练（只读 + 念动作 ✗）
    uv run python scripts/bot.py rat --yes            # 真跑（Ctrl+C 停 ✓）

架构（三层 ✓）
--------------
    scripts/bot.py           **入口**（这个文件 —— 只管选流程/给参数 ✓）
    autobot.client           **客户端**：窗口 / 画面 / OCR / YOLO / 键鼠 / 监视 / 报警
                             —— 基础能力都在这，三条硬约束都封在里面 ✓
    autobot.flows.<名字>      **流程**：怎么按顺序用那些能力 ✓（rat = 刷怪 ✓）
    scripts/settings.py      **配置**（客户端只读它 ✓）

以后加流程（比如别的刷怪活）就三步 ✓：

    1 写 ``autobot/flows/xxx.py``（继承 ``Flow``，至少有 name/title/run ✓）
    2 在 ``autobot/flows/__init__.py`` 的 ``FLOWS`` 里注册一行 ✓
    3 ``uv run python scripts/bot.py xxx --yes`` —— 完 ✓
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import settings  # noqa: E402

from autobot.client import BotClient  # noqa: E402
from autobot.flows import FLOWS  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(
        description="EVE 机器人客户端（有什么流程跑 --list ✓）")
    ap.add_argument("--list", action="store_true", help="列出所有流程")
    ap.add_argument("--check", action="store_true",
                    help="预检（只读）：窗口 / 扫描器 / 装备状态")
    sub = ap.add_subparsers(dest="flow")

    for f in FLOWS.values():
        p = sub.add_parser(f.name, help=f.title, description=f.title)
        p.add_argument("--dry-run", action="store_true",
                       help="演练：只读 + 念一遍动作（不按键 ✗）")
        p.add_argument("--yes", action="store_true", help="真跑")
        f.add_args(p)

    args = ap.parse_args()

    if args.list:
        print("可用的流程：")
        for f in FLOWS.values():
            print(f"  {f.name:<8} {f.title}")
        print()
        print("用法：uv run python scripts/bot.py <流程> --dry-run | --yes")
        print("      uv run python scripts/bot.py --check")
        return 0

    if args.flow is None and not args.check:
        ap.print_help()
        return 1

    try:
        bot = BotClient.connect(settings)
    except RuntimeError as exc:
        print(f"❌ {exc}")
        return 1

    try:
        if args.check:
            bot.preflight()
            bot.say("预检完 ✓")
            return 0

        flow = FLOWS[args.flow]
        flow.fill_defaults(bot, args)
        if args.dry_run:
            bot.preflight()          # 演练前先预检（只读 ✓）
            return flow.dry_run(bot, args)
        if args.yes:
            return flow.run(bot, args)
        print(f"给 {flow.name} 加 --dry-run（演练）或 --yes（真跑）")
        return 1
    finally:
        bot.close()


if __name__ == "__main__":
    raise SystemExit(main())
