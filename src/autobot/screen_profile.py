"""界面档案 —— **通用格式** ✓（一个客户端一份 ✓ JSON ✓ 坐标归一化 ✓）

为什么归一化
------------
同一个客户端换了分辨率 / 窗口大小，档案**照样能用** ✓：
存的是"占画面宽高的比例" ✓，用时 × 当前画面尺寸 ✓。
不同客户端各一份 ✓（角色名从窗口标题 ``EVE - <角色名>`` 读 ✓）——
所以**窗口摆得不一样也没关系** ✓。

文件位置：``ui_profiles/profiles/<角色名>.json``

格式（v1）::

    {
      "version": 1,
      "character": "danzifeidudu1",
      "viewport": [1920, 1032],
      "coords": "normalized",
      "windows": {
        "scanner": [0.1177, 0.0213, 0.3672, 0.4903],
        ...
      },
      "regions": {
        "hud_state": [0.4479, 0.6977, 0.5625, 0.7849],
        "hud_speed": [0.4844, 0.9409, 0.5208, 0.9690],
        "lock_icon": [0.8021, 0.0252, 0.9010, 0.2229],
        "hostile":   [0.6619, 0.5203, 0.8255, 0.7422]
      },
      "keybinds": {},
      "notes": "",
      "updated": "2026-10-20T01:30:00"
    }

* ``windows`` = YOLO 认出来的窗口框 ✓（预检/认窗后自动写 ✓）
* ``regions`` = 固定读取区（HUD 状态、速度、锁定图标、敌对窗 ✓）
* ``coords`` 固定为 ``"normalized"`` ✓ —— 老档案没有这个字段也按归一化读 ✓
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["PROFILE_VERSION", "ScreenProfile", "profile_path"]

PROFILE_VERSION = 1
"""档案格式版本 ✓ —— 以后改结构就 +1，读的时候按版本兼容 ✓"""


def profile_path(base_dir: Path, character: str) -> Path:
    """``ui_profiles/profiles/<角色名>.json`` ✓（文件名里去掉非法字符 ✓）"""
    safe = re.sub(r"[^0-9A-Za-z_.\-\u4e00-\u9fff]+", "_", (character or "default").strip())
    return Path(base_dir) / "profiles" / f"{safe or 'default'}.json"


Rect = tuple[int, int, int, int]
_Normalized = list[float]


@dataclass
class ScreenProfile:
    """一份界面档案 ✓（坐标存**比例** ✓，取用时换算成当前画面的像素 ✓）"""

    path: Path
    character: str = ""
    viewport: tuple[int, int] = (1920, 1032)
    windows: dict[str, _Normalized] = field(default_factory=dict)
    regions: dict[str, _Normalized] = field(default_factory=dict)
    keybinds: dict[str, str] = field(default_factory=dict)
    notes: str = ""

    # ---------------- 读 / 写 ----------------

    @classmethod
    def load(cls, path: Path, *, character: str = "",
             viewport: tuple[int, int] | None = None) -> "ScreenProfile":
        """读档案 ✓ —— 没有/坏了都返回空档案 ✓（不抛错 ✗ 机器人照常跑 ✓）"""
        p = Path(path)
        data: dict = {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        vp = tuple(data.get("viewport") or ()) or tuple(viewport or (1920, 1032))
        if len(vp) != 2 or not all(isinstance(v, (int, float)) and v > 0 for v in vp):
            vp = tuple(viewport or (1920, 1032))
        prof = cls(
            path=p,
            character=str(data.get("character") or character or ""),
            viewport=(int(vp[0]), int(vp[1])),
            windows={str(k): [float(x) for x in v]
                     for k, v in (data.get("windows") or {}).items()
                     if isinstance(v, (list, tuple)) and len(v) == 4},
            regions={str(k): [float(x) for x in v]
                     for k, v in (data.get("regions") or {}).items()
                     if isinstance(v, (list, tuple)) and len(v) == 4},
            keybinds={str(k): str(v) for k, v in (data.get("keybinds") or {}).items()},
            notes=str(data.get("notes") or ""),
        )
        return prof

    def save(self) -> None:
        """写档案 ✓（目录自动建 ✓；失败就静默 ✗ —— 不影响主流程 ✓）"""
        data = {
            "version": PROFILE_VERSION,
            "character": self.character,
            "viewport": list(self.viewport),
            "coords": "normalized",
            "windows": self.windows,
            "regions": self.regions,
            "keybinds": self.keybinds,
            "notes": self.notes,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
        except OSError:
            pass

    # ---------------- 坐标换算 ----------------

    def set_viewport(self, width: int, height: int) -> None:
        """更新当前画面尺寸 ✓（换分辨率后比例不用改 ✓）"""
        if width > 0 and height > 0:
            self.viewport = (int(width), int(height))

    def rect(self, group: str, name: str) -> Rect | None:
        """取一个框（**当前分辨率的像素** ✓）—— 没有 -> ``None`` ✓"""
        vals = (self.windows if group == "windows" else self.regions).get(name)
        if not vals or len(vals) != 4:
            return None
        w, h = self.viewport
        x1, y1, x2, y2 = vals
        out = (int(round(x1 * w)), int(round(y1 * h)),
               int(round(x2 * w)), int(round(y2 * h)))
        if out[2] <= out[0] or out[3] <= out[1]:
            return None
        return out

    def set_rect(self, group: str, name: str, rect: Rect) -> None:
        """存一个框（**像素 -> 比例** ✓）"""
        w, h = self.viewport
        if w <= 0 or h <= 0:
            return
        x1, y1, x2, y2 = (float(v) for v in rect)
        vals = [round(x1 / w, 5), round(y1 / h, 5),
                round(x2 / w, 5), round(y2 / h, 5)]
        if group == "windows":
            self.windows[name] = vals
        else:
            self.regions[name] = vals
