"""流程注册表 —— 一个客户端，多个流程 ✓

以后加新流程（别的刷怪活 / 别的作业）就三步 ✓：

    1 新文件 ``autobot/flows/xxx.py``：一个继承 :class:`~autobot.flows.base.Flow`
      的类（``name`` / ``title`` / ``add_args`` / ``run`` 必须有，
      ``dry_run`` 建议有 ✓）
    2 在下面 :data:`FLOWS` 里注册一行 ✓
    3 完 —— ``uv run python scripts/bot.py xxx --yes`` 就能跑 ✓

流程里只用 ``bot.*`` 那套能力（``autobot.client.BotClient`` ✓）——
**不要**在流程里直接碰 torch / OCR 子进程 / 窗口句柄那些底层 ✗
（进程边界和避坑规则都封在客户端里 ✓）
"""

from __future__ import annotations

from .base import Flow
from .rat import RatFlow

__all__ = ["Flow", "FLOWS", "get"]


FLOWS: dict[str, Flow] = {f.name: f for f in (RatFlow(),)}
"""``{短名: 流程实例}`` ✓"""


def get(name: str) -> Flow | None:
    return FLOWS.get(name)
