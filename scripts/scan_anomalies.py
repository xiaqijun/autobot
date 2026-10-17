"""读扫描器里的**异常列表**（OCR）—— CLI + 兼容入口 ✓

    uv run python scripts/scan_anomalies.py                    # 列出全部
    uv run python scripts/scan_anomalies.py --keep 废弃的古斯塔斯老巢
    uv run python scripts/scan_anomalies.py --json              # 机器可读
    uv run python scripts/scan_anomalies.py --save              # 出图看

解析 / 分类 / "留什么" 的规则都搬到 :mod:`autobot.anomalies` 了 ✓。

``read_list()`` 是**老入口**（``keep_and_clear`` / ``warp_to_den`` 还在用 ✓）——
新代码用客户端的 ``BotClient.read_anomalies()`` ✓

为什么换 OCR（历史 ✓）
----------------------
旧路子是键盘扫名单（Shift+Down 一路选 -> Ctrl+C 读剪贴板）：能用，但要抢焦点、
要动键鼠、一次十几秒、还得善后 ✗。OCR **不动键鼠** ✓ 1~3 秒 ✓
区域由 YOLO 现场给整框 ✓（不写死坐标 ✗）
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

from autobot.actions import grab_frame  # noqa: E402
from autobot.anomalies import (  # noqa: E402,F401  —— 老名字全部转发 ✓
    CJK_RE,
    DIST_RE,
    ID_RE,
    ROW_TOL,
    STATES,
    TYPES,
    classify,
    distance_au,
    group_rows,
    is_keep,
    parse_rows,
    read_anomalies,
)
from autobot.ocr import OcrClient  # noqa: E402
from autobot.window import find_eve_clients, restore_window  # noqa: E402
from autobot.window_detect import find_windows  # noqa: E402

try:
    import settings

    _KEEP_STATE = getattr(settings, "保留状态", "废弃")
    _KEEP_TYPE = getattr(settings, "保留类型", "古斯塔斯老巢")
except Exception:                                   # 不在 scripts 里跑也能用 ✓
    _KEEP_STATE, _KEEP_TYPE = "废弃", "古斯塔斯老巢"


def read_list(client=None, *, img=None, box=None, ocr=None) -> list:
    """（老入口 ✓）读扫描器 -> ``[{距离,ID,名字,信号,y,名字框,状态,类型,难度,keep}, ...]``

    :param ocr: 已经在跑的 :class:`~autobot.ocr.OcrClient` ✓ —— **主循环传它进来复用**
        （模型只加载一次 ✓；不给就临时起一个、读完关掉 ✓）

    .. important::
       **一帧只抓一次** ✗ —— 先把图抓下来，再交给 YOLO 和 OCR 共用 ✓
    """
    if client is None:
        clients = find_eve_clients()
        if not clients:
            return []
        client = clients[0]
        if not client.capturable:
            restore_window(client.hwnd, activate=True)
            time.sleep(1.2)
            client = find_eve_clients()[0]
    if img is None:
        img = grab_frame(client).image
    if box is None:
        wins = find_windows(img=img)
        if "scanner" not in wins:
            return []
        box = wins["scanner"]
    own = ocr is None
    if own:
        ocr = OcrClient()
    try:
        return read_anomalies(ocr, img, box,
                              keep_state=_KEEP_STATE, keep_type=_KEEP_TYPE)
    finally:
        if own:
            ocr.close()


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
        time.sleep(1.2)
        client = find_eve_clients()[0]

    # **只抓一帧** ✗
    # 实测：抓帧 -> YOLO/torch -> 再抓帧 = 访问违例（exit=-1073741819）✓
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
    keep_sel = [r for r in rows if args.keep and args.keep in r["名字"]]
    if args.json:
        print(json.dumps({"all": rows, "keep": keep_sel}, ensure_ascii=False))
    else:
        print(f"扫描器区域 ({x1},{y1})-({x2},{y2})   读到 {len(rows)} 条")
        print()
        for r in rows:
            c = classify(r["名字"])
            keep = is_keep(c, state=_KEEP_STATE, kind=_KEEP_TYPE)
            mark = "★留" if keep else "    "
            lv = f"难度{c['难度']}" if c["难度"] else "—"
            parsed = f"{c['状态'] or '—'}/{c['类型'] or '—'}/{lv}"
            print(f"  {mark} {r['距离']:<10} {r['ID']:<8} {r['名字']:<26} -> {parsed}")
        print()
        keepers = [r for r in rows
                   if is_keep(classify(r["名字"]), state=_KEEP_STATE, kind=_KEEP_TYPE)]
        keepers.sort(key=lambda r: distance_au(r["距离"]))
        print(f"  **要刷的（{_KEEP_STATE}的{_KEEP_TYPE}）：{len(keepers)} 条**（按距离 近→远 ✓）")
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
