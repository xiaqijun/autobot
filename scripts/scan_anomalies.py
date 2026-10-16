"""读扫描器里的**异常列表**（OCR）—— 取代"键盘扫名单 + 剪贴板"那条路 ✓。

    uv run python scripts/scan_anomalies.py                    # 列出全部
    uv run python scripts/scan_anomalies.py --keep 废弃的古斯塔斯老巢
    uv run python scripts/scan_anomalies.py --json              # 机器可读
    uv run python scripts/scan_anomalies.py --save              # 出图看

用户："接下来重新做异常扫描，使用OCR"

为什么换 OCR
------------
旧路子是**键盘扫名单**：点进列表 -> Shift+Down 一路选 -> Ctrl+C -> 读剪贴板 ✓
能用 ✓ 但：

    * 要抢焦点、要动键盘 ✗（拟人化最怕这个 ✓）
    * 一次十几秒（基本都是故意的拟人延迟 ✓）
    * 还得善后（清选择、把光标停回去 ✓）

OCR 路子 ✓：

    * **不动键盘、不点鼠标** ✓ —— 纯读屏 ✓
    * 1~3 秒 ✓
    * 扫描器区域由 YOLO **现场量**（整框 ✓）—— 不写死坐标 ✗✓✓✓

列怎么认（不写死列坐标 ✗）
--------------------------
    距离     `2.05 AU` / `50.90 AU` / `13,394 k`      -> 正则 ✓
    ID       `AUK-400` / `LRD-040`（3-3 短码）        -> 正则 ✓
    名字     中文（`废弃的古斯塔斯老巢（难度8）`）      -> 含中文 ✓
    信号     `>` 箭头 / 数字                           -> 剩下的都归它 ✓

列的位置、宽度变了都不怕 ✓ —— 认的是**长什么样**，不是"第几列" ✓
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "yolo"))
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

from detect import find_windows  # noqa: E402
from rapid_read import OcrClient  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.window import find_eve_clients, restore_window  # noqa: E402

ROW_TOL = 12
"""同一行的文字块，y 差小于它就算一行 ✓。"""

DIST_RE = re.compile(r"^[\d][\d.,]*(au|km|k|m)$", re.I)
ID_RE = re.compile(r"^[A-Z0-9]{3}-[A-Z0-9]{3}$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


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


STATES = ("废弃", "荒废", "隐秘", "隐蔽", "遗弃", "失控", "坍缩")
"""异常名的**状态前缀**（扫描器里实测出现过的 ✓）。"""

TYPES = ("古斯塔斯老巢", "古斯塔斯避难所", "古斯塔斯圣坛", "古斯塔斯前线基地",
         "古斯塔斯监狱", "无人机小队", "无人机群", "艾克诺岩")
"""**类型**（长的排前面 ✓ —— 匹配"古斯塔斯老巢"要在"古斯塔斯"之前试 ✓）。"""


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


def is_keep(c: dict) -> bool:
    """**要留的只有一种：废弃的古斯塔斯老巢** ✓（难度不限 ✓）

    用户："保留废弃老巢，其他的不保留"
    """
    return c["状态"] == "废弃" and c["类型"] == "古斯塔斯老巢"


def distance_au(text: str) -> float:
    """``51.93AU`` / ``2.05 AU`` / ``13,394k`` -> 数值（排队用 ✓）

    k（千公里）和 m（米）都折算成 AU ✓，这样"近→远"排得对 ✓。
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


def read_list(client=None, *, img=None, box=None, ocr=None) -> list:
    """给别的脚本用的入口：读扫描器 -> ``[{距离,ID,名字,信号,状态,类型,难度,keep,名字框}, ...]``

    :param ocr: 已经在跑的 :class:`~rapid_read.OcrClient` ✓ —— **主循环传它进来复用**
        （模型只加载一次 ✓；不给就临时起一个、读完关掉 ✓ 每次要重载好几秒 ✗）

    .. important::
       **一帧只抓一次** ✗ —— 实测"抓帧 -> YOLO -> 再抓帧"= 访问违例 ✓
       所以先把图抓下来，再交给 YOLO 和 OCR 共用 ✓
    """
    if client is None:
        clients = find_eve_clients()
        if not clients:
            return []
        client = clients[0]
        if not client.capturable:
            restore_window(client.hwnd, activate=True)
            import time as _time
            _time.sleep(1.2)
            client = find_eve_clients()[0]
    if img is None:
        img = grab_frame(client).image
    if box is None:
        wins = find_windows(img=img)
        if "scanner" not in wins:
            return []
        box = wins["scanner"]
    x1, y1 = box[0], box[1]
    own = ocr is None
    if own:
        ocr = OcrClient()
    try:
        items = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
                 for t, s, b in ocr.read(img, region=box)]
    finally:
        if own:
            ocr.close()

    out = []
    for r in parse_rows(group_rows(items)):
        if not r["距离"]:
            continue                      # 表头 / 未装配发射器 那些没有距离 ✓
        c = classify(r["名字"])
        r = dict(r)
        r.update({"状态": c["状态"], "类型": c["类型"], "难度": c["难度"],
                  "keep": is_keep(c)})
        out.append(r)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="OCR 读扫描器异常列表")
    ap.add_argument("--keep", default="", help="只列出名字里含它的（如 废弃的古斯塔斯老巢）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--save", action="store_true", help="出图（框出解析到的行）")
    ap.add_argument("--region", default="", help="不用 YOLO，直接给 x1,y1,x2,y2")
    args = ap.parse_args()

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        restore_window(client.hwnd, activate=True)
        import time
        time.sleep(1.2)
        client = find_eve_clients()[0]

    # **只抓一帧** ✗
    # 实测：抓帧 -> YOLO/torch -> 再抓帧 = 访问违例（exit=-1073741819）✓
    # 和之前那条"抓帧 -> onnxruntime -> 再抓帧"是同一个病 ✓
    # 正确顺序：抓一帧 -> YOLO 认窗 -> OCR -> 全都用这一帧 ✓
    img = grab_frame(client).image

    if args.region:
        box = tuple(int(v) for v in args.region.split(","))
    else:
        wins = find_windows(img=img)
        if "scanner" not in wins:
            print(f"没找到扫描器窗口（认到的是 {sorted(wins)}）")
            return 1
        box = wins["scanner"]
    x1, y1, x2, y2 = box
    ocr = OcrClient()
    try:
        items = [(t, s, (b[0] + x1, b[1] + y1, b[2] + x1, b[3] + y1))
                 for t, s, b in ocr.read(img, region=box)]
    finally:
        ocr.close()

    rows = parse_rows(group_rows(items))
    keep = [r for r in rows if args.keep and args.keep in r["名字"]]
    if args.json:
        print(json.dumps({"all": rows, "keep": keep}, ensure_ascii=False))
    else:
        print(f"扫描器区域 ({x1},{y1})-({x2},{y2})   读到 {len(rows)} 条")
        print()
        n_keep = 0
        for r in rows:
            c = classify(r["名字"])
            keep = is_keep(c)
            n_keep += 1 if keep else 0
            mark = "★留" if keep else "    "
            lv = f"难度{c['难度']}" if c["难度"] else "—"
            parsed = f"{c['状态'] or '—'}/{c['类型'] or '—'}/{lv}"
            print(f"  {mark} {r['距离']:<10} {r['ID']:<8} {r['名字']:<26} -> {parsed}")
        print()
        keepers = [r for r in rows if is_keep(classify(r["名字"]))]
        keepers.sort(key=lambda r: distance_au(r["距离"]))
        print(f"  **目标（废弃的古斯塔斯老巢）：{len(keepers)} 条**（按距离 近→远 ✓）")
        print()
        for i, r in enumerate(keepers):
            flag = "★最近" if i == 0 else "     "
            print(f"    {flag} {r['距离']:<10} {r['ID']:<8} {r['名字']}")
        if args.keep:
            hit = [r for r in rows if args.keep in r["名字"]]
            print(f"  （另：名字含「{args.keep}」的 {len(hit)} 条）")

    if args.save:
        import cv2
        out = img.copy()
        cv2.rectangle(out, (x1, y1), (x2, y2), (0, 200, 255), 2)
        for text, _s, b in items:
            cv2.rectangle(out, (b[0], b[1]), (b[2], b[3]), (80, 220, 80), 1)
        p = Path("ui_profiles/yolo/scan.png")
        cv2.imwrite(str(p), out)
        print(f"\n图：{p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
