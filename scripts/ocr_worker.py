"""OCR 独立进程 —— 转发壳子 ✓（逻辑在 :mod:`autobot.ocr_worker` ✓）

一般不用手动跑 ✓ —— ``autobot.ocr.OcrClient`` 会直接拉起包里的那份 ✓
（这个文件留着，是为了让以前引用它的地方不至于断掉 ✓）
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from autobot.ocr_worker import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
