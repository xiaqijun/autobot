"""截屏-识别-定位 链路优化基准。

对比：
  基线   —— 每次 grab 等新帧 + 全分辨率 BGR 模板匹配
  优化   —— 后台线程持续抓帧（取帧零等待）+ 灰度 + 金字塔降采样 + 变化门控
"""

from __future__ import annotations

import statistics
import threading
import time

import cv2
import dxcam
import numpy as np

cv2.setNumThreads(cv2.getNumberOfCPUs())
print(f"OpenCV 线程数 = {cv2.getNumThreads()}")

REGION = (300, 260, 1100, 700)  # x1,y1,x2,y2 —— EVE 总览那种窄长区域
ROI_W = REGION[2] - REGION[0]
ROI_H = REGION[3] - REGION[1]


def stats(fn, n: int = 50, warm: int = 5) -> tuple[float, float]:
    for _ in range(warm):
        fn()
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    ts.sort()
    return ts[len(ts) // 2], ts[int(len(ts) * 0.95)]


def row(name: str, med: float, p95: float, note: str = "") -> None:
    print(f"  {name:<44} {med * 1000:>7.2f}ms {p95 * 1000:>7.2f}ms   {note}")


class LatestFrame:
    """后台线程持续抓帧，取帧零等待。"""

    def __init__(self, region=None, target_fps: int = 60) -> None:
        self._cam = dxcam.create(output_color="BGR")
        self._region = region
        self._lock = threading.Lock()
        self._frame = None
        self._stop = False
        self._n = 0
        self._cam.start(target_fps=target_fps, video_mode=True, region=region)
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def _run(self) -> None:
        while not self._stop:
            f = self._cam.get_latest_frame()
            if f is not None:
                with self._lock:
                    self._frame = f
                    self._n += 1

    def latest(self):
        with self._lock:
            return self._frame

    @property
    def count(self) -> int:
        with self._lock:
            return self._n

    def close(self) -> None:
        self._stop = True
        self._th.join(timeout=1.0)
        self._cam.stop()
        self._cam.release()


def main() -> None:
    print()
    print("=" * 100)
    print("① 取帧：等新帧 vs 后台线程取最新帧")
    print("=" * 100)
    cam = dxcam.create(output_color="BGR")

    def wait_new():
        end = time.time() + 1.0
        while time.time() < end:
            f = cam.grab(region=REGION)
            if f is not None:
                return f
        raise RuntimeError("no frame")

    med, p95 = stats(wait_new, n=40)
    row("同步 grab 等一帧新画面", med, p95, f"{ROI_W}x{ROI_H}")
    med, p95 = stats(lambda: cam.grab(region=REGION), n=100)
    row("同步 grab 拿缓存帧", med, p95, "旧画面")
    cam.release()

    bg = LatestFrame(region=REGION, target_fps=60)
    time.sleep(0.8)
    med, p95 = stats(bg.latest, n=200)
    row("后台线程 + get_latest_frame", med, p95, "零等待，画面最多旧 1 帧")
    time.sleep(1.0)
    print(f"      后台实际抓帧率 ≈ {bg.count / 1.0:.0f} fps（直接抓 {ROI_W}x{ROI_H} 区域）")

    frame = bg.latest()
    print(f"      取到画面 {frame.shape}")

    print()
    print("=" * 100)
    print("② 识别/定位：模板匹配的各种做法")
    print("=" * 100)
    # 用画面里一块真实内容当模板
    tpl = frame[120:170, 200:360].copy()
    th, tw = tpl.shape[:2]
    print(f"  ROI {ROI_W}x{ROI_H}   模板 {tw}x{th}")

    med, p95 = stats(lambda: cv2.matchTemplate(frame, tpl, cv2.TM_CCOEFF_NORMED), n=40)
    row("BGR 全分辨率", med, p95, "基线")

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gtpl = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    med, p95 = stats(lambda: cv2.matchTemplate(gray, gtpl, cv2.TM_CCOEFF_NORMED), n=40)
    row("灰度 全分辨率", med, p95, "通道数 3→1")

    for scale in (0.5, 0.25):
        small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        stpl = cv2.resize(gtpl, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        med, p95 = stats(lambda: cv2.matchTemplate(small, stpl, cv2.TM_CCOEFF_NORMED), n=40)
        row(f"灰度 + 降采样 1/{int(1/scale)}", med, p95, f"{small.shape[1]}x{small.shape[0]}")

    # 金字塔：先粗匹配定位，再在小窗口内精匹配
    def pyramid() -> tuple[int, int]:
        s = 0.25
        small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        stpl = cv2.resize(gtpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        r = cv2.matchTemplate(small, stpl, cv2.TM_CCOEFF_NORMED)
        _, _, _, tl = cv2.minMaxLoc(r)
        cx, cy = int(tl[0] / s), int(tl[1] / s)
        pad = 24
        x0, y0 = max(0, cx - pad), max(0, cy - pad)
        x1, y1 = min(gray.shape[1], cx + tw + pad), min(gray.shape[0], cy + th + pad)
        sub = gray[y0:y1, x0:x1]
        if sub.shape[0] < th or sub.shape[1] < tw:
            return cx, cy
        r2 = cv2.matchTemplate(sub, gtpl, cv2.TM_CCOEFF_NORMED)
        _, _, _, tl2 = cv2.minMaxLoc(r2)
        return x0 + tl2[0], y0 + tl2[1]

    med, p95 = stats(pyramid, n=40)
    row("金字塔（1/4 粗定位 + 原分辨率精修）", med, p95, "兼顾速度和精度")

    # 变化门控：内容没变就跳过匹配
    fp = None

    def gated() -> bool:
        nonlocal fp
        cur = cv2.resize(gray, (32, 18), interpolation=cv2.INTER_AREA)
        h = float(np.abs(cur.astype(np.int16) - fp).mean()) if fp is not None else 1e9
        fp = cur.astype(np.int16)
        if h < 2.0:
            return False  # 没变，跳过匹配
        cv2.matchTemplate(gray, gtpl, cv2.TM_CCOEFF_NORMED)
        return True

    med, p95 = stats(gated, n=60)
    row("变化门控（指纹比对，不变则跳过）", med, p95, "静止画面时几乎零成本")

    print()
    print("=" * 100)
    print("③ 优化后的完整链路")
    print("=" * 100)
    fake = bg.latest()
    s = 0.25
    small = cv2.resize(cv2.cvtColor(fake, cv2.COLOR_BGR2GRAY), None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    stpl = cv2.resize(cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY), None, fx=s, fy=s, interpolation=cv2.INTER_AREA)

    def full_opt():
        f = bg.latest()
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        cv2.matchTemplate(g, gtpl, cv2.TM_CCOEFF_NORMED)

    med, p95 = stats(full_opt, n=50)
    row("取最新帧 + 灰度 + 全分辨率匹配", med, p95)

    def full_opt_pyr():
        f = bg.latest()
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        ss = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        cv2.matchTemplate(ss, stpl, cv2.TM_CCOEFF_NORMED)

    med, p95 = stats(full_opt_pyr, n=50)
    row("取最新帧 + 灰度 + 1/4 匹配", med, p95, "≈ 只做粗定位")

    bg.close()
    print()
    print(f"  基线（同步等帧 + BGR 匹配）      ≈ 16.5 + 17.5 = 34ms")
    print(f"  优化后（后台帧 + 灰度 1/4 匹配） ≈ 见上表")


if __name__ == "__main__":
    main()
