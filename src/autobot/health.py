"""**稳定性看板** ✓ —— 每个动作记一次成功/失败，随时能打出成功率 ✓

用户（2026-10-21）："需要**极高的稳定性**" ✓ ——
稳定性的第一步不是"写得更好"，而是**能看见** ✓：
哪个动作失败了几次、连续失败几次、失败原因是什么 ✓。

用法::

    bot.health.ok("menu")                 # 菜单认到/点到了 ✓
    bot.health.fail("menu", "HUD 没反应")  # 失败 ✓（会记连续失败次数 ✓）
    bot.health.summary()                  # "menu 23/24 ✓  lock 9/10 ✗2"

约定
----
* **连续失败**（``streak``）超过阈值 -> 调用方应该**停下来报警** ✓
  （最容易出事的不是"偶发一次失败"，而是"死循环里一直失败" ✗）
* 线程安全 ✓（面板里动作跑在工作线程 ✓）
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict

__all__ = ["Health"]


class Health:
    """动作成功率看板 ✓（按"动作名"统计 ✓）"""

    def __init__(self) -> None:
        self._ok: dict[str, int] = defaultdict(int)
        self._fail: dict[str, int] = defaultdict(int)
        self._streak: dict[str, int] = defaultdict(int)     # 连续失败 ✓
        self._last_err: dict[str, str] = {}
        self._clock = threading.Lock()
        self.started = time.time()

    def ok(self, op: str) -> None:
        """记一次成功 ✓（顺手把连续失败清零 ✓）"""
        with self._clock:
            self._ok[op] += 1
            self._streak[op] = 0

    def fail(self, op: str, why: str = "") -> int:
        """记一次失败 ✓ -> 返回**连续失败了几次** ✓"""
        with self._clock:
            self._fail[op] += 1
            self._streak[op] += 1
            if why:
                self._last_err[op] = str(why)[:80]
            return self._streak[op]

    def streak(self, op: str) -> int:
        with self._clock:
            return self._streak[op]

    def rate(self, op: str) -> float:
        """成功率 ✓（没跑过就是 1.0 ✓）"""
        with self._clock:
            n = self._ok[op] + self._fail[op]
            return 1.0 if n == 0 else self._ok[op] / n

    def ops(self) -> list[str]:
        with self._clock:
            return sorted(set(self._ok) | set(self._fail))

    def summary(self) -> str:
        """``"menu 23/24 96% | lock 9/10 90% ✗2"`` 这样一行 ✓"""
        parts = []
        with self._clock:
            for op in sorted(set(self._ok) | set(self._fail)):
                ok, bad = self._ok[op], self._fail[op]
                n = ok + bad
                if n == 0:
                    continue
                pct = ok / n * 100
                seg = f"{op} {ok}/{n} {pct:.0f}%"
                if self._streak[op] >= 2:
                    seg += f" ✗连{self._streak[op]}"
                elif self._streak[op] == 1:
                    seg += " ✗1"
                parts.append(seg)
        return " | ".join(parts) or "（还没有动作 ✓）"

    def worst(self, *, min_n: int = 3) -> list[tuple[str, float, int]]:
        """最差的动作 ✓ -> ``[(名字, 成功率, 样本数)]``（排查用 ✓）"""
        out = []
        with self._clock:
            for op in set(self._ok) | set(self._fail):
                n = self._ok[op] + self._fail[op]
                if n >= min_n:
                    out.append((op, self._ok[op] / n, n))
        out.sort(key=lambda r: r[1])
        return out
