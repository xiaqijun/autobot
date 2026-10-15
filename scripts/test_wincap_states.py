"""实测 windows-capture（WGC 专用库）的三种窗口状态。

按 HWND 精确锁定，不会抓错窗口。子进程隔离防崩溃。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import textwrap
import time
import tkinter as tk
from ctypes import wintypes

HWND = 0x3C0882

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
SW_MINIMIZE, SW_SHOWNOACTIVATE = 6, 4

CHILD = textwrap.dedent(
    """
    import sys, threading, time
    import numpy as np
    from windows_capture import WindowsCapture

    hwnd = int(sys.argv[1])
    result = {}
    done = threading.Event()

    cap = WindowsCapture(
        cursor_capture=False,
        draw_border=False,          # 关掉 WGC 的黄框
        window_hwnd=hwnd,
        minimum_update_interval=0,
    )

    @cap.event
    def on_frame_arrived(frame, control):
        try:
            frame.convert_to_bgr()                 # 原地转换
            result["img"] = np.array(frame.frame_buffer)   # (H, W, 4)
        except Exception as e:
            result["err"] = repr(e)[:150]
        control.stop()
        done.set()

    @cap.event
    def on_closed():
        result.setdefault("closed", True)
        done.set()

    threading.Thread(target=cap.start, daemon=True).start()

    if not done.wait(8.0):
        print("TIMEOUT-无帧")
        sys.exit(0)

    if "err" in result:
        print("ERR", result["err"]); sys.exit(0)
    img = result.get("img")
    if img is None:
        print("NO-FRAME（会话被关闭）"); sys.exit(0)

    a = img[:, :, :3].astype(np.int16)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mag = float(max(((r > 200) & (g < 80) & (b > 200)).mean(),
                    ((b > 200) & (g < 80) & (r > 200)).mean()))
    uniq = len(np.unique(img[:, :, :3].reshape(-1, 3), axis=0))
    verdict = ("盖板(跟随屏幕)" if mag > 0.5 else
               ("全黑" if a.max() == 0 else
                ("游戏画面✅" if uniq > 5000 else "内容贫乏")))
    print(f"shape={img.shape} mean={a.astype(float).mean():.1f} uniq={uniq} magenta={mag*100:.1f}% {verdict}")
    """
)


def probe(label: str, timeout: float = 40.0) -> None:
    try:
        p = subprocess.run(
            [sys.executable, "-u", "-c", CHILD, str(HWND)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        out = (p.stdout or "").strip()
        err = (p.stderr or "").strip()
        if p.returncode != 0 and not out:
            code = p.returncode & 0xFFFFFFFF
            kind = {0xC0000005: "访问违例(崩溃)", 0xC0000409: "栈溢出"}.get(code, "异常退出")
            out = f"{kind} rc=0x{code:08X}"
        print(f"    {label:<16} {out or '无输出'}")
        if err:
            print(f"        stderr: {err[:150]}")
    except subprocess.TimeoutExpired:
        print(f"    {label:<16} 超时（拿不到帧）")


def main() -> None:
    eve = wintypes.HWND(HWND)
    if not user32.IsWindow(eve):
        print("句柄无效，先跑 enum_eve_windows.py")
        return
    was_min = bool(user32.IsIconic(eve))
    r = wintypes.RECT()
    root = None
    try:
        user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.5)
        user32.GetWindowRect(eve, ctypes.byref(r))

        print("① 正常显示")
        print("-" * 96)
        probe("windows-capture")

        print()
        print("② 洋红盖板完全遮挡")
        print("-" * 96)
        root = tk.Tk()
        root.overrideredirect(True)
        root.geometry(f"{r.right - r.left}x{r.bottom - r.top}+{max(0, r.left)}+{max(0, r.top)}")
        root.configure(bg="#FF00FF")
        root.attributes("-topmost", True)
        root.update()
        time.sleep(0.8)
        print("    盖板已铺满")
        probe("windows-capture")
        root.destroy()
        root = None
        time.sleep(0.4)

        print()
        print("③ 最小化")
        print("-" * 96)
        user32.ShowWindow(eve, SW_MINIMIZE)
        time.sleep(1.5)
        print(f"    IsIconic={bool(user32.IsIconic(eve))}")
        probe("windows-capture", timeout=45.0)
    finally:
        if root is not None:
            root.destroy()
        if was_min:
            user32.ShowWindow(eve, SW_MINIMIZE)
        print()
        print(f"清理完成（EVE 恢复最小化={was_min}）")


if __name__ == "__main__":
    main()
