"""「这个站刚才有人，别再进」—— 一小张**冷却表** ✓

为什么需要它
------------
:meth:`autobot.client.BotClient.pick_anomaly` 只按**距离**挑站 ✓（最近的排第一 ✓）。
一个"被人占着"的站如果**不记住**，下一轮还会被挑中 ✗：

    跳过去 -> 落地发现友军 -> 跳走 -> 下一轮又挑它 -> 死循环 ✗
    （每圈白烧一次跃迁 + 一次落地 ✓，而且永远出不来 ✗）

用户口径（2026-10-20）：**只有"有人"才判"不进入"** ✓ ——
空窗只是"这站没货"（怪没刷出来），**不算**被人占着 ✗。

这里就是那张小表
----------------
``站点键 -> 到期时间`` ✓（键 = 扫描器里的信号 ID，如 ``NMD-768`` ✓）

* 写入：落地判定"友军窗里有人"时 :meth:`SiteCooldown.block` ✓
* 读取：挑站时 :meth:`SiteCooldown.filtered` 跳过没到期的 ✓
* 过期：TTL（``settings.占点冷却秒数``，默认 600 秒）之后自动失效 ✓
  —— 所以它更像**冷却**而不是永久黑名单 ✓（人走了、站刷回来了就还能刷 ✓）

落盘 ``ui_profiles/site_cooldown.json`` ✓（重启面板后仍然记得 ✓）。
文件坏了 / 没权限 -> 当空表 ✓（**绝不因此崩** ✗）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

__all__ = ["SiteCooldown", "site_key"]

DEFAULT_TTL = 600.0
"""默认冷却时长（秒 ✓ = 10 分钟 ✓）—— 可用 ``settings.占点冷却秒数`` 覆盖 ✓"""


def site_key(rec) -> str:
    """从一条扫描器记录里取**站点键** ✓（``ID`` 优先，退到 ``名字`` ✓）

    >>> site_key({"ID": "NMD-768", "名字": "废弃的古斯塔斯老巢（难度8）"})
    'NMD-768'
    >>> site_key({"名字": "废弃的古斯塔斯老巢（难度8）"})
    '废弃的古斯塔斯老巢（难度8）'
    """
    if not isinstance(rec, dict):
        return str(rec or "").strip()
    for field in ("ID", "id", "名字"):
        v = str(rec.get(field) or "").strip()
        if v:
            return v
    return ""


class SiteCooldown:
    """站点冷却表 ✓（内存 + 可选落盘 ✓）

    :param path: JSON 文件路径 ✓（``None`` = 只用内存 ✓）
    :param ttl: 默认冷却秒数 ✓
    :param clock: 取"现在"的函数 ✓（测试里换成假时钟 ✓）
    """

    def __init__(self, path: str | Path | None = None, *, ttl: float = DEFAULT_TTL,
                 clock=time.time):
        self.path = Path(path) if path else None
        self.ttl = float(ttl)
        self._clock = clock
        self._data: dict[str, dict] = {}
        if self.path is not None:
            self.load()

    # ---------------- 读写 ----------------

    def load(self) -> "SiteCooldown":
        """从磁盘读回来 ✓（读不出来 -> 空表 ✓ 不抛 ✗）"""
        self._data = {}
        if self.path is None:
            return self
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return self
        if not isinstance(raw, dict):
            return self
        now = self._clock()
        for key, info in raw.items():
            k = str(key or "").strip()
            if not k or not isinstance(info, dict):
                continue
            try:
                until = float(info.get("until", 0.0))
            except (TypeError, ValueError):
                continue
            if until > now:                     # 过期的直接丢掉 ✓
                self._data[k] = {"until": until,
                                 "note": str(info.get("note") or "")}
        return self

    def save(self) -> None:
        """写回磁盘 ✓（写不了就**只记在内存**里 ✓ 不抛 ✗）"""
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    # ---------------- 记录 / 查询 ----------------

    def block(self, key, *, note: str = "", ttl: float | None = None) -> float:
        """把 ``key`` 加进冷却 ✓ -> 返回到期时间戳（``0`` = 键空，没记 ✓）"""
        k = str(key or "").strip()
        if not k:
            return 0.0
        until = self._clock() + float(self.ttl if ttl is None else ttl)
        self._data[k] = {"until": until, "note": str(note or "")}
        self.save()
        return until

    def unblock(self, key) -> bool:
        """放出来 ✓（``True`` = 原来真在表里 ✓）"""
        return self._data.pop(str(key or "").strip(), None) is not None

    def blocked(self, key) -> bool:
        """这个键还在冷却里吗 ✓"""
        k = str(key or "").strip()
        info = self._data.get(k)
        if not info:
            return False
        if info["until"] <= self._clock():
            self._data.pop(k, None)             # 顺手清掉过期的 ✓
            return False
        return True

    def remaining(self, key) -> float:
        """还剩多少秒 ✓（不在表里 = ``0`` ✓）"""
        k = str(key or "").strip()
        info = self._data.get(k)
        if not info:
            return 0.0
        return max(0.0, info["until"] - self._clock())

    def purge(self) -> int:
        """清掉过期的 ✓ -> 清了几条 ✓"""
        now = self._clock()
        gone = [k for k, v in self._data.items() if v["until"] <= now]
        for k in gone:
            self._data.pop(k, None)
        return len(gone)

    def clear(self) -> None:
        """全清 ✓"""
        self._data.clear()
        self.save()

    def filtered(self, rows) -> tuple[list, list]:
        """把在冷却里的行挑出来 ✓ -> ``(能用的, 被跳过的)``

        跳过时**顺序不变** ✓（调用方自己排序 ✓）。
        """
        self.purge()
        keep, skip = [], []
        for r in rows:
            (skip if self.blocked(site_key(r)) else keep).append(r)
        return keep, skip

    # ---------------- 好看 ----------------

    def items(self) -> list[tuple[str, float, str]]:
        """``[(键, 剩余秒数, 备注), ...]`` ✓（按剩余秒数从多到少 ✓）"""
        self.purge()
        out = [(k, self.remaining(k), v.get("note", ""))
               for k, v in self._data.items()]
        out.sort(key=lambda x: -x[1])
        return out

    def __len__(self) -> int:
        return len(self._data)

    def __repr__(self) -> str:
        return f"SiteCooldown({len(self._data)} 条, ttl={self.ttl:g}s)"
