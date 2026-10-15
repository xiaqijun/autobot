"""zbl 最终版测试：子进程隔离 + grab()，三状态对比。

子进程隔离是必须的 —— zbl 崩起来是原生访问违例（0xC0000005），
会把整个进程带走。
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
UNIQUE = "danzifeidudu1"

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
SW_MINIMIZE = 6
SW_SHOWNOACTIVATE = 4

CHILD = textwrap.dedent(
    """
    import sys, numpy as np
    from zbl import Capture
    name = sys.argv[1]
    try:
        with Capture(window_name=name, use_staging_texture=True) as cap:
            img = cap.grab()
    except BaseException as e:
        print("EXC", repr(e)[:140]); sys.exit(0)
    if img is None:
        print("NO-FRAME"); sys.exit(0)
    a = img[:, :, :3].astype(np.int16)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mag = float(max(((r > 200) & (g < 80) & (b > 200)).mean(),
                    ((b > 200) & (g < 80) & (r > 200)).mean()))
    uniq = len(np.unique(img[:, :, :3].reshape(-1, 3), axis=0))
    verdict = "盖板(跟随屏幕)" if mag > 0.5 else ("全黑" if a.max() == 0 else
              ("游戏画面✅" if uniq > 5000 else "内容贫乏"))
    print(f"shape={img.shape} mean={a.astype(float).mean():.1f} uniq={uniq} magenta={mag*100:.1f}% {verdict}")
    """
)


def probe(label: str, timeout: float = 20.0) -> None:
    try:
        p = subprocess.run(
            [sys.executable, "-u", "-c", CHILD, UNIQUE],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        out = (p.stdout or "").strip()
        err = (p.stderr or "").strip()
        if p.returncode != 0 and not out:
            code = p.returncode & 0xFFFFFFFF
            kind = {0xC0000005: "访问违例(崩溃)", 0xC0000409: "栈缓冲溢出"}.get(code, "异常退出")
            out = f"{kind} rc=0x{code:08X}"
        print(f"    {label:<18} {out or '无输出'}")
        if err:
            print(f"        stderr: {err[:140]}")
    except subprocess.TimeoutExpired:
        print(f"    {label:<18} 超时 {timeout}s（grab 阻塞，无帧可拿）")


def main() -> None:
    eve = wintypes.HWND(HWND)
    if not user32.IsWindow(eve):
        print("句柄无效")
        return
    was_min = bool(user32.IsIconic(eve))
    r = wintypes.RECT()
    root = None
    try:
        user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.5)
        user32.GetWindowRect(eve, ctypes.byref(r))
        print(f"匹配唯一标题片段: {UNIQUE!r}\n")

        print("① 正常显示")
        print("-" * 100)
        probe("zbl grab()")

        print()
        print("② 洋红盖板完全遮挡")
        print("-" * 100)
        root = tk.Tk()
        root.overrideredirect(True)
        root.geometry(f"{r.right - r.left}x{r.bottom - r.top}+{max(0, r.left)}+{max(0, r.top)}")
        root.configure(bg="#FF00FF")
        root.attributes("-topmost", True)
        root.update()
        time.sleep(0.8)
        print("    盖板已铺满窗口区域")
        probe("zbl grab()")
        root.destroy()
        root = None
        time.sleep(0.4)

        print()
        print("③ 最小化")
        print("-" * 100)
        user32.ShowWindow(eve, SW_MINIMIZE)
        time.sleep(1.5)
        print(f"    IsIconic={bool(user32.IsIconic(eve))}")
        probe("zbl grab()", timeout=25.0)
    finally:
        if root is not None:
            root.destroy()
        if was_min:
            user32.ShowWindow(eve, SW_MINIMIZE)
        print()
        print(f"清理完成（EVE 恢复最小化={was_min}）")


if __name__ == "__main__":
    main()
