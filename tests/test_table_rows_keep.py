"""总览窗读行 ✓ —— **没读出距离的行要不要留** ✓

用户 2026-10-22 15:3x："**还有类似问题嘛**" ✓ —— 友军窗那个"把窗标题当人"的坑 ✗，
同一套解析在 :meth:`BotClient._table_rows` 里也有 ✓，所以给了一个开关：

* **刷怪 / 生产**：``keep_nodist=False`` ✓ —— 没距离 = 表头/空窗提示 ✓ 留着会把"刷怪"当怪 ✗
* **敌对（安全）**：``keep_nodist=True`` ✓ —— 宁可多认一个"有人" ✗ 也别漏一个 ✗
  （但**窗标题/表头词**照样不算 ✓ —— 2026-10-22 15:1x 误检就栽在这 ✗）
"""

from __future__ import annotations

from types import SimpleNamespace

from autobot.client import BotClient

BOX = (100, 200, 400, 600)


class _Bot:
    def __init__(self, items):
        self._items = items
        self.ocr = SimpleNamespace(read=self._read)

    def _read(self, img, *, region=None):
        return list(self._items)

    def grab(self):
        return None


def _rows(items, **kw):
    return BotClient._table_rows(_Bot(items), BOX, **kw)


def test_default_drops_rows_without_distance():
    """默认：没距离的行**丢掉** ✓（刷怪窗里那是表头/空窗提示 ✓）"""
    items = [
        ("刷怪", 0.99, (5, 5, 40, 20)),          # 窗标题
        ("距离", 0.9, (5, 30, 40, 44)),          # 表头
        ("29km皮特篡夺者*", 0.95, (5, 60, 150, 74)),
    ]
    rows = _rows(items)
    assert len(rows) == 1
    assert rows[0]["距离"] == "29km"


def test_keep_nodist_keeps_name_rows():
    """``keep_nodist=True``：**有名字没距离**的行留下 ✓（安全窗用 ✓）"""
    items = [
        ("敌对", 0.99, (5, 5, 40, 20)),          # 窗标题 —— 不能算 ✗
        ("Avery Cain", 0.9, (5, 60, 150, 74)),   # 有人、但距离没读出来 ✓
    ]
    rows = _rows(items, keep_nodist=True)
    assert len(rows) == 1, rows
    assert rows[0]["距离"] == ""
    assert "Avery" in rows[0]["文本"]


def test_keep_nodist_still_rejects_headers_and_titles():
    """``keep_nodist=True`` **也不是什么都收** ✓ —— 表头/标题一律不算 ✗"""
    items = [
        ("敌对", 0.99, (5, 5, 40, 20)),
        ("距离", 0.9, (5, 30, 40, 44)),
        ("名字", 0.9, (60, 30, 100, 44)),
        ("类型", 0.9, (140, 30, 180, 44)),
        ("没有发现任何东西", 0.99, (5, 60, 240, 74)),
    ]
    assert _rows(items, keep_nodist=True) == []


def test_distance_still_wins():
    """有距离的行**照旧** ✓（两种模式都一样 ✓）"""
    items = [("58km AVERY", 0.95, (5, 60, 150, 74))]
    for keep in (False, True):
        rows = _rows(items, keep_nodist=keep)
        assert len(rows) == 1, (keep, rows)
        assert rows[0]["距离"] == "58km"
