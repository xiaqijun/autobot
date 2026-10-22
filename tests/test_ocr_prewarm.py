"""OCR 预热 ✓（2026-10-20 提速：冷启动那 2.5 秒压到后台去 ✓）

面板启动时就把模型加载好 ✓ —— 用户点「预检」时只要 ~0.9 秒 ✓。
预热线程和 ``read`` 共用一把锁 ✓（worker 的管道一次只能跑一个请求 ✗）。
"""

from __future__ import annotations

import numpy as np

from autobot.ocr import OcrClient

ECHO = '''\
import json, sys
for line in sys.stdin:
    json.loads(line)
    print(json.dumps([["ok", 0.9, [0, 0, 5, 5]]]), flush=True)
'''


def test_prewarm_then_read(tmp_path):
    script = tmp_path / "echo.py"
    script.write_text(ECHO, encoding="utf-8")
    ocr = OcrClient(script=script, timeout=20.0,
                    stderr_log=tmp_path / "e.log")
    try:
        ocr.prewarm()                            # 后台先跑一发 ✓
        items = ocr.read(np.zeros((40, 80, 3), np.uint8))
        assert items and items[0][0] == "ok"
    finally:
        ocr.close()


def test_prewarm_survives_dead_worker(tmp_path):
    """worker 一进来就死 -> 预热不许抛 ✗（预热是"锦上添花" ✓）"""
    script = tmp_path / "dead.py"
    script.write_text("import sys\nsys.exit(5)\n", encoding="utf-8")
    ocr = OcrClient(script=script, timeout=20.0, stderr_log=tmp_path / "e.log")
    try:
        ocr.prewarm()
        ocr._wait_warm()                         # 不抛 ✓（后台线程里的异常被吞掉 ✓）
    finally:
        ocr.close()
