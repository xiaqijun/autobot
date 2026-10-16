"""流程的"样子" —— 新流程继承 :class:`Flow`，把用得着的覆写掉 ✓

**为什么单独一个文件**：``flows/__init__`` 要用它来注册流程、
各流程文件也要用它当基类 —— 放一起就循环导入了 ✗（实测踩过 ✓）
"""

from __future__ import annotations

__all__ = ["Flow"]


class Flow:
    """流程的基类 ✓"""

    name = ""
    """命令行里用的短名（``bot.py <name>`` ✓）"""

    title = ""
    """一句话说明（``--list`` 里显示 ✓）"""

    def add_args(self, ap) -> None:
        """往子命令的 parser 上挂自己的参数 ✓"""

    def fill_defaults(self, bot, args) -> None:
        """把 settings 里的默认值补进 args ✓（命令行给了就用命令行的 ✓）"""

    def dry_run(self, bot, args) -> int:
        """演练：只读 + 念动作 ✓（**不按键、不点鼠标** ✗）"""
        raise NotImplementedError(f"{self.name} 还没写 dry_run")

    def run(self, bot, args) -> int:
        """真跑 ✓"""
        raise NotImplementedError(f"{self.name} 还没写 run")
