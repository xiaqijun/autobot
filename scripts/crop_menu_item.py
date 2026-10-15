"""抓一张带右键菜单的完整帧，并裁出「清除其他结果」当模板。

为什么用模板而不是硬编码位置
----------------------------
菜单的位置会**翻边** —— 点靠近屏幕边缘时它翻到另一侧。硬编码坐标遇到翻边就点错。
而菜单项的文字是固定的，当模板匹配最稳。

菜单里各项（实测）：
    跃迁至 0 m 内 / 跃迁至 > / 朝向该处 / ── / 保存地点… / ── / 清除结果 / 清除其他结果
项高约 23~24px，分隔线额外占约 15px。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.jdkey import JDKeyDevice, MouseButton, Mode  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import drop_topmost, find_eve_clients, raise_window  # noqa: E402

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = "ui_profiles"


def grab(client) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面")
        time.sleep(0.45)
        return np.array(g.latest(), copy=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="抓带菜单的帧并裁菜单项模板")
    ap.add_argument("--row-frac", type=float, default=0.5, help="右键第几行（0~1 比例）")
    ap.add_argument("--crop", default=None,
                    help="手动指定裁模板的区域 x1,y1,x2,y2（画面坐标）")
    ap.add_argument("--name", default="clear_others.png", help="模板文件名")
    args = ap.parse_args()

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    finder = WindowFinder.load(PROFILE_DIR)
    km = JDKeyDevice()

    raise_window(client.hwnd)
    time.sleep(1.0)
    try:
        frame = grab(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(frame, win)
        idx = max(0, min(len(rows) - 1, int(len(rows) * args.row_frac)))
        target = rows[idx]
        fx, fy = target.center
        sx, sy = client.to_screen(fx, fy)
        print(f"扫描器窗口 ({win.x},{win.y})   右键第 {target.index} 行 "
              f"画面({fx},{fy}) -> 屏幕({sx},{sy})")

        km.move_to(sx, sy)
        time.sleep(0.25)
        km.click(MouseButton.RIGHT)
        time.sleep(1.2)
        after = grab(client)

        SHOTS.mkdir(parents=True, exist_ok=True)
        full = SHOTS / "menu_full.png"
        ok, buf = cv2.imencode(".png", after)
        if ok:
            buf.tofile(str(full))
        print(f"\n完整帧  {full}")

        if args.crop:
            x1, y1, x2, y2 = (int(v) for v in args.crop.split(","))
            sub = after[y1:y2, x1:x2]
            ok, buf = cv2.imencode(".png", sub)
            if not ok:
                print("编码失败")
                return 1
            out = PROFILE_DIR / args.name
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            buf.tofile(str(out))
            print(f"模板    {out}  {sub.shape[1]}x{sub.shape[0]}")
            gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
            print(f"  灰度均值 {gray.mean():.1f} 标准差 {gray.std():.1f}")
            zoom = SHOTS / ("crop_" + args.name)
            ok2, buf2 = cv2.imencode(".png", cv2.resize(
                sub, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST))
            if ok2:
                buf2.tofile(str(zoom))
            print(f"  放大核对图 {zoom}")
            print(f"  （核对一下裁的是不是「清除其他结果」那几个字）")
        else:
            print("没给 --crop，只存了完整帧。看 menu_full.png 量出菜单项的位置后重跑。")

        # 关菜单
        km.keyboard(Mode.MANUAL, 0, ["esc"])
        time.sleep(0.2)
        km.keyboard(Mode.MANUAL, 0, [])
        time.sleep(0.5)
        print("\n已发 Esc 关菜单")
        return 0
    finally:
        drop_topmost(client.hwnd)
        print("已撤销置顶")


if __name__ == "__main__":
    sys.exit(main())
