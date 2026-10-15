"""autobot —— JDKEY 自动键鼠控制库。

直接通过 HID 输出报文驱动设备，不依赖官方 AutoKeyBoard.dll。
协议说明见 ``docs/protocol.md``。
"""

from __future__ import annotations

from .jdkey import (
    BODY_SIZE,
    CONTROL_USAGE,
    CONTROL_USAGE_PAGE,
    KEYS,
    KEY,
    PID,
    REPORT_ID,
    VID,
    WRITE_SIZE,
    CursorUnsupportedError,
    DeviceNotFound,
    JDKeyDevice,
    JDKeyError,
    Mode,
    Modifier,
    MouseButton,
)
from .window import (
    TRINITY_CLASS,
    EveClient,
    WindowError,
    WindowGeometry,
    find_client,
    find_eve_clients,
    find_occluders,
)
from .logs import (
    ChatLogWatcher,
    ChatMessage,
    GameLogEntry,
    GameLogWatcher,
    default_log_dir,
)
from .vision import (
    COLOR_PRESETS,
    FrameView,
    Match,
    Matcher,
    Template,
    count_color_ratio,
    find_blobs_by_hsv,
)
from .ui import (
    UiWindow,
    WindowFinder,
    derive_anchor,
)
from .softinput import (
    click_frame,
    client_point,
    post_click,
    right_click_frame,
)
from .scanner import (
    ScanRow,
    find_scan_rows,
    pick_rows,
)

__version__ = "0.1.0"

__all__ = [
    "JDKeyDevice",
    "JDKeyError",
    "DeviceNotFound",
    "CursorUnsupportedError",
    "Mode",
    "Modifier",
    "MouseButton",
    "KEY",
    "KEYS",
    "VID",
    "PID",
    "REPORT_ID",
    "BODY_SIZE",
    "WRITE_SIZE",
    "CONTROL_USAGE_PAGE",
    "CONTROL_USAGE",
    "TRINITY_CLASS",
    "EveClient",
    "WindowGeometry",
    "WindowError",
    "find_eve_clients",
    "find_client",
    "find_occluders",
    "GameLogWatcher",
    "GameLogEntry",
    "ChatLogWatcher",
    "ChatMessage",
    "default_log_dir",
    "__version__",
]
