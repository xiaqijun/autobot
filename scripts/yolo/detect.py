"""用训练好的模型**找窗口**（CLI 壳子 ✓）—— 逻辑在 :mod:`autobot.window_detect` ✓

    uv run python scripts/yolo/detect.py            # 自动用最新训好的 best.pt
    uv run python scripts/yolo/detect.py --json     # 机器可读（给别的脚本用）
    uv run python scripts/yolo/detect.py --save     # 存一张画了框的图看看

别的脚本怎么用 ✓：

    from autobot.window_detect import detect_windows   # 长跑主进程：**子进程**跑 ✓
    from autobot.window_detect import find_windows     # 短命脚本：直接跑（会加载 torch ✓）

    ⚠️ 长跑主进程里 **不要** 直接用 find_windows ✗ —— torch 和抓帧同进程
    会打架（访问违例 ✓，见 ``autobot/ocr_worker.py`` 的记录 ✓）
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))            # scripts/
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))    # src/

from autobot.window_detect import (  # noqa: E402,F401  —— 老名字全部转发 ✓
    CLASS_CN,
    CLASSES,
    YOLO_DIR,
    detect_windows,
    find_windows,
    latest_model,
    load_model,
    main,
)

if __name__ == "__main__":
    raise SystemExit(main())
