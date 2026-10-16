"""老入口 —— 转发到 ``scripts/bot.py`` 的 ``rat`` 流程 ✓

    uv run python scripts/farm_loop.py --yes
        ==  uv run python scripts/bot.py rat --yes

新代码用 ``bot.py`` ✓ —— 这个文件只是不让你以前的命令白记 ✓
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot import main  # noqa: E402

if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--check" in argv:
        # 顶层的 --check（预检）不属任何流程 ✓
        sys.argv = [sys.argv[0], "--check", *[a for a in argv if a != "--check"]]
    else:
        sys.argv = [sys.argv[0], "rat", *argv]
    raise SystemExit(main())
