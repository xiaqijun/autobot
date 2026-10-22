"""OCR 子进程**编码必须对齐** ✓（2026-10-20 面板现场踩过 ✓）

症状（先在真机上撞到的）：

    点「预检」-> ❌ RuntimeError: ocr_worker 没回话（它挂了）
    而且 worker 的 stderr 里**一个字都没有** ✗
    「认窗」也认不出来（日志："这次没认到 —— 用界面档案里的坐标"）

真因：面板进程没设 ``PYTHONUTF8`` ✓，子进程的 stdin/stdout 就跟着系统编码
（中文 Windows = GBK）✗ -> 它吐出来的是 GBK 字节 ✓，父进程按 UTF-8 解码 ✗ ->
``UnicodeDecodeError`` ✗ -> 读线程把异常吞成 ``None`` ✗ -> 上层当成"进程死了" ✗。

修法：拉起来就带 ``-X utf8`` ✓，并且**解码失败不许伪装成"进程没了"** ✓。
"""

from __future__ import annotations

import numpy as np

from autobot.ocr import OcrClient

# 一个故意用 GBK 写 stdout 的 worker ✓（模拟"两边编码对不上" ✓）
GBK_WORKER = '''\
import sys

for line in sys.stdin:
    sys.stdout.buffer.write("NMD-768 废弃的古斯塔斯老巢".encode("gbk") + b"\\n")
    sys.stdout.flush()
'''


def test_encoding_mismatch_reports_encoding_not_death(tmp_path):
    script = tmp_path / "gbk_worker.py"
    script.write_text(GBK_WORKER, encoding="utf-8")
    stderr_log = tmp_path / "worker_stderr.log"

    ocr = OcrClient(script=script, timeout=20.0, stderr_log=stderr_log)
    try:
        img = np.zeros((40, 80, 3), dtype=np.uint8)
        try:
            ocr.read(img)
        except RuntimeError as exc:
            msg = str(exc)
            assert "编码" in msg, msg            # 说清楚是编码问题 ✓ 别说是"挂了" ✗
        else:                                    # pragma: no cover
            raise AssertionError("编码对不上却没报错")
    finally:
        ocr.close()

    log = stderr_log.read_text(encoding="utf-8")
    assert "读 worker 输出出错" in log            # 父进程这边也留了账 ✓
