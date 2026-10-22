"""扫描器名单的**解析**：读出来、拆开、按规则标"留不留" ✓。

从 ``scripts/scan_anomalies.py`` 搬进来的 ✓（那边现在只剩 CLI 壳子 ✓）。

列怎么认（**不写死列坐标** ✗）
------------------------------
    距离     ``2.05 AU`` / ``50.90 AU`` / ``13,394 k``      -> 正则 ✓
    ID       ``AUK-400`` / ``LRD-040``（3-3 短码）          -> 正则 ✓
    名字     中文（``废弃的古斯塔斯老巢（难度8）``）          -> 含中文 ✓
    信号     ``>`` 箭头 / 数字                               -> 剩下的都归它 ✓

列的位置、宽度变了都不怕 ✓ —— 认的是**长什么样**，不是"第几列" ✓
"""

from __future__ import annotations

import re

from .scanner import ScanRow

__all__ = ["ROW_TOL", "STATES", "TYPES", "group_rows", "parse_rows", "classify",
           "is_keep", "distance_au", "read_anomalies", "row_box", "split_distance"]

ROW_TOL = 12
"""同一行的文字块，y 差小于它就算一行 ✓"""

DIST_RE = re.compile(r"^[\d][\d.,]*(au|km|k|m)$", re.I)
DIST_PREFIX_RE = re.compile(r"^\s*(\d[\d.,]*\s*(?:au|km|k|m))(?=\D|$)", re.I)
"""距离**粘在名字前面**时切出来 ✓（``"29km皮特篡夺者*"`` -> ``("29km", "皮特篡夺者*")`` ✓）"""
ID_RE = re.compile(r"^[A-Z0-9]{3}-[A-Z0-9]{3}$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def split_distance(text: str):
    r"""把「距离」从一块文字里切出来 ✓ -> ``(距离, 剩下的名字)`` ✓；不是距离块 -> ``None`` ✓

    .. important::
       **2026-10-20 22:48 实弹**（用户："刷怪窗有怪没有识别出来" ✗）：
       总览里明明有 7 只怪 ✓，机器人却读到 0 行 ✗。现场 OCR 原文只有一块::

           29km皮特篡夺者*        <- 距离和名字被 OCR **并成一块** ✗

       老代码要求整块**正好**是 ``^\d+(au|km|k|m)$`` ✗ -> 这块不算距离 ✗ ->
       那一行被当成"表头 / 空窗提示"**整行丢掉** ✗✗（`_table_rows` 里 `if not dist: continue` ✓）。
       OCR 什么时候把两列并一块是**随机**的 ✓（同一帧放大 1.5 倍又会拆开 ✓）——
       所以不能赌切分 ✓，改成"**块以距离开头**就认" ✓。

    例::

        "29km皮特篡夺者*"   -> ("29km", "皮特篡夺者*")
        "距离"              -> None        （表头 ✗）
        "55 km"            -> ("55 km", "")  （整块就是距离 ✓ 老行为 ✓）
        "没有发现任何东西"   -> None
    """
    t = str(text).strip()
    if not t:
        return None
    if DIST_RE.match(t.replace(" ", "").replace("　", "")):
        return t, ""                       # 整块就是距离 ✓（最常见 ✓）
    m = DIST_PREFIX_RE.match(t)
    if m is None:
        return None
    return m.group(1), t[m.end():].strip()

STATES = ("废弃", "荒废", "隐秘", "隐蔽", "遗弃", "失控", "坍缩")
"""异常名的**状态前缀**（扫描器里实测出现过的 ✓）"""

TYPES = ("古斯塔斯老巢", "古斯塔斯避难所", "古斯塔斯圣坛", "古斯塔斯前线基地",
         "古斯塔斯监狱", "无人机小队", "无人机群", "艾克诺岩")
"""**类型**（长的排前面 ✓ —— 匹配"古斯塔斯老巢"要在"古斯塔斯"之前试 ✓）"""


def group_rows(items: list) -> list:
    """把 OCR 结果按 y 分行 -> ``[[(文字, 分数, 框), ...], ...]``（行内按 x 排 ✓）"""
    rows: list = []
    for it in sorted(items, key=lambda t: (t[2][1], t[2][0])):
        if rows and abs(it[2][1] - rows[-1][0][2][1]) <= ROW_TOL:
            rows[-1].append(it)
        else:
            rows.append([it])
    return [sorted(r, key=lambda t: t[2][0]) for r in rows]


def parse_rows(rows: list) -> list:
    """把"文字行"解析成异常条目 ✓"""
    out = []
    for row in rows:
        rec = {"距离": "", "ID": "", "名字": "", "信号": "", "y": row[0][2][1],
               "名字框": None}
        for text, _score, box in row:
            t = text.strip()
            flat = t.replace(" ", "")
            if not rec["距离"] and DIST_RE.match(flat):
                rec["距离"] = t
            elif not rec["ID"] and ID_RE.match(flat.upper()):
                rec["ID"] = t
            elif CJK_RE.search(t):
                rec["名字"] += t                      # 名字可能被切成两段 ✓
                b = rec["名字框"]                       # 名字文字的并集框 ✓
                rec["名字框"] = ([min(b[0], box[0]), min(b[1], box[1]),
                                  max(b[2], box[2]), max(b[3], box[3])]
                                 if b else list(box))
            else:
                rec["信号"] += t
        if rec["名字"] or rec["距离"]:
            out.append(rec)
    return out


def classify(name: str) -> dict:
    """把一个异常名拆开 ✓

        废弃的古斯塔斯老巢（难度8）
            -> {"状态": "废弃", "类型": "古斯塔斯老巢", "难度": 8, "备注": ""}

    认不出来的部分留在"备注"里 ✓（不丢信息 ✗）。
    """
    s = name.replace("（", "(").replace("）", ")")
    m = re.search(r"难度\s*(\d+)", s)
    lvl = int(m.group(1)) if m else None
    s = re.sub(r"\(?\s*难度\s*\d+\s*\)?", "", s).strip()
    state = next((x for x in STATES if s.startswith(x)), "")
    if state:
        s = s[len(state):]
    typ = next((x for x in TYPES if x in s), "")
    rest = s.replace(typ, "") if typ else s
    return {"状态": state, "类型": typ, "难度": lvl, "备注": rest}


def is_keep(c: dict, *, state: str = "废弃", kind: str = "古斯塔斯老巢") -> bool:
    """**要留的只有一种：废弃的古斯塔斯老巢** ✓（难度不限 ✓）

    用户："保留废弃老巢，其他的不保留"

    状态/类型可以在 settings 里改（``保留状态`` / ``保留类型`` ✓）
    """
    return c["状态"] == state and c["类型"] == kind


def distance_au(text: str) -> float:
    """``51.93AU`` / ``2.05 AU`` / ``13,394k`` -> 数值（排队用 ✓）

    k（千公里）和 m（米）都折算成 AU ✓，"近→远"才排得对 ✓。
    """
    t = text.replace(" ", "").replace(",", "").lower()
    m = re.match(r"^([\d.]+)(au|km|k|m)?", t)
    if not m:
        return 1e9
    try:
        n = float(m.group(1))
    except ValueError:
        return 1e9
    unit = m.group(2) or "au"
    if unit == "au":
        return n
    if unit in ("k", "km"):
        return n / 149_597_871 * (1000 if unit == "k" else 1)
    return n / 1.496e11                        # 米


AU_KM = 149_597_871.0
"""1 AU = 多少千米 ✓（EVE 用的就是这个数 ✓）"""


def distance_km(text: str) -> float:
    """``51.93AU`` / ``13,394k`` / ``12,345km`` / ``450m`` -> **千米**（认不出 = ``inf`` ✓）

    占点判定按千米比 ✓（``settings.友军距离阈值_km`` 是千米 ✓）——
    友军窗那一列可能是 ``12,345km`` 也可能是 ``3.2au``，得先统一 ✓。
    **不绕** :func:`distance_au` ✗ —— 那里面"米"用的是 1.496e11，
    转来转去会掉精度 ✓（``450m`` 变成 0.449993… ✓）。

    >>> round(distance_km("12,345km"), 1)
    12345.0
    >>> round(distance_km("450m"), 2)
    0.45
    >>> distance_km("")
    inf
    """
    t = text.replace(" ", "").replace(",", "").lower()
    m = re.match(r"^([\d.]+)(au|km|k|m)?", t)
    if not m:
        return float("inf")
    try:
        n = float(m.group(1))
    except ValueError:
        return float("inf")
    unit = m.group(2) or "au"                 # 没单位按 AU ✓（和 distance_au 一致 ✓）
    if unit == "au":
        return n * AU_KM
    if unit == "k":
        return n * 1000.0
    if unit == "km":
        return n
    return n / 1000.0                         # 米 ✓


def read_anomalies(ocr_client, img, box, *, keep_state: str = "废弃",
                   keep_type: str = "古斯塔斯老巢") -> list:
    """OCR 读扫描器的一块（``box`` = 画面坐标里的整框 ✓）-> 条目列表 ✓

    条目 = ``{距离, ID, 名字, 信号, y, 名字框, 状态, 类型, 难度, keep}`` ✓

    .. important::
       **一帧只抓一次** ✗ —— 调用方先抓一帧，再把图 + YOLO 认出的框传进来 ✓
    """
    x1, y1 = box[0], box[1]
    items = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
             for t, s, b in ocr_client.read(img, region=box)]
    out = []
    for r in parse_rows(group_rows(items)):
        if not r["距离"]:
            continue                      # 表头 / 未装配发射器 那些没有距离 ✓
        c = classify(r["名字"])
        r = dict(r)
        r.update({"状态": c["状态"], "类型": c["类型"], "难度": c["难度"],
                  "keep": is_keep(c, state=keep_state, kind=keep_type)})
        out.append(r)
    return out


def row_box(rec: dict, scanner_box, *, row_half: int = 6,
            click_x1: int = 100, click_x2: int = 380) -> ScanRow:
    """OCR 条目 -> **可点的行框** ✓

    * y 取「名字框」中心（没有就按文本顶推算 ✓）—— 行高 20px，取 ±6 稳在行内 ✓
    * x 固定在**名字列** ✓（避开最右边的「信号」箭头 —— 和 keep_and_clear 一致 ✓）
    """
    x1 = scanner_box[0]
    nb = rec.get("名字框")
    cy = (nb[1] + nb[3]) // 2 if nb else rec.get("y", 0) + 7
    return ScanRow(index=0, top=cy - row_half, bottom=cy + row_half,
                   x1=x1 + click_x1, x2=x1 + click_x2)
