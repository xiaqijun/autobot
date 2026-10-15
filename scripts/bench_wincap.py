"""windows-capture 性能实测：持续帧率、取帧延迟、dirty_region 效果。"""

from __future__ import annotations

import ctypes
import statistics
import subprocess
import sys
import textwrap
import time
from ctypes import wintypes

HWND = 0x3C0882

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]

CHILD = textwrap.dedent(
    """
    import sys, threading, time
    import numpy as np
    from windows_capture import WindowsCapture

    hwnd = int(sys.argv[1])
    interval = int(sys.argv[2])       # minimum_update_interval
    dirty = sys.argv[3] == "1"
    seconds = float(sys.argv[4])

    stamps = []
    stop = threading.Event()
    ready = threading.Event()

    cap = WindowsCapture(
        cursor_capture=False,
        draw_border=False,
        window_hwnd=hwnd,
        minimum_update_interval=interval,
        dirty_region=dirty,
    )

    @cap.event
    def on_frame_arrived(frame, control):
        stamps.append(time.perf_counter())
        ready.set()
        if stop.is_set():
            control.stop()

    @cap.event
    def on_closed():
        stop.set()

    threading.Thread(target=cap.start, daemon=True).start()
    if not ready.wait(8):
        print("TIMEOUT-无帧"); sys.exit(0)

    time.sleep(seconds)
    stop.set()
    time.sleep(0.3)

    if len(stamps) < 2:
        print(f"只拿到 {len(stamps)} 帧"); sys.exit(0)
    dts = [stamps[i] - stamps[i-1] for i in range(1, len(stamps))]
    dts.sort()
    fps = len(stamps) / (stamps[-1] - stamps[0])
    med = dts[len(dts)//2] * 1000
    p95 = dts[int(len(dts)*0.95)] * 1000
    print(f"帧数={len(stamps):5d}  帧率={fps:6.1f}fps  帧间隔 中位={med:6.2f}ms  p95={p95:6.2f}ms")
    """
)


def run(label: str, interval: int, dirty: bool, seconds: float = 3.0) -> None:
    try:
        p = subprocess.run(
            [sys.executable, "-u", "-c", CHILD, str(HWND), str(interval),
             "1" if dirty else "0", str(seconds)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=45,
        )
        out = (p.stdout or "").strip() or f"无输出 {(p.stderr or '')[:120]}"
        print(f"    {label:<34} {out}")
    except subprocess.TimeoutExpired:
        print(f"    {label:<34} 超时")


def main() -> None:
    eve = wintypes.HWND(HWND)
    if not user32.IsWindow(eve):
        print("句柄无效")
        return
    was_min = bool(user32.IsIconic(eve))
    try:
        user32.ShowWindow(eve, 4)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.5)
        print("windows-capture 性能（EVE 窗口 1922x1041）\n")
        run("不限速 (minimum_update_interval=0)", 0, False)
        run("限 60fps (interval=16)", 16, False)
        run("限 30fps (interval=33)", 33, False)
        print()
        run("不限速 + dirty_region=True", 0, True)
        run("限 60fps + dirty_region=True", 16, True)
    finally:
        if was_min:
            user32.ShowWindow(eve, 6)
        print()
        print(f"清理完成（EVE 恢复最小化={was_min}）")


if __name__ == "__main__":
    main()
