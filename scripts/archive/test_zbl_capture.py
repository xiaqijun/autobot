"""实测 zbl（Windows.Graphics.Capture）在三种窗口状态下的抓取能力。

① 正常显示  ② 被纯色窗口完全遮挡  ③ 最小化
每阶段都用子进程跑，避免 Rust 侧崩溃把整个测试带走。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import textwrap
import time
import tkinter as tk
from ctypes import wintypes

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
    try:
        with Capture(window_name="EVE") as cap:
            img = cap.grab()
    except Exception as e:
        print("ERROR", repr(e)); sys.exit(2)
    a = img[:, :, :3].astype(np.int16)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mag = float(max(((r > 200) & (g < 80) & (b > 200)).mean(),
                    ((b > 200) & (g < 80) & (r > 200)).mean()))
    uniq = len(np.unique(img[:, :, :3].reshape(-1, 3), axis=0))
    print(f"shape={img.shape} mean={a.astype(float).mean():.1f} max={a.max()} uniq={uniq} magenta={mag*100:.1f}%")
    """
)


def probe(label: str) -> None:
    p = subprocess.run(
        [sys.executable, "-c", CHILD], capture_output=True, text=True, timeout=60
    )
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    if p.returncode != 0 and not out:
        print(f"    {label:<16} 子进程失败 rc={p.returncode}  {err[:120]}")
        return
    print(f"    {label:<16} {out}")
    if err:
        print(f"        stderr: {err[:160]}")


def main() -> None:
    eve = wintypes.HWND(0x3C0882)
    if not user32.IsWindow(eve):
        print("EVE 句柄无效，先跑 enum_eve_windows.py 取当前句柄")
        return

    was_min = bool(user32.IsIconic(eve))
    r = wintypes.RECT()
    root = None
    try:
        user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.2)
        user32.GetWindowRect(eve, ctypes.byref(r))
        print(f"EVE 窗口 {r.right - r.left}x{r.bottom - r.top}@{r.left},{r.top}\n")

        print("① 正常显示")
        print("-" * 96)
        probe("zbl 抓取")

        print()
        print("② 洋红纯色窗口完全遮挡")
        print("-" * 96)
        root = tk.Tk()
        root.overrideredirect(True)
        root.geometry(f"{r.right - r.left}x{r.bottom - r.top}+{max(0, r.left)}+{max(0, r.top)}")
        root.configure(bg="#FF00FF")
        root.attributes("-topmost", True)
        root.update()
        time.sleep(0.8)
        print("    盖板已铺上，屏幕该区域现在全是洋红")
        probe("zbl 抓取")
        root.destroy()
        root = None
        time.sleep(0.3)

        print()
        print("③ 最小化")
        print("-" * 96)
        user32.ShowWindow(eve, SW_MINIMIZE)
        time.sleep(1.5)
        probe("zbl 抓取")

        print()
        print("④ 速度（还原后）")
        print("-" * 96)
        user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.2)
        speed = textwrap.dedent(
            """
            import time
            from zbl import Capture
            for staging in (True, False):
                try:
                    with Capture(window_name="EVE", use_staging_texture=staging) as cap:
                        for _ in range(10): cap.grab()
                        ts = []
                        for _ in range(150):
                            t0 = time.perf_counter(); cap.grab(); ts.append(time.perf_counter()-t0)
                    ts.sort(); med = ts[len(ts)//2]
                    print(f"    use_staging_texture={staging!s:<5} 中位 {med*1000:6.2f}ms  p95 {ts[int(len(ts)*0.95)]*1000:6.2f}ms  等效 {1/med:5.0f} fps")
                except Exception as e:
                    print(f"    use_staging_texture={staging}: 失败 {e!r}")
            """
        )
        p = subprocess.run([sys.executable, "-c", speed], capture_output=True, text=True, timeout=180)
        print((p.stdout or "").strip() or f"    失败: {(p.stderr or '')[:200]}")
    finally:
        if root is not None:
            root.destroy()
        if was_min:
            user32.ShowWindow(eve, SW_MINIMIZE)
        print()
        print(f"清理完成（EVE 恢复最小化={was_min}）")


if __name__ == "__main__":
    main()
