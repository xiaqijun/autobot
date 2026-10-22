"""OCR 子进程**挂一次就自动重试** ✓（2026-10-20 预检现场踩过 ✓）

那天点「预检」，`read_anomalies` 报 `ocr_worker 没回话（它挂了）` ✗ ——
重启面板后同样的读连做 3 次都正常 ✓，说明是**偶发** ✓。
以前偶发一次就毁掉整轮 ✗，现在：杀掉重启 -> **重试一次** ✓ 才抛错 ✓。
"""

from __future__ import annotations

import numpy as np

from autobot.ocr import OcrClient

# 一个"第一次启动就死、第二次正常"的假 worker ✓（用 marker 文件跨进程记状态 ✓）
WORKER = '''\
import json, os, sys

here = os.path.dirname(os.path.abspath(__file__))
marker = os.path.join(here, "seen")
if not os.path.exists(marker):
    open(marker, "w").close()
    sys.exit(3)                      # 第一次：假装加载模型时崩了 ✗

for line in sys.stdin:
    json.loads(line)
    print(json.dumps([["NMD-768", 0.93, [10, 20, 60, 32]]]), flush=True)
'''


def test_worker_death_is_retried_once(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(WORKER, encoding="utf-8")
    stderr_log = tmp_path / "worker_stderr.log"

    ocr = OcrClient(script=script, timeout=20.0, stderr_log=stderr_log)
    try:
        img = np.zeros((40, 80, 3), dtype=np.uint8)
        items = ocr.read(img)                     # 第一次死 -> 重启 -> 第二次成 ✓
        assert items and items[0][0] == "NMD-768"
    finally:
        ocr.close()

    text = stderr_log.read_text(encoding="utf-8")
    assert "worker 启动" in text                  # 每次起进程都留了时间戳 ✓


def test_worker_death_twice_still_raises(tmp_path):
    """两次都死 -> 抛错 ✓（不能无限重试卡住主循环 ✗）"""
    script = tmp_path / "dead_worker.py"
    script.write_text("import sys\nsys.exit(4)\n", encoding="utf-8")

    ocr = OcrClient(script=script, timeout=20.0,
                    stderr_log=tmp_path / "e.log")
    try:
        img = np.zeros((40, 80, 3), dtype=np.uint8)
        try:
            ocr.read(img)
        except RuntimeError as exc:
            assert "ocr_worker" in str(exc)
        else:                                     # pragma: no cover
            raise AssertionError("两次都死却没抛错")
    finally:
        ocr.close()
