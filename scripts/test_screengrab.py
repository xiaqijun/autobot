"""``autobot.screengrab`` 的完整验证。

关键设计：**遮挡测试带对照组**
------------------------------------------------
只证明"WGC 抓到了游戏画面"是不够的 —— 有可能盖板根本没盖住。
所以同时用 dxcam（桌面复制）抓同一块屏幕区域作为对照：

    盖板铺上后：
      对照组 dxcam  → **必须**看到洋红（证明盖板确实挡住了这一块）
      被测 WGC      → **必须**看不到洋红（证明它穿过了遮挡）

两条都成立，才说明 WGC 真的在抓窗口而不是在抓屏幕。

其他验证项见 main() 里的分步输出。
"""

from __future__ import annotations

import ctypes
import gc
import sys
import time
import tkinter as tk
from ctypes import wintypes

import numpy as np

sys.path.insert(0, ".")
from autobot.screengrab import GrabberPool, WindowGrabber  # noqa: E402

# ---------------------------------------------------------------- Win32

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

user32.EnumWindows.argtypes = [
    ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM
]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.GetProcessTimes.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
]
kernel32.GetActiveProcessorCount.argtypes = [wintypes.WORD]
kernel32.GetActiveProcessorCount.restype = wintypes.DWORD


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
    ]


# 必须显式声明 argtypes：默认按 c_int 传参会把 64 位 HANDLE 截断
psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD
]

TRINITY = "trinityWindow"
SW_MINIMIZE, SW_SHOWNOACTIVATE, SW_RESTORE = 6, 4, 9
HWND_TOP, SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0, 0x0001, 0x0002, 0x0010


def find_eve_windows() -> list[tuple[int, str]]:
    """按窗口类名找 EVE 客户端，返回 [(hwnd, 角色名), ...]。用类名而非进程名。"""
    out: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd: int, _lp: int) -> bool:
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value == TRINITY:
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, 512)
            name = title.value.split("-", 1)[-1].strip() or "?"
            out.append((int(hwnd), name))
        return True

    user32.EnumWindows(cb, 0)
    return out


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def pump(root: tk.Tk, seconds: float) -> None:
    """跑 Tk 事件循环若干秒。只 sleep 不 update 的话盖板不会被真正绘制出来。"""
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        root.update()
        time.sleep(0.02)


def magenta_ratio(img: np.ndarray | None) -> float:
    """画面里洋红像素的占比。BGR / RGB 两种通道序都试，免得搞反。"""
    if img is None or img.size == 0:
        return 0.0
    a = img[:, :, :3].astype(np.int16)
    c0, c1, c2 = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    as_bgr = float(((c2 > 200) & (c1 < 80) & (c0 > 200)).mean())
    as_rgb = float(((c0 > 200) & (c1 < 80) & (c2 > 200)).mean())
    return max(as_bgr, as_rgb)


def unique_colors(img: np.ndarray, stride: int = 4) -> int:
    """抽样统计颜色数。对 200 万像素直接 np.unique 会慢到不可用，必须抽样。"""
    return int(len(np.unique(img[::stride, ::stride, :3].reshape(-1, 3), axis=0)))


def describe(img: np.ndarray | None) -> str:
    if img is None:
        return "拿不到帧"
    a = img[:, :, :3].astype(np.float32)
    return (f"shape={str(img.shape):<18} 均值={a.mean():>6.1f} "
            f"颜色数={unique_colors(img):>6} 洋红={magenta_ratio(img)*100:>5.1f}%")


def proc_cpu_sec() -> float:
    h = kernel32.GetCurrentProcess()
    c, e, k, u = (wintypes.FILETIME() for _ in range(4))
    kernel32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                             ctypes.byref(k), ctypes.byref(u))

    def sec(ft: wintypes.FILETIME) -> float:
        return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7

    return sec(u) + sec(k)


def proc_mem_mb() -> float:
    c = PROCESS_MEMORY_COUNTERS()
    c.cb = ctypes.sizeof(c)
    psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.WorkingSetSize / 1048576


CPU_N = max(1, kernel32.GetActiveProcessorCount(0xFFFF))


# ---------------------------------------------------------------- 分步验证


def step1_basic(hwnd: int, name: str) -> None:
    print("=" * 96)
    print(f"① 基本抓取  —— 窗口 0x{hwnd:08X}（角色 {name}）")
    print("=" * 96)
    with WindowGrabber(hwnd, fps=5.0) as g:
        t0 = time.perf_counter()
        ok = g.wait_ready(8.0)
        dt = (time.perf_counter() - t0) * 1000
        print(f"    首帧就绪      {ok}（等待 {dt:.0f}ms）")
        print(f"    画面          {describe(g.latest())}")
        st = g.stats
        print(f"    状态          frames={st['frames']} shape={st['shape']} region={st['region']}")
        print(f"    窗口还活着    {g.is_alive}")


def step2_ratelimit(hwnd: int) -> None:
    print()
    print("=" * 96)
    print("② 限帧精度（10 客户端部署的关键参数）")
    print("=" * 96)
    print(f"    {'目标fps':>8} {'实测fps':>9} {'间隔中位':>10} {'间隔p95':>10}  偏差")
    print("    " + "-" * 60)
    for target in (1.0, 2.0, 5.0, 10.0, 30.0):
        with WindowGrabber(hwnd, fps=target, region=(0, 0, 400, 300)) as g:
            if not g.wait_ready(8.0):
                print(f"    {target:>8.1f} {'首帧超时':>9}")
                continue
            marks: list[float] = []
            last = g.stats["frames"]
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < 3.0:
                f = g.stats["frames"]
                if f != last:
                    marks.append(time.perf_counter())
                    last = f
                time.sleep(0.004)
            if len(marks) < 2:
                print(f"    {target:>8.1f} {'帧数不足':>9}")
                continue
            span = marks[-1] - marks[0]
            fps = (len(marks) - 1) / span if span > 0 else 0.0
            dts = sorted((marks[i] - marks[i - 1]) * 1000 for i in range(1, len(marks)))
            med = dts[len(dts) // 2]
            p95 = dts[min(len(dts) - 1, int(len(dts) * 0.95))]
            err = (fps - target) / target * 100
            print(f"    {target:>8.1f} {fps:>9.2f} {med:>9.1f}ms {p95:>9.1f}ms  {err:+.1f}%")


def step3_region(hwnd: int) -> None:
    print()
    print("=" * 96)
    print("③ 区域裁剪（省内存和 CPU 的主要手段）")
    print("=" * 96)
    _, _, full_w, full_h = window_rect(hwnd)
    for region in (None, (0, 0, 400, 300), (100, 200, 900, 800)):
        with WindowGrabber(hwnd, fps=5.0, region=region) as g:
            g.wait_ready(8.0)
            img = g.latest()
            nbytes = img.nbytes if img is not None else 0
            tag = "全窗" if region is None else f"{region[2]-region[0]}x{region[3]-region[1]}"
            print(f"    region={str(region):<22} → {tag:<12} "
                  f"{describe(img)}  每帧 {nbytes/1048576:.2f}MB")
    print(f"    （窗口本身是 {full_w}x{full_h}）")


def step4_occlusion(hwnd: int) -> None:
    print()
    print("=" * 96)
    print("④ 遮挡穿透  —— 决定性测试，带对照组")
    print("=" * 96)
    x, y, w, h = window_rect(hwnd)
    print(f"    窗口 {w}x{h}@{x},{y}")

    cam = None
    try:
        import dxcam
        cam = dxcam.create(output_color="BGR")
        if cam is not None:
            cam.start(target_fps=30)
            time.sleep(0.5)
    except Exception as exc:  # noqa: BLE001
        print(f"    dxcam 不可用（对照组缺失）: {exc}")

    def dxgi_sees_magenta() -> str:
        if cam is None:
            return "对照组缺失"
        frame = cam.get_latest_frame()
        if frame is None:
            return "dxcam 拿不到帧"
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(frame.shape[1], x + w), min(frame.shape[0], y + h)
        if x2 <= x1 or y2 <= y1:
            return "窗口区域不在屏幕内"
        return f"洋红 {magenta_ratio(frame[y1:y2, x1:x2])*100:5.1f}%"

    try:
        with WindowGrabber(hwnd, fps=10.0) as g:
            if not g.wait_ready(8.0):
                print("    WGC 拿不到首帧，跳过")
                return
            time.sleep(0.5)
            print(f"    {'无盖板':<16} 对照组(dxcam) {dxgi_sees_magenta():<24} "
                  f"被测(WGC) 洋红 {magenta_ratio(g.latest())*100:5.1f}%")

            root = tk.Tk()
            root.overrideredirect(True)
            root.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
            root.configure(bg="#FF00FF")
            root.attributes("-topmost", True)
            try:
                pump(root, 1.5)
                dxgi = dxgi_sees_magenta()
                wgc = magenta_ratio(g.latest()) * 100
                print(f"    {'洋红盖板铺满':<16} 对照组(dxcam) {dxgi:<24} "
                      f"被测(WGC) 洋红 {wgc:5.1f}%")
                print()
                try:
                    dxgi_val = float(dxgi.split()[1].rstrip("%"))
                except (IndexError, ValueError):
                    dxgi_val = -1.0
                a = dxgi_val > 90
                b = wgc < 1.0
                print(f"    对照组：盖板确实生效（dxcam 洋红 >90%） : "
                      f"{'✅' if a else '❌ ' + dxgi}")
                print(f"    被测：确实穿透遮挡（WGC 洋红 <1%）      : "
                      f"{'✅' if b else f'❌ {wgc:.1f}%'}")
                print()
                if a and b:
                    print("    → 结论：WGC 抓的是窗口自身，而不是屏幕。")
                elif not a:
                    print("    → 对照组没看到洋红，盖板没盖住，**本测试无效**！")
                else:
                    print("    → WGC 也看到了洋红 —— 它没有穿透遮挡。")
            finally:
                root.destroy()
            time.sleep(0.8)
            print(f"    {'盖板撤除后':<16} 对照组(dxcam) {dxgi_sees_magenta():<24} "
                  f"被测(WGC) 洋红 {magenta_ratio(g.latest())*100:5.1f}%")
    finally:
        if cam is not None:
            try:
                cam.stop()
                cam.release()
            except Exception:  # noqa: BLE001
                pass


def step5_pool(hwnd: int) -> None:
    print()
    print("=" * 96)
    print("⑤ 池的契约 + 同窗口多会话")
    print("=" * 96)

    # --- 池：一个窗口一个抓取器 ---
    pool = GrabberPool()
    try:
        g = pool.add(hwnd, fps=2.0, region=(0, 0, 640, 480))
        print(f"    池里加 1 个抓取器，首帧就绪 {g.wait_ready(8.0)}")
        try:
            pool.add(hwnd, fps=5.0, region=(0, 0, 640, 480))
            print("    ❌ 重复添加同一窗口竟然成功了（应当拒绝）")
        except Exception as exc:  # noqa: BLE001
            print(f"    ✅ 重复添加同一窗口被拒绝：{type(exc).__name__}")
        time.sleep(1.0)
        for st in pool.report():
            print(f"      fps={st['fps']} frames={st['frames']} shape={st['shape']} "
                  f"age={st['age']*1000:.0f}ms alive={not st['closed']}")
        print(f"    从池子取帧  {describe(pool.latest(hwnd))}")
    finally:
        pool.close()

    # --- 不经池，直接在同一个窗口上开多个会话 ---
    print()
    bare: list[WindowGrabber] = []
    try:
        for fps in (2.0, 5.0, 10.0):
            bare.append(WindowGrabber(hwnd, fps=fps, region=(0, 0, 640, 480)))
        ready = sum(1 for g in bare if g.wait_ready(8.0))
        print(f"    同窗口直接开 3 个会话：首帧就绪 {ready}/3")
        time.sleep(1.0)
        for g in bare:
            st = g.stats
            print(f"      fps={st['fps']:<6} frames={st['frames']:<5} "
                  f"age={st['age']*1000:.0f}ms shape={st['shape']}")
    finally:
        for g in bare:
            g.close()


def step6_minimized(hwnd: int) -> None:
    print()
    print("=" * 96)
    print("⑥ 最小化（预期：拿不到，且应快速失败而不是永久卡住）")
    print("=" * 96)
    user32.ShowWindow(wintypes.HWND(hwnd), SW_MINIMIZE)
    time.sleep(1.5)
    print(f"    IsIconic = {bool(user32.IsIconic(wintypes.HWND(hwnd)))}")
    t0 = time.perf_counter()
    g = WindowGrabber(hwnd, fps=2.0, region=(0, 0, 320, 240), ready_timeout=5.0)
    try:
        ok = g.wait_ready(3.0)
        dt = (time.perf_counter() - t0) * 1000
        print(f"    首帧就绪 = {ok}（{dt:.0f}ms 内返回，没有卡死）")
        print(f"    latest() = {'有帧' if g.latest() is not None else '无帧'}")
        st = g.stats
        print(f"    状态      frames={st['frames']} closed={st['closed']}")
    finally:
        # 必须还原：后面的步骤都依赖窗口可见
        g.close()
    user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNOACTIVATE)
    time.sleep(1.5)
    print(f"    已还原，IsIconic = {bool(user32.IsIconic(wintypes.HWND(hwnd)))}")


def step7_footprint(hwnd: int) -> None:
    print()
    print("=" * 96)
    print("⑦ 资源占用（10 客户端部署的可行性依据）")
    print("=" * 96)
    n, region = 10, (0, 0, 640, 480)
    gc.collect()
    cpu0, mem0 = proc_cpu_sec(), proc_mem_mb()

    grabbers: list[WindowGrabber] = []
    t0 = time.perf_counter()
    for _ in range(n):
        grabbers.append(WindowGrabber(hwnd, fps=2.0, region=region))
    boot = time.perf_counter() - t0
    ready = sum(1 for g in grabbers if g.wait_ready(10.0))
    print(f"    启动 {n} 个抓取器：{boot:.2f}s，首帧就绪 {ready}/{n}")

    frames = 0
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 4.0:
        for g in grabbers:
            if g.latest() is not None:
                frames += 1
        time.sleep(0.01)
    wall = time.perf_counter() - t0
    cpu = proc_cpu_sec() - cpu0
    mem = proc_mem_mb() - mem0

    print(f"    持续 {wall:.1f}s，取帧 {frames} 次：")
    print(f"      CPU        {cpu:.3f}s / {CPU_N} 核 = **总CPU {cpu/wall/CPU_N*100:.1f}%**"
          f"（单核 {cpu/wall*100:.1f}%）")
    print(f"      内存增量   {mem:.1f} MB（{mem/n:.1f} MB/抓取器，含 640x480 区域缓冲）")
    print(f"      单帧 640x480x3 = 0.92MB，10 个 x 2fps = 18 MB/s")
    print(f"    （注：这是同一窗口开 10 个会话；真实多开是 10 个不同窗口，开销同量级）")

    for g in grabbers:
        g.close()
    grabbers.clear()
    gc.collect()
    time.sleep(0.8)
    print(f"    全部 close() 后内存 {proc_mem_mb():.1f} MB（测试前基线 {mem0:.1f} MB）")


def step8_cleanup(hwnd: int) -> None:
    print()
    print("=" * 96)
    print("⑧ 反复开关是否泄漏")
    print("=" * 96)
    gc.collect()
    cpu0, mem0 = proc_cpu_sec(), proc_mem_mb()
    t0 = time.perf_counter()
    for _ in range(5):
        g = WindowGrabber(hwnd, fps=5.0, region=(0, 0, 320, 240))
        g.wait_ready(8.0)
        g.latest()
        g.close()
    gc.collect()
    time.sleep(0.5)
    print(f"    连续开关 5 轮：耗时 {time.perf_counter()-t0:.1f}s，"
          f"内存 {mem0:.1f} → {proc_mem_mb():.1f} MB，CPU 累计 {proc_cpu_sec()-cpu0:.2f}s")
    g = WindowGrabber(hwnd, fps=5.0, region=(0, 0, 320, 240))
    ok = g.wait_ready(8.0)
    print(f"    第 6 次仍可用 = {ok}")
    g.close()


def main() -> None:
    wins = find_eve_windows()
    if not wins:
        print("没找到 trinityWindow。请先启动 EVE 客户端（不是启动器）。")
        return
    if len(wins) > 1:
        print(f"找到 {len(wins)} 个客户端：")
        for h, n in wins:
            print(f"  0x{h:08X}  {n}")
    hwnd, name = wins[0]
    was_iconic = bool(user32.IsIconic(wintypes.HWND(hwnd)))

    user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNOACTIVATE)
    user32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOP, 0, 0, 0, 0,
                        SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
    time.sleep(1.5)

    print(f"被测窗口 0x{hwnd:08X}（角色 {name}）  测试前是否最小化={was_iconic}")
    print(f"CPU 核数 {CPU_N}")
    print()

    try:
        step1_basic(hwnd, name)
        step2_ratelimit(hwnd)
        step3_region(hwnd)
        step4_occlusion(hwnd)
        step5_pool(hwnd)
        step6_minimized(hwnd)
        step7_footprint(hwnd)
        step8_cleanup(hwnd)
    finally:
        print()
        print("=" * 96)
        user32.ShowWindow(wintypes.HWND(hwnd),
                          SW_MINIMIZE if was_iconic else SW_RESTORE)
        time.sleep(0.5)
        state = "最小化" if user32.IsIconic(wintypes.HWND(hwnd)) else "已还原"
        print(f"清理完成：EVE 窗口现在 {state}（= 测试前的状态）")


if __name__ == "__main__":
    main()
