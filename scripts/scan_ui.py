"""探针窗口扫描器：标定并定位游戏内 UI 窗口。

子命令
------
``calibrate NAME``
    标定一个窗口。把鼠标依次移到窗口的**左上角**和**右下角**，
    每次停几秒自动记录（不用按键 —— 按键要先切焦点，那一下就把鼠标弄偏了）。
    然后自动从右上角裁出锚点并存档。

``find [NAME]``
    在当前画面里找窗口，画框并存图。

``list``
    列出已标定的档案。

用法::

    uv run python scripts/scan_ui.py calibrate scanner
    uv run python scripts/scan_ui.py find
    uv run python scripts/scan_ui.py find scanner --shot full.png
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import tkinter as tk
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot import cursor  # noqa: E402
from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.ui import (  # noqa: E402
    DEFAULT_ANCHOR_INSET,
    WindowFinder,
    derive_anchor,
    find_window_buttons,
)
from autobot.vision import FrameView  # noqa: E402
from autobot.window import EveClient, find_eve_clients  # noqa: E402

SHOT_DIR = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))
PROFILE_DIR = Path(__file__).resolve().parent.parent / "ui_profiles"

BOX_W, BOX_H = 460, 96


class Prompter:
    """屏幕顶部的小浮层，用来给"把鼠标移过去"的倒计时。

    必须置顶：游戏是无边框全屏，普通窗口会被盖住，用户就看不到倒计时了。
    """

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"{BOX_W}x{BOX_H}+{(sw - BOX_W) // 2}+60")
        self.root.configure(bg="#101418")
        self.label = tk.Label(
            self.root, text="", bg="#101418", fg="#7CFC9A",
            font=("Consolas", 15), justify="center",
        )
        self.label.pack(expand=True, fill="both")

    def show(self, text: str) -> None:
        self.label.config(text=text)
        self.root.update()

    def pump(self, seconds: float) -> None:
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.root.update()
            time.sleep(0.02)

    def close(self) -> None:
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def grab_frame(client: EveClient) -> np.ndarray:
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面（窗口最小化了？）")
        time.sleep(0.3)
        return np.array(g.latest(), copy=True)


def save_view(img: np.ndarray, name: str, max_side: int = 1400) -> Path:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    h, w = img.shape[:2]
    scale = min(1.0, max_side / max(w, h))
    out = img if scale >= 1.0 else cv2.resize(
        img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA
    )
    path = SHOT_DIR / name
    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise ValueError("编码失败")
    buf.tofile(str(path))
    return path


def cmd_list(args: argparse.Namespace) -> int:
    if not (args.profiles / "ui_profiles.json").is_file():
        print(f"还没有档案目录：{args.profiles}")
        return 1
    finder = WindowFinder.load(args.profiles)
    print(f"档案目录 {args.profiles}")
    print(finder.describe())
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端窗口。")
        return 1
    client = clients[0]
    if not client.capturable:
        print(f"客户端 {client.character} 是最小化状态 —— 最小化的窗口抓不到画面，请先还原。")
        return 1

    if args.rect:
        x, y, w, h = (int(v) for v in args.rect.split(","))
        rect = (x, y, w, h)
        print(f"用命令行给的窗口矩形（画面坐标）: {rect}")
    elif args.auto:
        rect = None
    else:
        prompter = Prompter()
        try:
            prompter.show("准备标定窗口\n\n把鼠标移到目标窗口的【左上角】")
            prompter.pump(3.0)
            for n in range(5, 0, -1):
                prompter.show(f"把鼠标停在【左上角】\n{n} 秒后记录")
                prompter.pump(1.0)
            sx1, sy1 = cursor.position()
            prompter.show(f"左上角已记录\n屏幕 ({sx1}, {sy1})")
            prompter.pump(1.0)

            prompter.show("把鼠标移到目标窗口的【右下角】")
            prompter.pump(2.0)
            for n in range(5, 0, -1):
                prompter.show(f"把鼠标停在【右下角】\n{n} 秒后记录")
                prompter.pump(1.0)
            sx2, sy2 = cursor.position()
            prompter.show(f"右下角已记录\n屏幕 ({sx2}, {sy2})")
            prompter.pump(1.0)
        finally:
            prompter.close()

        # 用户给的是**屏幕坐标**，要换算成**画面坐标**
        lx1, ly1 = client.to_local(min(sx1, sx2), min(sy1, sy2))
        lx2, ly2 = client.to_local(max(sx1, sx2), max(sy1, sy2))
        rect = (lx1, ly1, lx2 - lx1, ly2 - ly1)
        print(f"屏幕 ({sx1},{sy1})-({sx2},{sy2})")
        print(f"换算成画面坐标: ({lx1},{ly1}) {rect[2]}x{rect[3]}")

    frame = grab_frame(client)
    inset = DEFAULT_ANCHOR_INSET
    if args.inset:
        inset = tuple(int(v) for v in args.inset.split(","))
    finder = WindowFinder()

    if args.auto:
        clusters = find_window_buttons(frame)
        print(f"\n自动检测窗口按钮组：找到 {len(clusters)} 组")
        for i, c in enumerate(clusters):
            print(f"  [{i}] {c}")
        if not clusters:
            print()
            print("  没检测到按钮组。EVE **只在活动窗口上**显示 ⋮▢—✕ ——")
            print("  点一下目标窗口让它变成活动窗口，再重试。")
            return 1
        cluster = clusters[min(args.pick, len(clusters) - 1)]
        size = tuple(int(v) for v in args.size.split("x"))
        print(f"  选用 [{args.pick}] {cluster}")
        anchor = finder.add_from_cluster(args.name, frame, cluster, size=size,
                                         threshold=args.threshold)
        # 立刻在**同一帧**上回找一遍，把推出来的窗口矩形显示出来核对
        hit = finder.find_best(FrameView(frame), args.name)
        rect = hit.rect if hit else (0, 0, 0, 0)
        print(f"  推出窗口矩形（画面坐标）: {rect}  回找分数 "
              f"{hit.score if hit else float('nan'):.3f}")
    else:
        anchor = finder.add_from_rect(args.name, frame, rect, inset=inset,
                                      threshold=args.threshold)

    out = finder.save(args.profiles)
    print(f"\n锚点 {anchor.shape[1]}x{anchor.shape[0]}  灰度标准差 "
          f"{cv2.cvtColor(anchor, cv2.COLOR_BGR2GRAY).std():.1f}")
    print(f"档案已存到 {out}")
    print(finder.describe())

    # 把标定结果画出来给用户核对
    marked = frame.copy()
    x, y, w, h = rect
    cv2.rectangle(marked, (x, y), (x + w, y + h), (0, 255, 0), 2)
    ax, ay = x + w - inset[0], y + inset[1]
    cv2.rectangle(marked, (ax, ay), (ax + anchor.shape[1], ay + anchor.shape[0]),
                  (0, 180, 255), 2)
    crop = marked[max(0, y - 80): y + h + 80, max(0, x - 80): x + w + 80]
    path = save_view(crop, f"calib_{args.name}.png")
    print(f"\n核对图（绿=窗口，橙=锚点）  {path}")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    if not (args.profiles / "ui_profiles.json").is_file():
        print(f"还没有档案目录：{args.profiles}\n先跑 calibrate。")
        return 1
    finder = WindowFinder.load(args.profiles)

    if args.shot:
        path = SHOT_DIR / args.shot
        frame = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if frame is None:
            print(f"读不出 {path}")
            return 1
        origin = "(来自文件)"
    else:
        clients = find_eve_clients()
        if not clients:
            print("没找到 EVE 客户端窗口。")
            return 1
        client = clients[0]
        if not client.capturable:
            print(f"客户端 {client.character} 是最小化状态，先还原。")
            return 1
        frame = grab_frame(client)
        origin = f"屏幕原点 ({client.geometry.x}, {client.geometry.y})"

    view = FrameView(frame)
    t0 = time.perf_counter()
    hits = finder.find(view, args.name, coarse=args.coarse)
    ms = (time.perf_counter() - t0) * 1000

    print(f"画面 {view.size[0]}x{view.size[1]}  {origin}")
    print(f"检索耗时 {ms:.1f}ms（coarse={args.coarse}）")
    print(f"\n找到 {len(hits)} 个窗口：")
    print(f"  {'名字':<14} {'画面矩形':<26} {'分数':<8} 锚点")
    print("  " + "-" * 66)
    for w in hits:
        print(f"  {w.name:<14} {f'({w.x},{w.y}) {w.w}x{w.h}':<26} "
              f"{w.score:.3f}    ({w.anchor_x},{w.anchor_y})")

    marked = frame.copy()
    for w in hits:
        colour = (0, 255, 0) if w.score >= 0.85 else (0, 180, 255)
        cv2.rectangle(marked, (w.x, w.y), (w.right, w.bottom), colour, 2)
        cv2.putText(marked, f"{w.name} {w.score:.2f}", (w.x + 6, w.y + 22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, colour, 2, cv2.LINE_AA)
        cv2.rectangle(marked, (w.anchor_x, w.anchor_y),
                      (w.anchor_x + 94, w.anchor_y + 26), (0, 0, 255), 1)
    path = save_view(marked, args.out)
    print(f"\n标注图  {path}")

    if not hits:
        print()
        print("没找到。常见原因：")
        print("  · 目标窗口当前**没打开**，或不在这个客户端上")
        print("  · 窗口被拖动过而画面上另有遮挡，锚点被盖住了")
        print("  · 标定用的那帧里窗口位置和现在差太多（窗口被缩放/改过宽度）")
        print("  · 标定抓到的帧里其实没有那个窗口（比如它当时已经被关掉了）")
        print()
        print("  先跑 `scan_ui.py calibrate <名字> --rect ...` 重新标定；")
        print("  或者用 `probe_view.py` 看一眼画面上到底有什么。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="探针窗口扫描器")
    ap.add_argument("--profiles", type=Path, default=PROFILE_DIR, help="档案目录")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="列出档案")
    p_list.set_defaults(func=cmd_list)

    p_cal = sub.add_parser("calibrate", help="标定一个窗口")
    p_cal.add_argument("name")
    p_cal.add_argument("--rect", default=None, help="直接给窗口矩形 x,y,w,h（画面坐标）")
    p_cal.add_argument("--auto", action="store_true",
                       help="自动检测窗口按钮组，不用指定矩形（推荐）")
    p_cal.add_argument("--pick", type=int, default=0, help="检测到多组时选第几个")
    p_cal.add_argument("--size", default="446x424",
                       help="窗口宽高 WxH（自动模式用。默认是实测的探针扫描器尺寸，"
                            "只影响\"窗口内部从哪开始算\"，不影响能否找到）")
    p_cal.add_argument("--inset", default=None, help="锚点内缩量 左,上,右,下")
    p_cal.add_argument("--threshold", type=float, default=0.75)
    p_cal.set_defaults(func=cmd_calibrate)

    p_find = sub.add_parser("find", help="在画面里找窗口")
    p_find.add_argument("name", nargs="?", default=None)
    p_find.add_argument("--shot", default=None, help="用已存的图，不重新抓屏")
    p_find.add_argument("--coarse", type=int, default=4)
    p_find.add_argument("--out", default="scan_find.png")
    p_find.set_defaults(func=cmd_find)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
