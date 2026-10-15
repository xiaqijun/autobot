"""zbl 三种窗口状态的严格测试（按句柄锁定，绝不错配窗口）。

用 try_grab() 非阻塞轮询，避免 grab() 永久阻塞。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import textwrap
import time
import tkinter as tk
from ctypes import wintypes

from test_zbl_handle_format import HWND

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
SW_MINIMIZE = 6
SW_SHOWNOACTIVATE = 4

CHILD = textwrap.dedent(
    """
    import sys, time, numpy as np
    from zbl import Capture
    hwnd = int(sys.argv[1])
    wait = float(sys.argv[2])
    try:
        cap = Capture(window_handle=hwnd, use_staging_texture=True, is_border_required=False)
    except Exception as e:
        print("INIT-FAIL", repr(e)[:140]); sys.exit(0)
    deadline = time.time() + wait
    frames = 0
    img = None
    while time.time() < deadline:
        try:
            f = cap.try_grab()
        except StopIteration:
            print("STOP-ITERATION（会话结束）"); sys.exit(0)
        except Exception as e:
            print("GRAB-ERR", repr(e)[:140]); sys.exit(0)
        if f is not None:
            frames += 1
            img = f
            if frames >= 3: break
        time.sleep(0.01)
    if img is None:
        print(f"拿不到帧（{wait}s 内 try_grab 一直返回 None）")
        sys.exit(0)
    a = img[:, :, :3].astype(np.int16)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mag = float(max(((r > 200) & (g < 80) & (b > 200)).mean(),
                    ((b > 200) & (g < 80) & (r > 200)).mean()))
    uniq = len(np.unique(img[:, :, :3].reshape(-1, 3), axis=0))
    print(f"shape={img.shape} mean={a.astype(float).mean():.1f} max={a.max()} uniq={uniq} magenta={mag*100:.1f}% 收到{frames}帧")
    """
)


def probe(label: str, wait: float = 3.0) -> None:
    p = subprocess.run(
        [sys.executable, "-c", CHILD, str(HWND), str(wait)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=wait + 25,
    )
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    print(f"    {label:<18} {out or f'无输出 rc={p.returncode} {err[:100]}'}")


def title(h) -> str:
    n = user32.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(h, b, n + 1)
    return b.value


def main() -> None:
    eve = wintypes.HWND(HWND)
    if not user32.IsWindow(eve):
        print("句柄无效，先跑 enum_eve_windows.py")
        return
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(eve, cls, 256)
    print(f"目标窗口 0x{HWND:X}  类={cls.value}  标题={title(eve)!r}\n")

    was_min = bool(user32.IsIconic(eve))
    r = wintypes.RECT()
    root = None
    try:
        user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.2)
        user32.GetWindowRect(eve, ctypes.byref(r))
        print(f"窗口 {r.right - r.left}x{r.bottom - r.top}@{r.left},{r.top}\n")

        print("① 正常显示")
        print("-" * 100)
        probe("zbl(句柄)")

        print()
        print("② 洋红纯色窗口完全遮挡")
        print("-" * 100)
        root = tk.Tk()
        root.overrideredirect(True)
        root.geometry(f"{r.right - r.left}x{r.bottom - r.top}+{max(0, r.left)}+{max(0, r.top)}")
        root.configure(bg="#FF00FF")
        root.attributes("-topmost", True)
        root.update()
        time.sleep(0.8)
        print("    盖板已铺满窗口区域")
        probe("zbl(句柄)")
        root.destroy()
        root = None
        time.sleep(0.3)

        print()
        print("③ 最小化（关键测试）")
        print("-" * 100)
        user32.ShowWindow(eve, SW_MINIMIZE)
        time.sleep(1.5)
        print(f"    IsIconic={bool(user32.IsIconic(eve))}")
        probe("zbl(句柄)", wait=4.0)

        print()
        print("④ 速度（还原后，try_grab 非阻塞轮询 2 秒）")
        print("-" * 100)
        user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.2)
        speed = textwrap.dedent(
            """
            import sys, time, numpy as np
            from zbl import Capture
            hwnd = int(sys.argv[1])
            for staging in (True, False):
                cap = Capture(window_handle=hwnd, use_staging_texture=staging, is_border_required=False)
                # 先等第一帧，最多 5 秒
                t = time.time()
                while cap.try_grab() is None:
                    if time.time() - t > 5:
                        print(f"    use_staging_texture={staging!s:<5}  5 秒内无帧")
                        break
                    time.sleep(0.005)
                else:
                    n = 0; t0 = time.perf_counter(); end = t0 + 2.0
                    while time.perf_counter() < end:
                        if cap.try_grab() is not None: n += 1
                        else: time.sleep(0.001)
                    dt = time.perf_counter() - t0
                    print(f"    use_staging_texture={staging!s:<5}  2 秒收到 {n} 帧 = {n/dt:6.0f} fps")
            """
        )
        p = subprocess.run(
            [sys.executable, "-c", speed, str(HWND)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=90,
        )
        print((p.stdout or "").strip() or f"    失败 {(p.stderr or '')[:200]}")
    finally:
        if root is not None:
            root.destroy()
        if was_min:
            user32.ShowWindow(eve, SW_MINIMIZE)
        print()
        print(f"清理完成（EVE 恢复最小化={was_min}）")


if __name__ == "__main__":
    main()
