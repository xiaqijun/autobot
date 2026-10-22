"""「友军」窗读数 ✓ —— 2026-10-21 用户："**落地时有友军，但是没有识别出来**"

现场那扇窗长这样（截图 `menu_shot_20261021_112637_4.png` 裁出来 ✓）::

    距离    名字         类型
    67 km   Avery Cain   伊什塔级*

OCR 经常把**距离和名字并成一块** ✗（``"67 km Avery Cain"`` ✓）——
老代码要求整块**正好**是距离 ✗ -> 这一行被当成"没距离"丢掉 ✗ ->
友军窗读出来 0 行 ✗ -> 判"没人" ✗ -> 直接进去刷 ✗✗。

这跟 `_table_rows`（2026-10-20 22:48 "刷怪窗有怪没识别出来" ✓）是**同一个坑** ✓，
修法也一样：``anomalies.split_distance()`` ✓（块以距离开头就认 ✓）。
"""

from __future__ import annotations

from autobot.anomalies import split_distance


def _parse_friendly_rows(items):
    """复刻 ``friendly_rows`` 里的行解析 ✓（items = [(文字, 分, 框)] ✓）"""
    from autobot import anomalies

    rows = []
    for row in anomalies.group_rows(items):
        dist = ""
        rest = []
        for text, _s, _b in row:
            t = text.strip()
            if not dist:
                got = split_distance(t)
                if got is not None:
                    dist, tail = got
                    if tail:
                        rest.append(tail)
                    continue
            rest.append(t)
        if not dist:
            # **有名字、没距离** -> 留着 ✓（但表头/窗标题不算 ✗ 见 15:1x 误检 ✓）
            from autobot.client import friendly_row_ok

            txt = " ".join(rest).strip()
            if not friendly_row_ok("", txt):
                continue
            rows.append({"距离": "", "文本": txt})
            continue
        rows.append({"距离": dist, "文本": " ".join(rest)})
    return rows


def test_row_without_distance_is_kept_as_someone():
    """**距离没读出来但有名字** -> 留着 ✓（别整行丢掉 ✗）

    用户 2026-10-22 15:0x："怎么没有检测到友军" ✗ ——
    老代码 `if not dist: continue` 把这种行直接扔了 ✗，
    后面那句"距离读不出就按有人算"就永远走不到 ✗。
    """
    items = [
        ("距离", 0.9, (10, 10, 40, 24)),
        ("名字", 0.9, (60, 10, 100, 24)),
        ("Avery Cain", 0.9, (60, 34, 160, 50)),
        ("伊什塔级", 0.9, (180, 34, 250, 50)),
    ]
    rows = _parse_friendly_rows(items)
    assert len(rows) == 1, rows
    assert rows[0]["距离"] == ""
    assert "Avery" in rows[0]["文本"]


def test_empty_window_phrase_is_not_a_row():
    """「没有发现任何东西」不能当一行 ✓（否则永远判"有人" ✗）"""
    items = [("没有发现任何东西", 0.99, (70, 80, 240, 100))]
    assert _parse_friendly_rows(items) == []


def test_window_title_is_not_a_row():
    """**窗标题「友军」不是人** ✗ —— 用户 2026-10-22 15:3x："还是误检" ✓

    现场（15:17:07）::

        （「友军」距离没读出来 ✗ —— 按**有人**算 ✓）
        「友军」窗里**有人**：1 条在 100 km 内（ 友军）

    就是这句把 USJ-268 / GEQ-056 两个**空站**判成"有人" ✗（白扔两个点 ✓）。
    """
    from autobot.client import friendly_row_ok

    assert friendly_row_ok("", "友军") is False
    assert friendly_row_ok("", "距离") is False
    assert friendly_row_ok("", "名字") is False
    assert friendly_row_ok("", "·名字") is False
    assert friendly_row_ok("", "没有发现任何东西") is False
    assert friendly_row_ok("", "") is False
    assert friendly_row_ok("", "Avery Cain") is True      # 真名字（没距离也认 ✓）
    assert friendly_row_ok("58 km", "友军") is True        # 有距离就是数据行 ✓


def test_glued_distance_and_name_still_parses():
    """血案本体：距离和名字粘一块 ✓ 也必须算一行 ✓"""
    items = [
        ("距离", 0.9, (10, 10, 40, 24)),
        ("名字", 0.9, (60, 10, 100, 24)),
        ("类型", 0.9, (140, 10, 180, 24)),
        ("67 km Avery Cain", 0.95, (10, 34, 160, 50)),
        ("伊什塔级*", 0.9, (180, 34, 250, 50)),
    ]
    rows = _parse_friendly_rows(items)
    assert len(rows) == 1, f"应该认出 1 行，实际 {rows}"
    assert rows[0]["距离"] == "67 km"
    assert "Avery Cain" in rows[0]["文本"]


def test_separate_columns_still_parse():
    """老格式（距离单独一块 ✓）不能退化 ✓"""
    items = [
        ("67 km", 0.9, (10, 34, 50, 50)),
        ("Avery Cain", 0.9, (60, 34, 160, 50)),
        ("伊什塔级*", 0.9, (180, 34, 250, 50)),
    ]
    rows = _parse_friendly_rows(items)
    assert len(rows) == 1
    assert rows[0]["距离"] == "67 km"


def test_header_and_empty_text_are_skipped():
    """表头 / 「没有发现任何东西」不该算成有人 ✓"""
    items = [
        ("距离", 0.9, (10, 10, 40, 24)),
        ("名字", 0.9, (60, 10, 100, 24)),
        ("没有发现任何东西", 0.9, (60, 40, 240, 60)),
    ]
    assert _parse_friendly_rows(items) == []


def test_metric_and_au_units():
    for text, want in (("1,234 km Avery", "1,234 km"), ("0 m Wreck", "0 m")):
        rows = _parse_friendly_rows([(text, 0.95, (10, 30, 200, 50))])
        assert rows and rows[0]["距离"] == want, f"{text} -> {rows}"


def test_distance_filter_uses_100km():
    """用户口径（2026-10-21）："**100 KM 内有友军就是友军再刷**" ✓

    比的是 ``settings.友军距离阈值_km``（默认 100 ✓）—— 这层筛选别写坏 ✓。
    """
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import settings

    assert settings.友军距离阈值_km == 100.0
    from autobot.anomalies import distance_km

    assert distance_km("67 km") <= 100.0
    assert distance_km("99 km") <= 100.0
    assert distance_km("120 km") > 100.0


def test_unreadable_distance_counts_as_occupied():
    """距离读不出来、但窗里**有名字** -> 按"有人"算 ✓（不按颜色 ✗ 只按字 ✓）

    这扇窗里没有建筑（用户确认 ✓），出现的就是船 ✓ ——
    所以"有名字 = 有人" ✓；距离读不出不该把这一行扔掉 ✗。

    .. note::
       2026-10-22 15:0x 起，**解析层也不丢了** ✓ —— 老代码在这里
       `if not dist: continue` ✗，导致 client 层那句"距离读不出就按有人算"
       成了死代码 ✗。现在行保留、距离留空 ✓ -> 下游按 `inf` 判"有人" ✓。
    """
    rows = _parse_friendly_rows([("Avery Cain", 0.9, (10, 30, 200, 50))])
    assert len(rows) == 1, rows
    assert rows[0]["距离"] == ""
    # client 层的兜底：距离空 -> inf -> 当有人（见 friendlies_in_friendly_window ✓）
    from autobot.anomalies import distance_km

    assert distance_km("") == float("inf")
