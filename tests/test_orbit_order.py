"""环绕锚点：**有残骸就绕最近的** ✓，没残骸**先绕怪** ✓（用户 2026-10-21 23:3x 拍板）

用户的最终口径（**把"比异常距离"那套作废了** ✗）：

    "落地分为**有残骸**还是**没残骸** ✓
     有残骸 -> **直接绕最近的残骸**（10KM 那个）
     没有残骸 -> **环绕怪**，直到出现**第一个残骸** -> 环绕它（50KM 那个）"

所以只有两条规则 ✓：

* 窗里有残骸 -> **绕最近的那个** ✓（不跟异常比 ✗）
* 窗里没有残骸 -> ``None``（= 先绕怪 ✓），等出现残骸**下一发再挑** ✓
* 挑中之后**不切换** ✓（"后续不做切换" ✓），按 ``文本`` 认身份 ✓
* 换点（``warp_to_anomaly``）清空 ✓
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

_ROT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROT / "scripts"))

from autobot.client import BotClient  # noqa: E402

WRECK_FIRST = (("prod", "残骸"), ("spawn", "怪"))
RAT_FIRST = (("spawn", "怪"), ("prod", "残骸"))


def _rows(rows):
    return [{"距离": d, "文本": t, "框": (0, 0, 1, 1)} for d, t in rows]


def _settings(**over):
    st = dict(环绕优先残骸=True, 环绕用菜单距离=False, 默认跃迁距离_km=50.0)
    st.update(over)
    return SimpleNamespace(**st)


class OrbitBot(BotClient):
    """只实现 `_orbit_order` / `orbit_first` / `anomaly_km` 用得到的那几个口子 ✓"""

    def __init__(self, *, wrecks, rats, settings=None, pick=None, sig=None,
                 site=None):
        self.settings = settings or _settings()
        self._log_tags = []
        self._orbit_pick = pick
        self._site = site
        self._sig = sig if isinstance(sig, Exception) else list(sig or [])
        self._rows = {"prod": list(wrecks), "spawn": list(rats)}
        self.logs: list[str] = []
        self.orbited: list[tuple] = []
        self.reads: list[str] = []
        self.sig_reads = 0

    def say(self, text=""):
        self.logs.append(str(text))

    def read_anomalies(self):
        self.sig_reads += 1
        if isinstance(self._sig, Exception):
            raise self._sig
        return list(self._sig)

    def spawn_rows(self, *, fresh=False):
        return list(self._rows["spawn"])

    def _win_box(self, cls, cn):
        return (cls, cn)                       # 用类名当"窗口坐标" ✓

    def _table_rows(self, box):
        self.reads.append(box[0])
        return list(self._rows[box[0]])

    def is_orbiting(self):
        return False

    def speed_unit_fast(self):
        return None

    def orbit_row(self, row_rec, *, what="怪", km=None):
        self.orbited.append((what, str(row_rec.get("文本"))))
        return True


# ---------------------------------------------------------------- 有残骸：绕最近的 ✓

def test_picks_the_nearest_wreck():
    """**核心**：残骸 90 / 48 / 20km -> 绕 **20km** 那个 ✓（不比异常 ✗）"""
    bot = OrbitBot(wrecks=_rows([("90km", "甲"), ("48km", "乙"), ("20km", "丙")]),
                   rats=_rows([("150km", "皮特")]))     # 怪很远也不管 ✓
    assert bot._orbit_order() == WRECK_FIRST
    assert bot._orbit_pick["文本"] == "丙"
    assert any("最近的 20" in s for s in bot.logs)


def test_nearest_wins_even_if_far():
    """都在 100km 外也照绕最近的 ✓（用户："有残骸直接绕最近的" ✓ 不另设门槛 ✗）"""
    bot = OrbitBot(wrecks=_rows([("180km", "远甲"), ("140km", "远乙")]),
                   rats=_rows([("50km", "皮特")]))
    assert bot._orbit_order() == WRECK_FIRST
    assert bot._orbit_pick["文本"] == "远乙"


def test_too_close_wreck_still_wins():
    """贴脸的（<=10km）当然还是最近的 ✓"""
    bot = OrbitBot(wrecks=_rows([("72km", "远"), ("6km", "贴脸")]), rats=[])
    assert bot._orbit_order() == WRECK_FIRST
    assert bot._orbit_pick["文本"] == "贴脸"


def test_switch_off_never_reads_prod():
    """`环绕优先残骸 = False` -> 永远绕怪 ✓，而且**一次「生产」窗都不读** ✓"""
    bot = OrbitBot(wrecks=_rows([("20km", "残骸")]), rats=_rows([("40km", "皮特")]),
                   settings=_settings(环绕优先残骸=False))
    assert bot._orbit_order() == RAT_FIRST
    assert "prod" not in bot.reads
    assert bot._orbit_pick is None             # 没挑 ✓（以后也不用挑 ✓）


# ---------------------------------------------------------------- 没残骸：先绕怪 ✓

def test_no_wrecks_means_rats_for_now():
    """**没残骸** -> 返回 ``None`` ✓ = 先绕怪 ✓（不是"永远不绕" ✗）"""
    bot = OrbitBot(wrecks=[], rats=_rows([("40km", "皮特")]))
    assert bot._orbit_order() == RAT_FIRST
    assert bot._orbit_pick is None
    assert any("先绕怪" in s for s in bot.logs)


def test_first_wreck_appears_then_we_orbit_it():
    """先绕怪 -> 打完出现**第一个残骸** -> 下一发环绕**再挑** ✓（用户："直到出现第一个残骸" ✓）"""
    bot = OrbitBot(wrecks=[], rats=_rows([("45km", "皮特"), ("50km", "皮特乙")]))
    assert bot._orbit_order() == RAT_FIRST
    bot._rows["prod"] = _rows([("48km", "第一个残骸"), ("120km", "旧残骸")])
    assert bot._orbit_order() == WRECK_FIRST
    assert bot._orbit_pick["文本"] == "第一个残骸"


# ---------------------------------------------------------------- 只挑一次 ✓

def test_pick_happens_only_once():
    """挑中之后**不再读「生产」窗** ✓（"后续不做切换" ✓）"""
    bot = OrbitBot(wrecks=_rows([("48km", "残骸乙")]), rats=_rows([("55km", "皮特")]))
    bot._orbit_order()
    first_reads = list(bot.reads)
    bot._orbit_order()
    bot._orbit_order()
    assert bot.reads == first_reads            # 没多读一次 ✓


def test_pick_does_not_change_when_a_nearer_wreck_appears():
    """挑中之后，来了个更近的残骸也**不换** ✓（"后续不做切换" ✓）"""
    bot = OrbitBot(wrecks=_rows([("48km", "残骸乙")]), rats=[])
    bot._orbit_order()
    bot._rows["prod"] = _rows([("12km", "新残骸"), ("48km", "残骸乙")])
    assert bot._orbit_order() == WRECK_FIRST
    assert bot._orbit_pick["文本"] == "残骸乙"


# ---------------------------------------------------------------- 点得到吗 ✓

def test_orbits_the_chosen_wreck_not_the_first_row():
    """环绕时**按文本找挑中的那个** ✓（不是无脑 ``rows[0]`` ✗）"""
    bot = OrbitBot(wrecks=_rows([("48km", "残骸乙"), ("30km", "残骸甲")]), rats=[])
    assert bot.orbit_first() is True
    assert bot.orbited == [("残骸", "残骸甲")]      # 30km 才是最近的 ✓


def test_chosen_wreck_gone_falls_back_to_rats():
    """挑中的残骸没了 -> **不换别的残骸** ✓ -> 改绕怪 ✓"""
    bot = OrbitBot(wrecks=_rows([("30km", "残骸甲"), ("48km", "残骸乙")]),
                   rats=_rows([("55km", "皮特")]))
    bot._orbit_order()
    assert bot._orbit_pick["文本"] == "残骸甲"
    bot._rows["prod"] = _rows([("48km", "残骸乙")])     # 甲没了
    assert bot.orbit_first() is True
    assert bot.orbited == [("怪", "皮特")]              # 直接绕怪 ✓ 不碰乙 ✗
    assert any("不换" in s for s in bot.logs)


def test_new_site_resets_the_pick():
    """跃迁到新点 -> 清空 ✓（下个点重新挑 ✓）"""
    bot = OrbitBot(wrecks=_rows([("48km", "残骸乙")]), rats=[])
    bot._orbit_order()
    assert bot._orbit_pick
    bot._orbit_pick = None                    # `warp_to_anomaly` 里就是这么清的 ✓
    assert bot._orbit_order() == WRECK_FIRST


# ---------------------------------------------------------------- 环绕距离 ✓

def test_orbit_distance_is_the_wreck_distance_with_a_floor():
    """**距离 = 船与残骸的距离** ✓，最少 10km ✓（用户 23:5x："最少 10KM" ✓）"""
    from autobot.client import orbit_distance_km

    assert orbit_distance_km(48) == 48.0
    assert orbit_distance_km(12) == 12.0
    assert orbit_distance_km(6) == 10.0       # 贴脸的也按 10km 绕 ✓
    assert orbit_distance_km(3.2) == 10.0
    assert orbit_distance_km(float("inf")) == 10.0
    assert orbit_distance_km(None) == 10.0
    assert orbit_distance_km(50, floor=15) == 50.0
    assert orbit_distance_km(8, floor=15) == 15.0


def test_orbits_everything_at_the_default_distance():
    """**默认一律游戏默认距离** ✓（用户 2026-10-22 01:5x："都按照默认距离环绕吧" ✓）

    绕残骸也不带距离 ✓ —— 右键点「环绕（50km）」那一项就完事 ✓。
    """
    bot = OrbitBot(wrecks=_rows([("48km", "残骸乙"), ("30km", "残骸甲")]), rats=[])
    seen = []
    bot.orbit_row = lambda row, *, what="怪", km=None: seen.append((what, row["文本"], km)) or True
    assert bot.orbit_first() is True
    assert seen == [("残骸", "残骸甲", None)]      # 最近的那个 ✓ 但距离走默认 ✓
    assert any("游戏默认" in s for s in bot.logs)


def test_orbits_the_wreck_at_its_own_distance_when_switch_is_on():
    """``环绕用菜单距离 = True`` 才恢复"距离 = 船与残骸距离"那套 ✓（默认关 ✓）"""
    bot = OrbitBot(wrecks=_rows([("48km", "残骸乙"), ("30km", "残骸甲")]), rats=[],
                   settings=_settings(环绕用菜单距离=True, 最小环绕距离_km=10.0))
    seen = []
    bot.orbit_row = lambda row, *, what="怪", km=None: seen.append((what, row["文本"], km)) or True
    assert bot.orbit_first() is True
    assert seen == [("残骸", "残骸甲", 30.0)]      # 最近 30km ✓ 距离也是 30 ✓


def test_orbiting_a_rat_uses_the_default_distance():
    """没残骸 -> 绕怪**不带距离** ✓（用游戏默认 50km ✓）"""
    bot = OrbitBot(wrecks=[], rats=_rows([("45km", "皮特")]))
    seen = []
    bot.orbit_row = lambda row, *, what="怪", km=None: seen.append((what, row["文本"], km)) or True
    assert bot.orbit_first() is True
    assert seen == [("怪", "皮特", None)]


# ---------------------------------------------------------------- 诊断用：异常多远 ✓

def test_anomaly_km_is_the_median_rat_distance():
    """`anomaly_km()` 只给 `peek_wrecks.py` 打参考 ✓（**不再参与挑残骸** ✗）"""
    bot = OrbitBot(wrecks=[], rats=_rows([("150km", "a"), ("151km", "b"), ("156km", "c"),
                                          ("158km", "d"), ("160km", "e"), ("162km", "f")]))
    km, why = bot.anomaly_km()
    assert km == 157.0
    assert "中位" in why


def test_anomaly_km_defaults_without_rats():
    bot = OrbitBot(wrecks=[], rats=[])
    km, why = bot.anomaly_km()
    assert km == 50.0
    assert "默认跃迁距离" in why


def test_pick_does_not_read_the_scanner():
    """挑残骸**完全不碰扫描器** ✓（那边是快照 ✗ 还慢 3 秒 ✗）"""
    bot = OrbitBot(wrecks=_rows([("48km", "残骸")]), rats=_rows([("50km", "皮特")]),
                   sig=[{"距离": "189km", "ID": "PYQ-425", "名字": "废弃的古斯塔斯老巢（难度8）"}])
    bot._orbit_order()
    assert bot._orbit_pick["文本"] == "残骸"
    assert bot.sig_reads == 0


# ---------------------------------------------------------------- 菜单里那几档 ✓

def test_pick_orbit_distance_uses_the_menu_ladder():
    """菜单就这几档（用户 00:4x："**10 15 20 25 30 这几个**" ✓）—— 取最接近的 ✓"""
    from autobot.client import pick_orbit_distance

    ladder = [10, 15, 20, 25, 30]
    assert pick_orbit_distance(ladder, 12) == (10.0, 2.0)     # 12 离 10 更近 ✓
    assert pick_orbit_distance(ladder, 13) == (15.0, 2.0)     # 13 离 15 更近 ✓
    assert pick_orbit_distance(ladder, 18) == (20.0, 2.0)
    assert pick_orbit_distance(ladder, 22) == (20.0, 2.0)
    assert pick_orbit_distance(ladder, 48) == (30.0, 18.0)    # 超过最高档 -> 30 ✓
    assert pick_orbit_distance(ladder, 10) == (10.0, 0.0)
    assert pick_orbit_distance(ladder, 9) == (10.0, 1.0)
    assert pick_orbit_distance([], 10) is None


def test_pick_orbit_distance_tie_takes_the_smaller():
    """一样近取**小的** ✓（别冲太近 ✗）"""
    from autobot.client import pick_orbit_distance

    assert pick_orbit_distance([15, 25], 20) == (15.0, 5.0)
