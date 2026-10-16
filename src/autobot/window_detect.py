"""YOLO 认窗口 —— 输出每个窗口在画面里的矩形 ✓。

从 ``scripts/yolo/detect.py`` 搬进来的 ✓（那边现在只剩转发壳子 ✓）。

为什么要这个
------------
以前所有区域都是**写死的坐标** ✗ —— 那类坐标已经咬过两次（标定过期、边界切行）。
以后一律**从检测框上算区域** ✓ —— 窗口挪了、改了大小，下游全自动跟上 ✓。

两种用法
--------
* **脚本里直接用**（会在这一个进程里加载 torch ✓ 短命进程无所谓 ✓）::

      from autobot.window_detect import find_windows
      wins = find_windows()          # {"scanner": (x1,y1,x2,y2), ...}

* **长跑的主进程**（客户端用这种 ✓）::

      from autobot.window_detect import detect_windows
      wins = detect_windows()        # **子进程**跑完把 JSON 带回来 ✓

.. important::
   长跑进程**绝对不能**自己 import ultralytics/torch ✗ ——
   torch 和抓帧同进程会打架（访问违例 ✗，见 ``ocr_worker.py`` 的记录 ✓）。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
REPO_DIR = PKG_DIR.parents[1]
YOLO_DIR = REPO_DIR / "ui_profiles" / "yolo"

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly", "safespot", "drones"]
CLASS_CN = {"scanner": "扫描器", "warpwin": "跃迁窗口", "local": "本地(Local)",
            "spawn": "刷怪(总览)", "friendly": "友军(总览)", "safespot": "安全点",
            "drones": "无人机"}


def latest_model() -> Path | None:
    """找最新训好的 weights/best.pt。"""
    runs = YOLO_DIR / "runs"
    cands = sorted(runs.glob("**/weights/best.pt"), key=lambda p: p.stat().st_mtime)
    return cands[-1] if cands else None


def load_model(path: str | Path | None = None):
    """载入模型（默认找最新的 best.pt）—— **只给短命脚本用** ✓（会加载 torch ✗）"""
    from ultralytics import YOLO

    p = Path(path) if path else latest_model()
    if p is None or not Path(p).exists():
        raise SystemExit("还没有训好的模型 —— 先跑 train.py")
    return YOLO(str(p))


def find_windows(model=None, img=None, *, conf: float = 0.35, imgsz: int = 960,
                 client=None) -> dict:
    """在画面上找窗口 -> ``{类名: (x1, y1, x2, y2)}`` ✓

    同一类只取**置信度最高**的那个框 ✓（"总览"在画面上只有一个 ✓）。
    """
    if img is None:
        if __package__ in (None, ""):           # 被当脚本跑（子进程 ✓）
            from autobot.actions import grab_frame
            from autobot.window import find_eve_clients, restore_window
        else:
            from .actions import grab_frame
            from .window import find_eve_clients, restore_window

        clients = find_eve_clients()
        if not clients:
            raise SystemExit("没找到 EVE 客户端")
        client = client or clients[0]
        if not client.capturable:
            restore_window(client.hwnd, activate=True)
            time.sleep(1.2)
            client = find_eve_clients()[0]
        img = grab_frame(client).image
    if model is None:
        model = load_model()
    res = model.predict(img, conf=conf, imgsz=imgsz, device="cpu", verbose=False)[0]
    best: dict = {}
    for b in res.boxes:
        c = int(b.cls)
        name = res.names[c] if isinstance(res.names, dict) else str(c)
        cf = float(b.conf)
        xyxy = tuple(int(v) for v in b.xyxy[0].tolist())
        if name not in best or cf > best[name][0]:
            best[name] = (cf, xyxy)
    return {k: v[1] for k, v in best.items()}


def detect_windows(*, timeout: float = 240.0, conf: float = 0.35) -> dict:
    """**子进程**跑一次窗口检测 -> ``{类名: (x1,y1,x2,y2)}`` ✓

    给长跑的主进程用 ✓ —— torch 只在子进程里加载，主进程干干净净 ✓
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--json",
         "--conf", str(conf)],
        capture_output=True, text=True, encoding="utf-8", timeout=timeout,
    )
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError("窗口检测失败：" + (tail[-1] if tail else f"exit={r.returncode}"))
    return json.loads(r.stdout.strip().splitlines()[-1])


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="找窗口（YOLO）")
    ap.add_argument("--model", default="", help="模型路径（默认最新 best.pt）")
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--save", action="store_true", help="存一张画了框的图")
    ap.add_argument("--json", action="store_true", help="只输出 JSON（给别的脚本用）")
    args = ap.parse_args()

    if __package__ in (None, ""):               # 被当脚本跑（子进程 ✓）
        from autobot.actions import grab_frame
        from autobot.window import find_eve_clients, restore_window
    else:
        from .actions import grab_frame
        from .window import find_eve_clients, restore_window

    model = load_model(args.model or None)
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        client = find_eve_clients()[0]

    img = grab_frame(client).image
    wins = find_windows(model, img, conf=args.conf)

    if args.json:
        print(json.dumps(wins, ensure_ascii=False))
        return 0

    print(f"画面 {img.shape[1]}x{img.shape[0]}，找到 {len(wins)} 个窗口：")
    for name in CLASSES:
        if name in wins:
            x1, y1, x2, y2 = wins[name]
            print(f"  {CLASS_CN.get(name, name):<10} ({x1:>4d},{y1:>4d})-({x2:<4d},{y2:>4d})"
                  f"   {x2 - x1}x{y2 - y1}")
    missing = [CLASS_CN.get(c, c) for c in CLASSES if c not in wins]
    if missing:
        print(f"  ⚠️ 没找到：{'、'.join(missing)}"
              f"（窗口关了？还是模型还不认识 —— 多采几张那种情况 ✓）")

    if args.save:
        import cv2
        out = img.copy()
        for i, (name, (x1, y1, x2, y2)) in enumerate(wins.items()):
            col = [(0, 200, 255), (80, 220, 80), (255, 160, 60), (230, 90, 230)][i % 4]
            cv2.rectangle(out, (x1, y1), (x2, y2), col, 2)
            cv2.putText(out, name, (x1 + 4, max(16, y1 - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2)
        p = YOLO_DIR / "detect.png"
        cv2.imwrite(str(p), out)
        print(f"  存到 {p}")
    return 0


if __name__ == "__main__":
    # 被当普通脚本起成子进程时（detect_windows ✓）—— 先让 src/ import 得到 ✓
    if __package__ in (None, ""):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
