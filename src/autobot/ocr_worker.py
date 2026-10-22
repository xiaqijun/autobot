"""OCR 工作进程 —— onnxruntime 和抓帧库在**同一进程里会打架** ✗。

一般不用手动跑 ✓ —— ``autobot.ocr.OcrClient`` 会自动拉起它 ✓
（``scripts/ocr_worker.py`` 是个转发壳子 ✓）。

这是实测出来的、最贵的一课：

    grab ✓ -> grab ✓ -> OCR ✓ -> **grab ✗ 访问违例**（exit -1073741819）

只要同一进程里**跑过一次 onnxruntime 推理**，之后的抓帧**必崩** ✗。
试过但没用 ✗：``KMP_DUPLICATE_LIB_OK=TRUE``、``cv2.setNumThreads(0)``。

协议（stdin 收一行 JSON，stdout 回一行 JSON）
--------------------------------------------
    ->  {"png": "<裁好的图片路径>"}
    <-  [["0m", 0.98, [x1, y1, x2, y2]], ...]      # 坐标是图片内的

    两段式（快路，2026-10-21 加 ✓）::

    ->  {"png": ..., "fast": true, "params": {"min_h": 10, "max_w": 300, "max_boxes": 16}}
    <-  同上

    ->  {"cmd": "quit"}

.. important::
   ``fast`` 必须在**这个子进程里**跑 ✓ —— 父进程里一旦跑 onnxruntime，
   之后的抓帧就会访问违例（见模块开头 ✓）。所以协议里给参数、这边执行 ✓。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 这个文件会被**当普通脚本**起成子进程（不是 import 进包）——
# 所以要能自己找到 src/ 再按绝对路径 import ✓
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from autobot import ocr as rr  # noqa: E402
else:
    from . import ocr as rr  # noqa: E402


def main() -> int:
    import json

    import cv2

    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        if req.get("cmd") == "quit":
            break
        if req.get("cmd") == "ping":
            # **心跳** ✓（面板每 30 秒探一次 ✓）—— 它挂了就立刻重启 ✓ 别等下一次 OCR ✗
            out.write(json.dumps({"pong": True}) + "\n")
            out.flush()
            continue
        img = cv2.imread(req["png"])
        if img is None:
            items = []
        elif req.get("fast"):
            kw = dict(req.get("params") or {})
            items = [[t, round(s, 4), list(b)]
                     for t, s, b in rr.ocr_fast(img, **kw)]
        else:
            items = [[t, round(s, 4), list(b)] for t, s, b in rr.ocr(img)]
        out.write(json.dumps(items, ensure_ascii=False) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
