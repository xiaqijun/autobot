"""OCR 独立进程 —— 因为 onnxruntime 和抓帧库在**同一进程里会打架** ✗。

一般不用手动跑（``rapid_read.OcrClient`` 会自动拉起它）。

为什么非要有这个
----------------
这是实测出来的、最贵的一课：

    grab ✓ -> grab ✓ -> OCR ✓ -> **grab ✗ 访问违例**（exit -1073741819）

只要同一进程里**跑过一次 onnxruntime 推理**，之后的抓帧**必崩** ✗。
试过但没用 ✗：``KMP_DUPLICATE_LIB_OK=TRUE``、``cv2.setNumThreads(0)``。
（典型症状：抓帧和 onnxruntime 各自拖着一份 OpenMP，谁先跑谁把对方送走 ✗）

所以 OCR 必须**单独关一个进程** ✓：
* 模型只加载一次（不用每次等 5 秒 ✓）
* 它那边崩，也崩不到抓帧/点击这边 ✓

协议（stdin 收一行 JSON，stdout 回一行 JSON）
--------------------------------------------
    ->  {"png": "<裁好的图片路径>"}
    <-  [["0m", 0.98, [x1, y1, x2, y2]], ...]      # 坐标是图片内的
    ->  {"cmd": "quit"}
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))


def main() -> int:
    import cv2

    import rapid_read as rr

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
        img = cv2.imread(req["png"])
        if img is None:
            items = []
        else:
            items = [[t, round(s, 4), list(b)] for t, s, b in rr.ocr(img)]
        out.write(json.dumps(items, ensure_ascii=False) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
