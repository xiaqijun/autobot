"""决定性验证：窗口被完全遮挡时，PrintWindow(RENDERFULLCONTENT) 还能不能拿到画面。

做法：
  1. 还原 EVE 窗口（不激活）
  2. 用我们自己创建的纯色窗口完全盖住它
  3. 用 DXGI 桌面复制抓那块区域 —— 应该只能看到纯色盖板
  4. 用 PrintWindow(RENDERFULLCONTENT) 抓 EVE 窗口 —— 如果还能拿到画面，就证明可行
"""

from __future__ import annotations

import ctypes
import time
import tkinter as tk
from ctypes import wintypes

import dxcam
import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetAncestor.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]

SW_SHOWNOACTIVATE = 4
GA_ROOT = 2

from test_minimized_capture import PW_CLIENTONLY, PW_RENDERFULLCONTENT, grab  # noqa: E402


def cls(h: wintypes.HWND) -> str:
    b = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(h, b, 256)
    return b.value


def occluder_at(x: int, y: int) -> tuple[wintypes.HWND, str]:
    h = user32.WindowFromPoint(wintypes.POINT(x, y))
    if not h:
        return wintypes.HWND(0), "无"
    root = user32.GetAncestor(h, GA_ROOT)
    return root, cls(root)


def stats(img, label: str) -> None:
    m = img.astype(np.float64)
    print(f"    {label:<28} 均值 {m.mean():>6.1f}  标准差 {m.std():>6.1f}  唯一色 {len(np.unique(m.reshape(-1, m.shape[2]), axis=0)):>7}")


def main() -> None:
    eve = wintypes.HWND(0x3C0882)
    if not user32.IsWindow(eve):
        print("EVE 句柄无效")
        return

    was_min = bool(user32.IsIconic(eve))
    cam = None
    root = None
    try:
        user32.ShowWindow(eve, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(eve, 0, 0, 0, 0, 0, 0x0010 | 0x0004 | 0x0002 | 0x0001)
        time.sleep(1.0)

        r = wintypes.RECT()
        user32.GetWindowRect(eve, ctypes.byref(r))
        print(f"EVE 窗口: {r.right - r.left}x{r.bottom - r.top}@{r.left},{r.top}")

        # ---- 用纯色 Tk 窗口盖住它 ----
        root = tk.Tk()
        root.overrideredirect(True)
        root.geometry(f"{r.right - r.left}x{r.bottom - r.top}+{r.left}+{r.top}")
        root.configure(bg="#FF00FF")  # 洋红，绝不会和 EVE 画面混淆
        root.attributes("-topmost", True)
        root.update()
        time.sleep(0.6)

        cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        occ, occ_cls = occluder_at(cx, cy)
        print(f"中心点 ({cx},{cy}) 的最上层窗口: 0x{occ:X} {occ_cls}")
        print(f"是否被遮挡: {'是' if occ != eve else '否'}")
        print()

        # ---- 1) DXGI 桌面复制 ----
        print("① DXGI 桌面复制（抓屏幕像素，应该只能看到洋红盖板）")
        cam = dxcam.create(output_color="BGR")
        frame = cam.grab()
        if frame is not None:
            fh, fw = frame.shape[:2]
            x0, y0 = max(0, r.left), max(0, r.top)
            x1, y1 = min(fw, r.right), min(fh, r.bottom)
            region = frame[y0:y1, x0:x1]
            if region.size == 0:
                print(f"    窗口区域 {r.left},{r.top}..{r.right},{r.bottom} 在屏幕外，无法取样")
            else:
                stats(region, f"屏幕区域 {x1 - x0}x{y1 - y0}")
                mag = (
                    (region[:, :, 2] > 200) & (region[:, :, 0] > 200) & (region[:, :, 1] < 80)
                ).mean()
                print(f"    洋红盖板占比: {mag * 100:.1f}%   → {'屏幕像素被抓到的就是盖板 ✅' if mag > 0.5 else '没看到盖板（异常）'}")
        else:
            print("    DXGI 抓取失败")
        print()

        # ---- 2) PrintWindow ----
        w = r.right - r.left
        h = r.bottom - r.top
        print("② PrintWindow 抓 EVE 窗口自身")
        for name, flags in (
            ("PrintWindow(0)", 0),
            ("PrintWindow(RENDERFULLCONTENT)", PW_RENDERFULLCONTENT),
            ("PrintWindow(CLIENT|FULL)", PW_CLIENTONLY | PW_RENDERFULLCONTENT),
        ):
            img = grab(eve, w, h, flags)
            if img is None:
                print(f"    {name:<34} 失败")
                continue
            stats(img, name)
            mag = ((img[:, :, 2] > 200) & (img[:, :, 0] > 200) & (img[:, :, 1] < 80)).mean()
            print(f"       洋红占比 {mag * 100:.1f}%  → {'拿到的是盖板（说明只是屏幕拷贝）' if mag > 0.5 else '拿到的是 EVE 自己的画面 ✅'}")
    finally:
        if root is not None:
            root.destroy()
        if cam is not None:
            cam.release()
        if was_min:
            user32.ShowWindow(eve, SW_MINIMIZE)
        print()
        print(f"已清理（EVE 恢复为最小化={was_min}）")


if __name__ == "__main__":
    main()
