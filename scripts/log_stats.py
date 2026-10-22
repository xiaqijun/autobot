"""按 `[标签]` 统计面板日志 ✓ —— 日志标准化之后，"哪一步老失败"就能直接数出来 ✓

用户（2026-10-21）："将日志信息标准化" + "工程化" ✓ ——
标准化不是为了好看：

* 一行一个标签 -> `grep '\\[跃迁\\]'` 就是"所有跃迁相关的话" ✓
* 标签 + 行尾 ✓/✗ -> **每一步的成功率**可以统计 ✓（`:mod:`autobot.logfmt` 只负责拆行 ✓）
* 表格 -> 一次刷怪跑完，哪一步最费劲、哪一步老 ✗，一眼看见 ✓

用法::

    uv run python scripts/log_stats.py                  # 全部历史 ✓
    uv run python scripts/log_stats.py -n 500           # 只看最后 500 行（本次跑）✓
    uv run python scripts/log_stats.py --top 8          # 只看前几名 ✓
    uv run python scripts/log_stats.py --json           # 给别的脚本吃 ✓

注意：**老日志没有标签**（加标签之前跑的 ✓）—— 会算进"无标签" ✓，不是丢行 ✗。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))

from autobot.logfmt import format_summary, summarize  # noqa: E402

DEFAULT_LOG = _HERE.parent / "ui_profiles" / "yolo" / "panel_log.txt"
"""面板落盘位置 ✓（``scripts/gui.py`` 里写死的那一个 ✓）"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="按 [标签] 统计面板日志")
    ap.add_argument("-f", "--file", default=str(DEFAULT_LOG), help="日志文件（默认面板那份）")
    ap.add_argument("-n", "--tail", type=int, default=0, help="只看最后 N 行（0 = 全部）")
    ap.add_argument("--top", type=int, default=0, help="只看前 N 个标签（0 = 全部）")
    ap.add_argument("--json", action="store_true", help="输出 JSON（给别的脚本）")
    a = ap.parse_args(argv)

    path = Path(a.file)
    if not path.exists():
        print(f"没有这个日志文件：{path} ✗")
        return 2
    # utf-8-sig：别人用记事本/PowerShell 存过带 BOM 的版本也不至于第一行变"无标签" ✓
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    summary = summarize(lines, tail=a.tail)
    if a.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_summary(summary, top=a.top))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
