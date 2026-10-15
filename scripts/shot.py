"""抓一帧游戏画面存下来，供肉眼核对与后续分析。

为什么不直接在脚本里"猜"界面长什么样：EVE 的游戏内窗口是可拖动的，
布局也因人而异。先看一眼真实画面，再设计识别方法，比凭空写参数靠谱。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.window import find_eve_clients  # noqa: E402

OUT_DIR = os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots")


def main() -> None:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端窗口。")
        return
    c = clients[0]
    if not c.capturable:
        print(f"客户端 {c.character} 处于最小化状态，抓不到画面。")
        return

    os.makedirs(OUT_DIR, exist_ok=True)
    with WindowGrabber(c.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            print("拿不到画面")
            return
        time.sleep(0.3)
        frame = np.array(g.latest(), copy=True)

    h, w = frame.shape[:2]
    # 存两份：full.png 永远是最新的一帧（探针工具默认读它），
    # 另外按时间戳留一份历史 —— 游戏 UI 随时会变，
    # 上一帧里有的窗口这一帧可能就没了，不存历史就没法回头分析。
    latest = os.path.join(OUT_DIR, "full.png")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    history = os.path.join(OUT_DIR, f"full_{stamp}.png")
    for path in (latest, history):
        ok, buf = cv2.imencode(".png", frame)
        if not ok:
            raise ValueError("PNG 编码失败")
        buf.tofile(path)

    # 历史帧只留最近 20 张，免得越堆越多
    olds = sorted(Path(OUT_DIR).glob("full_*.png"), key=lambda p: p.stat().st_mtime)
    for stale in olds[:-20]:
        stale.unlink(missing_ok=True)

    # 缩放版便于查看（长边 1400）
    scale = 1400 / max(w, h)
    small = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    small_path = os.path.join(OUT_DIR, "view.png")
    cv2.imwrite(small_path, small)

    print(f"窗口 0x{c.hwnd:08X}  角色 {c.character}")
    print(f"画面 {w}x{h}")
    print(f"  最新图  {latest}")
    print(f"  历史图  {os.path.basename(history)}")
    print(f"  查看图  {small_path}  ({small.shape[1]}x{small.shape[0]})")
    print(f"  画面原点 = ({c.geometry.x}, {c.geometry.y})  (H, W) = {frame.shape[:2]}")

    # 顺便报一下整体亮度分布，判断是不是黑屏/菜单遮罩
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    print(f"  灰度 均值={gray.mean():.1f} 标准差={gray.std():.1f} "
          f"最亮={int(gray.max())} 最暗={int(gray.min())}")


if __name__ == "__main__":
    main()
