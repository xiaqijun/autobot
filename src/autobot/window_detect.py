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
import os
import subprocess
import sys
import time
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
REPO_DIR = PKG_DIR.parents[1]
YOLO_DIR = REPO_DIR / "ui_profiles" / "yolo"

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly", "safespot", "drones",
           "prod"]
CLASS_CN = {"scanner": "扫描器", "warpwin": "跃迁窗口", "local": "本地(Local)",
            "spawn": "刷怪(总览)", "friendly": "友军(总览)", "safespot": "安全点",
            "drones": "无人机", "prod": "生产（残骸）"}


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


LOW_CONF = {"friendly": 0.05, "prod": 0.02}
"""个别类**放低门槛** ✓ —— 这些窗的样子模型还没学牢 ✗

实测（2026-10-20）：conf 0.35 时
    * 友军 ~0.08（放到 0.05 才出来 ✓）
    * **生产（空窗）~0.05** ✗（空窗"没有发现任何东西"的样子没学 ✓ —— 放到 0.04 ✓
      同时真正的刷怪/友军是 0.98 ✓，每类取**最高分** ✓ 不会被冒名顶替 ✓）
先低门槛捞着用 ✓；等样本攒够重训之后，这些可以删掉 ✓
"""


def find_windows(model=None, img=None, *, conf: float = 0.35, imgsz: int = 960,
                 client=None) -> dict:
    """在画面上找窗口 -> ``{类名: (x1, y1, x2, y2)}`` ✓

    同一类只取**置信度最高**的那个框 ✓（"总览"在画面上只有一个 ✓）。
    门槛**每类可不同** ✓（见 :data:`LOW_CONF` ✓）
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
    low = min([conf] + list(LOW_CONF.values()))
    res = model.predict(img, conf=low, imgsz=imgsz, device="cpu", verbose=False)[0]
    best: dict = {}
    for b in res.boxes:
        c = int(b.cls)
        name = res.names[c] if isinstance(res.names, dict) else str(c)
        cf = float(b.conf)
        if cf < LOW_CONF.get(name, conf):      # 每类各自的门槛 ✓（友军 0.05 ✓ 其余 0.35 ✓）
            continue
        xyxy = tuple(int(v) for v in b.xyxy[0].tolist())
        if xyxy[2] - xyxy[0] < 20 or xyxy[3] - xyxy[1] < 20:
            continue                            # 压扁的鬼框（高度 0 之类 ✗）直接丢 ✓
        if name not in best or cf > best[name][0]:
            best[name] = (cf, xyxy)
    return {k: v[1] for k, v in best.items()}


class _WindowServer:
    """常驻找窗进程（stdin/stdout 各一行 JSON ✓）—— 模型**只加载一次** ✓

    用户："不能预热Yolo嘛" ✓ —— 就是这个：第一次启动 ~10 秒（加载 torch+模型 ✗），
    之后每次认窗 **1~2 秒** ✓（不用再冷启动 ✓）。
    """

    def __init__(self) -> None:
        self._p = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )

    def _restart(self) -> None:
        try:
            if self._p.stdin:
                self._p.stdin.close()
        except Exception:
            pass
        try:
            self._p.kill()
        except Exception:
            pass
        self._p = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )

    def detect(self, img, *, timeout: float = 90.0) -> dict:
        import queue as _queue
        import tempfile
        import threading
        import time

        import cv2

        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            cv2.imwrite(tmp, img)
            assert self._p.stdin is not None and self._p.stdout is not None
            self._p.stdin.write(json.dumps({"png": tmp}) + "\n")
            self._p.stdin.flush()
            q: _queue.Queue = _queue.Queue()

            def _read() -> None:
                # 服务器偶尔吐**非 JSON 的行** ✗（横幅/警告 ✗）——
                # 一直读到"能 json.loads 起来"的那一行为止 ✓
                # （老毛病：混进一行就卡死、只能退回慢兜底 ✗）
                try:
                    while True:
                        raw = self._p.stdout.readline()
                        if not raw:
                            q.put(None)              # 进程没了 ✗
                            return
                        s = raw.strip()
                        if not s:
                            continue
                        try:
                            json.loads(s)
                        except ValueError:
                            continue                 # 横幅/警告 -> 丢掉继续读 ✓
                        q.put(s)
                        return
                except Exception:
                    q.put(None)

            threading.Thread(target=_read, daemon=True).start()
            try:
                line = q.get(timeout=timeout)
            except _queue.Empty:
                self._restart()
                raise RuntimeError(f"找窗进程超过 {timeout:g} 秒没回话 —— 已重启 ✓")
            if not line:
                self._restart()
                raise RuntimeError("找窗进程没回话（它挂了）—— 已重启 ✓")
            return json.loads(line)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass


_SERVER: _WindowServer | None = None


def detect_windows(img=None, *, fresh: bool = False, timeout: float = 90.0,
                   conf: float = 0.35) -> dict:
    """**常驻子进程**找窗 -> ``{类名: (x1,y1,x2,y2)}`` ✓

    第一次调用启动进程 + 加载模型（~10 秒 ✗ 一次 ✓），之后每次 **1~2 秒** ✓
    （用户："再刷一下状态识别速度很慢" / "不能预热Yolo嘛" ✓）

    图像在主进程抓（``grab_frame`` ✓ 不碰 torch ✓），存成临时 png 发给它认 ✓
    """
    global _SERVER
    if fresh and _SERVER is not None:
        _SERVER._p.kill()
        _SERVER = None
    if img is None:
        from .actions import grab_frame
        from .window import find_eve_clients, restore_window

        clients = find_eve_clients()
        if not clients:
            raise SystemExit("没找到 EVE 客户端")
        client = clients[0]
        if not client.capturable:
            restore_window(client.hwnd, activate=True)
            time.sleep(1.2)
            client = find_eve_clients()[0]
        img = grab_frame(client).image
    if _SERVER is None:
        _SERVER = _WindowServer()
    try:
        return _SERVER.detect(img, timeout=timeout)
    except RuntimeError:
        # 常驻进程万一不灵 ✗ -> 退回"一次性子进程"的老路 ✓（慢但稳 ✓）
        return _detect_once()


def _detect_once() -> dict:
    """一次性子进程找窗（老路子 ✓ —— 常驻失败时的兜底 ✓）"""
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=240.0,
    )
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError("窗口检测失败：" + (tail[-1] if tail else f"exit={r.returncode}"))
    return json.loads(r.stdout.strip().splitlines()[-1])


def _serve() -> int:
    """常驻模式：读一行 ``{"png": 路径}`` -> 回一行结果 ✓"""
    import cv2
    import numpy as np                       # （serve 才用到 ✓ 主进程不碰 ✗）

    # 加载 torch/模型时 ultralytics 会往 **stdout** 打横幅 ✗ ——
    # 可 stdout 是**协议通道** ✓（一行一个 JSON ✓），混进横幅客户端就解析不了 ✗。
    # 加载期间把 stdout 引到 stderr ✓（加载完再还原 ✓）
    real_out = sys.stdout
    sys.stdout = sys.stderr
    try:
        model = load_model(None)
    finally:
        sys.stdout = real_out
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
        img = cv2.imdecode(np.fromfile(req["png"], dtype=np.uint8),
                           cv2.IMREAD_COLOR)
        if img is None:
            out = {}
        else:
            out = find_windows(model, img)
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


def main() -> int:
    if "--serve" in sys.argv:               # 常驻找窗模式（detect_windows 拉起它 ✓）
        return _serve()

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
