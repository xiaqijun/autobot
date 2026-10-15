"""对比各种截屏方式的真实耗时（不保存、不显示画面内容，只测性能）。"""

from __future__ import annotations

import time

import numpy as np


def bench(name: str, fn, n: int = 30) -> tuple[float, tuple | None]:
    # 预热
    try:
        for _ in range(3):
            fn()
    except Exception as exc:  # noqa: BLE001
        print(f"  {name:<34} 不可用: {exc}")
        return float("nan"), None
    ts = []
    shape = None
    for _ in range(n):
        t0 = time.perf_counter()
        img = fn()
        ts.append(time.perf_counter() - t0)
        if img is not None:
            shape = getattr(img, "shape", None)
    ts.sort()
    med = ts[len(ts) // 2]
    return med, shape


def main() -> None:
    W, H = 1920, 1080
    print("截屏方式对比（1920x1080 全屏，取 30 次中位数）\n")
    print(f"{'方式':<34} {'耗时':>10} {'等效fps':>9}  输出尺寸")
    print("-" * 78)

    # ---- 1. DXGI 桌面复制 (dxcam) ----
    try:
        import dxcam

        cam = dxcam.create(output_color="BGR")
        if cam is not None:
            med, shape = bench("dxcam (DXGI 桌面复制)", lambda: cam.grab())
            print(f"{'dxcam (DXGI 桌面复制)':<34} {med * 1000:>8.2f}ms {1 / med:>8.0f}  {shape}")
        else:
            print(f"{'dxcam (DXGI 桌面复制)':<34} 初始化失败（可能没有可用输出）")
    except Exception as exc:  # noqa: BLE001
        print(f"{'dxcam':<34} 不可用: {exc}")

    # ---- 2. mss ----
    try:
        import mss

        with mss.mss() as sct:
            mon = sct.monitors[1]
            med, shape = bench(
                "mss (BitBlt)",
                lambda: np.asarray(sct.grab(mon))[:, :, :3],
            )
        print(f"{'mss (BitBlt)':<34} {med * 1000:>8.2f}ms {1 / med:>8.0f}  {shape}")
    except ImportError:
        print(f"{'mss (BitBlt)':<34} 未安装（uv add mss）")
    except Exception as exc:  # noqa: BLE001
        print(f"{'mss':<34} 不可用: {exc}")

    # ---- 3. PIL ImageGrab ----
    try:
        from PIL import ImageGrab

        def grab_pil():
            return np.asarray(ImageGrab.grab())

        med, shape = bench("PIL.ImageGrab", grab_pil)
        print(f"{'PIL.ImageGrab':<34} {med * 1000:>8.2f}ms {1 / med:>8.0f}  {shape}")
    except Exception as exc:  # noqa: BLE001
        print(f"{'PIL.ImageGrab':<34} 不可用: {exc}")

    # ---- 4. Win32 BitBlt (纯 ctypes，无第三方依赖) ----
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

        hdc_screen = user32.GetDC(0)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, W, H)
        gdi32.SelectObject(hdc_mem, hbmp)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.biWidth, bi.biHeight = W, -H
        bi.biPlanes, bi.biBitCount = 1, 32
        buf = (ctypes.c_char * (W * H * 4))()

        def bitblt():
            gdi32.BitBlt(hdc_mem, 0, 0, W, H, hdc_screen, 0, 0, 0x00CC0020)  # SRCCOPY
            gdi32.GetDIBits(hdc_mem, hbmp, 0, H, buf, ctypes.byref(bi), 0)
            return np.frombuffer(buf, dtype=np.uint8).reshape(H, W, 4)[:, :, :3]

        med, shape = bench("Win32 BitBlt (ctypes)", bitblt)
        print(f"{'Win32 BitBlt (ctypes)':<34} {med * 1000:>8.2f}ms {1 / med:>8.0f}  {shape}")

        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)
    except Exception as exc:  # noqa: BLE001
        print(f"{'Win32 BitBlt':<34} 不可用: {exc}")


if __name__ == "__main__":
    main()
