"""验证快速定位方法的精度：坐标和全分辨率基线是否一致。

如果降采样/金字塔定位出偏，速度再快也没意义。
在真实屏幕上取 12 个不同模板位置各测一次。
"""

from __future__ import annotations

import statistics
import time

import cv2
import dxcam
import numpy as np

cv2.setNumThreads(cv2.getNumberOfCPUs())

REGION = (300, 260, 1100, 700)
TW, TH = 160, 50


def locate_bgr(frame, tpl) -> tuple[int, int]:
    r = cv2.matchTemplate(frame, tpl, cv2.TM_CCOEFF_NORMED)
    _, _, _, tl = cv2.minMaxLoc(r)
    return tl


def locate_gray(frame, tpl) -> tuple[int, int]:
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gt = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    r = cv2.matchTemplate(g, gt, cv2.TM_CCOEFF_NORMED)
    _, _, _, tl = cv2.minMaxLoc(r)
    return tl


def locate_down(frame, tpl, s: float) -> tuple[int, int]:
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gt = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    ss = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    st = cv2.resize(gt, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    r = cv2.matchTemplate(ss, st, cv2.TM_CCOEFF_NORMED)
    _, _, _, tl = cv2.minMaxLoc(r)
    return int(round(tl[0] / s)), int(round(tl[1] / s))


def locate_pyramid(frame, tpl, s: float = 0.25, pad: int = 24) -> tuple[int, int]:
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gt = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    ss = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    st = cv2.resize(gt, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    r = cv2.matchTemplate(ss, st, cv2.TM_CCOEFF_NORMED)
    _, _, _, tl = cv2.minMaxLoc(r)
    cx, cy = int(tl[0] / s), int(tl[1] / s)
    x0, y0 = max(0, cx - pad), max(0, cy - pad)
    x1, y1 = min(g.shape[1], cx + TW + pad), min(g.shape[0], cy + TH + pad)
    sub = g[y0:y1, x0:x1]
    if sub.shape[0] < TH or sub.shape[1] < TW:
        return cx, cy
    r2 = cv2.matchTemplate(sub, gt, cv2.TM_CCOEFF_NORMED)
    _, _, _, tl2 = cv2.minMaxLoc(r2)
    return x0 + tl2[0], y0 + tl2[1]


def timed(fn, n: int = 30) -> float:
    for _ in range(3):
        fn()
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    ts.sort()
    return ts[len(ts) // 2]


def main() -> None:
    cam = dxcam.create(output_color="BGR")

    def wait_frame():
        end = time.time() + 1.0
        while time.time() < end:
            f = cam.grab(region=REGION)
            if f is not None:
                return f
        return None

    frame = wait_frame()      # 模板来源（旧帧）
    time.sleep(0.3)
    frame2 = wait_frame()     # 定位目标（新帧）
    cam.release()
    if frame is None or frame2 is None:
        print("拿不到帧")
        return

    h, w = frame.shape[:2]
    print(f"ROI {w}x{h}   模板 {TW}x{TH}")
    print("模板取自上一帧，在下一帧里定位（更接近真实使用）\n")

    # 12 个不同位置的真实模板
    positions = [
        (x, y)
        for y in (40, 160, 280, 380)
        for x in (30, 280, 520)
    ]

    methods = {
        "BGR 全分辨率（基线）": lambda f, t: locate_bgr(f, t),
        "灰度 全分辨率": lambda f, t: locate_gray(f, t),
        "灰度 1/2": lambda f, t: locate_down(f, t, 0.5),
        "灰度 1/4": lambda f, t: locate_down(f, t, 0.25),
        "金字塔 1/4+精修": lambda f, t: locate_pyramid(f, t, 0.25),
    }

    print(f"{'方法':<26} {'坐标偏差(最大)':>14} {'不一致数':>9} {'耗时':>9}")
    print("-" * 66)
    for name, fn in methods.items():
        devs = []
        mism = 0
        for (x, y) in positions:
            if y + TH > h or x + TW > w:
                continue
            tpl = frame[y : y + TH, x : x + TW].copy()   # 旧帧取模板
            ref = locate_bgr(frame2, tpl)                # 在新帧里用基线定位
            got = fn(frame2, tpl)                        # 在新帧里用该方法定位
            d = max(abs(got[0] - ref[0]), abs(got[1] - ref[1]))
            devs.append(d)
            if d > 2:
                mism += 1
        tpl0 = frame[positions[0][1] : positions[0][1] + TH, positions[0][0] : positions[0][0] + TW].copy()
        ms = timed(lambda: fn(frame2, tpl0), n=30)
        print(f"{name:<26} {max(devs):>10}px   {mism:>6}/{len(devs)} {ms * 1000:>7.2f}ms")

    print()
    print("  坐标偏差 = 与 BGR 全分辨率基线的最大偏差（0 表示完全一致）")
    print("  不一致数 = 偏差 > 2px 的样本数")


if __name__ == "__main__":
    main()
