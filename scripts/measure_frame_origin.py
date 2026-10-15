"""测量：WGC 画面的左上角对应屏幕的哪个坐标（v2）。

第一版失败的原因
----------------
在**没有纹理**的横带（均值 236、标准差 18.7）上做对齐，所有候选偏移的平均差
几乎一样（最佳 115.47 vs 次佳 115.48，差距 0.01）—— 无纹理区域里没有"对齐"可言。

本版的三处改进
--------------
1. **把启动器最小化**：它盖在游戏上 1416x808，会把大片区域变成它的 UI。
   最小化后再还原，是唯一能拿到干净全窗画面的办法。
2. **自动挑纹理最丰富的区域**：用 Sobel 梯度能量找纹理最强的一块，而不是猜。
3. **多轮取一次最好的**：3D 场景在动，两图之间有几十毫秒差；多抓几轮，
   取对齐最好的那一对，降低动画造成的模糊。

假设（待本脚本证实或推翻）
--------------------------
`DWMWA_EXTENDED_FRAME_BOUNDS` 实测给出 (-1, -8) 尺寸 1922x1041，
与 WGC 画面尺寸**完全一致**。所以预期最佳偏移就是 **(-1, -8)**。
本脚本的作用是**独立验证**这个推测，而不是"发现"它。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes

import cv2
import numpy as np

sys.path.insert(0, ".")
from autobot.screengrab import WindowGrabber  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

user32.EnumWindows.argtypes = [
    ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM
]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]

TRINITY = "trinityWindow"
LAUNCHER_CLASS = "Chrome_WidgetWin_1"
DWMWA_EXTENDED_FRAME_BOUNDS = 9
SW_MINIMIZE, SW_SHOWNOACTIVATE = 6, 4

DEBUG_DIR = os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_calib")
PATCH_W, PATCH_H = 400, 300


def all_windows() -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd: int, _lp: int) -> bool:
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        out.append((int(hwnd), cls.value))
        return True

    user32.EnumWindows(cb, 0)
    return out


def win_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def dwm_frame(hwnd: int) -> tuple[int, int, int, int] | None:
    r = wintypes.RECT()
    hr = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
        ctypes.byref(r), ctypes.sizeof(r),
    )
    return None if hr != 0 else (r.left, r.top, r.right, r.bottom)


def most_textured(img: np.ndarray, pw: int, ph: int) -> tuple[int, int, float]:
    """在 img 里找纹理最强的一块 pw x ph 区域，返回 (x, y, 梯度能量)。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    energy = cv2.boxFilter(np.abs(gx) + np.abs(gy), -1, (pw, ph), normalize=True)
    # 只考虑能放下整块的区域
    energy[: ph // 2, :] = -1
    energy[:, : pw // 2] = -1
    energy[-(ph // 2) :, :] = -1
    energy[:, -(pw // 2) :] = -1
    _, _, _, maxloc = cv2.minMaxLoc(energy)
    x, y = maxloc
    return x - pw // 2, y - ph // 2, float(energy[y, x])


def main() -> None:
    os.makedirs(DEBUG_DIR, exist_ok=True)
    wins = all_windows()
    eve = next((h for h, c in wins if c == TRINITY), None)
    if eve is None:
        print("没找到 trinityWindow")
        return
    launchers = [h for h, c in wins if c == LAUNCHER_CLASS]
    launcher_was_min = [bool(user32.IsIconic(wintypes.HWND(h))) for h in launchers]

    print("=" * 92)
    print("测量 WGC 画面原点")
    print("=" * 92)
    wr = win_rect(eve)
    d = dwm_frame(eve)
    print(f"  GetWindowRect               ({wr[0]}, {wr[1]})   {wr[2]-wr[0]}x{wr[3]-wr[1]}")
    if d:
        print(f"  DWMWA_EXTENDED_FRAME_BOUNDS ({d[0]}, {d[1]})   {d[2]-d[0]}x{d[3]-d[1]}"
              f"   ← 尺寸与 WGC 画面一致，预期原点")

    # ---- 把启动器挪开，拿干净画面 ----
    if launchers:
        print(f"\n  临时最小化 {len(launchers)} 个启动器窗口（结束后还原）")
        for h in launchers:
            user32.ShowWindow(wintypes.HWND(h), SW_MINIMIZE)

    grabbed: list[tuple[np.ndarray, np.ndarray]] = []
    try:
        time.sleep(1.2)
        import dxcam
        cam = dxcam.create(output_color="BGR")
        if cam is None:
            print("dxcam 不可用")
            return
        cam.start(target_fps=60)
        with WindowGrabber(eve, fps=30.0) as g:
            if not g.wait_ready(8.0):
                print("WGC 拿不到帧")
                cam.stop()
                return
            for _ in range(5):
                time.sleep(0.35)
                desk = cam.get_latest_frame()
                fr = g.latest()
                if desk is not None and fr is not None:
                    grabbed.append((np.array(desk, copy=True), np.array(fr, copy=True)))
        cam.stop()
        cam.release()
    finally:
        for h, was_min in zip(launchers, launcher_was_min):
            if not was_min:
                user32.ShowWindow(wintypes.HWND(h), SW_SHOWNOACTIVATE)
        time.sleep(0.6)
        print(f"  已还原 {len(launchers)} 个启动器窗口")

    if not grabbed:
        print("没抓到成对的图")
        return

    desk0, frame0 = grabbed[0]
    fh, fw = frame0.shape[:2]
    dh, dw = desk0.shape[:2]
    print(f"\n  dxcam 桌面图 {dw}x{dh}（原点 = 屏幕 (0,0)，确定的基准）")
    print(f"  WGC 窗口画面 {fw}x{fh}")

    # 存调试图，便于肉眼核对
    cv2.imwrite(os.path.join(DEBUG_DIR, "desktop.png"), desk0)
    cv2.imwrite(os.path.join(DEBUG_DIR, "frame.png"), frame0)
    print(f"  调试图已存到 {DEBUG_DIR}")

    # ---- 选纹理最强的可比区域（必须在所有候选偏移下都合法）----
    # 候选偏移范围
    OX0, OX1, OY0, OY1 = -40, 41, -40, 41
    # 屏幕区域要留够余量：sx - ox 必须落在 [0, fw)，oy 同
    sx_lo, sx_hi = max(0, -OX0), min(dw, fw - OX1)      # 40 .. 1881
    sy_lo, sy_hi = max(0, -OY0), min(dh, fh - OY1)      # 40 .. 1000
    if sx_hi - sx_lo < PATCH_W or sy_hi - sy_lo < PATCH_H:
        print("可比区域太小")
        return
    plate = desk0[sy_lo:sy_hi, sx_lo:sx_hi]
    px, py, energy = most_textured(plate, PATCH_W, PATCH_H)
    px += sx_lo
    py += sy_lo
    print(f"\n  自动选中纹理最强的 {PATCH_W}x{PATCH_H} 区域："
          f"屏幕 ({px}, {py})  梯度能量 {energy:.1f}")

    ref = desk0[py : py + PATCH_H, px : px + PATCH_W].astype(np.float32)
    cv2.imwrite(os.path.join(DEBUG_DIR, "patch_desktop.png"),
                desk0[py : py + PATCH_H, px : px + PATCH_W])
    print(f"  该区域标准差 {ref.std():.1f}（越高越有区分度）")

    # ---- 暴力搜索（多轮取最好的一对，抵消场景动画）----
    best_overall: tuple[float, int, int] | None = None
    for round_i, (desk, frame) in enumerate(grabbed, 1):
        cands: list[tuple[float, int, int]] = []
        for oy in range(OY0, OY1):
            py0, py1 = py - oy, py + PATCH_H - oy
            if py0 < 0 or py1 > fh:
                continue
            for ox in range(OX0, OX1):
                px0, px1 = px - ox, px + PATCH_W - ox
                if px0 < 0 or px1 > fw:
                    continue
                patch = frame[py0:py1, px0:px1].astype(np.float32)
                cands.append((float(np.abs(patch - ref).mean()), ox, oy))
        if not cands:
            continue
        cands.sort()
        if best_overall is None or cands[0][0] < best_overall[0]:
            best_overall = cands[0]
            if d and cands[0][1:3] == (d[0], d[1]):
                print(f"    第 {round_i} 轮命中预期 ({d[0]},{d[1]})")
        m = cands[0]
        print(f"    第 {round_i} 轮最佳 ({m[1]:>4},{m[2]:>4})  MAD={m[0]:.2f}")

    if best_overall is None:
        print("搜索无有效候选")
        return

    # 重算最终一轮的完整排序用于锐度判断
    best_mad, bx, by = best_overall
    desk, frame = grabbed[0]
    final: list[tuple[float, int, int]] = []
    for oy in range(OY0, OY1):
        py0, py1 = py - oy, py + PATCH_H - oy
        if py0 < 0 or py1 > fh:
            continue
        for ox in range(OX0, OX1):
            px0, px1 = px - ox, px + PATCH_W - ox
            if px0 < 0 or px1 > fw:
                continue
            patch = frame[py0:py1, px0:px1].astype(np.float32)
            final.append((float(np.abs(patch - ref).mean()), ox, oy))
    final.sort()
    second = final[1][0] if len(final) > 1 else best_mad

    print(f"\n{'=' * 92}")
    print("搜索结果（前 6 名）")
    print("=" * 92)
    print(f"  {'偏移(ox,oy)':<16} {'平均绝对差':>12}")
    for mad, ox, oy in final[:6]:
        print(f"  ({ox:>4},{oy:>4})      {mad:>12.2f}")

    spread = second - final[0][0]
    print(f"\n  前三名 MAD: {final[0][0]:.2f}, {final[1][0]:.2f}, {final[2][0]:.2f}")
    print(f"  最佳与次佳差距 {spread:.2f}", end="  ")
    if spread < 1.0:
        print("⚠️  区分度不足，结果不可信")
    else:
        print("✅ 区分度足够")

    print(f"\n{'=' * 92}")
    print("结论")
    print("=" * 92)
    print(f"  实测 WGC 画面原点 = ({bx}, {by})")
    if d:
        ok = (bx, by) == (d[0], d[1])
        print(f"  预期（DWM 边框原点） = ({d[0]}, {d[1]})   {'✅ 吻合' if ok else '❌ 不吻合'}")
    print(f"  相对 GetWindowRect   = ({bx-wr[0]:+d}, {by-wr[1]:+d})")
    print()
    print(f"  换算：屏幕坐标 = 画面坐标 + ({bx}, {by})")


if __name__ == "__main__":
    main()
