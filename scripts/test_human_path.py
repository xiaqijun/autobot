"""可视化验证：拟人轨迹 vs 机器人式移动。

用后台线程高频采样真实光标位置，画出轨迹，并给出量化指标：
  · 路径长度 / 直线距离   （=1 表示完美直线，人手通常 >1）
  · 平均速度 / 峰值速度   （人手有明显的加速-减速）
  · 轨迹弯曲的"侧偏"幅度
"""

from __future__ import annotations

import math
import threading
import time

from autobot import JDKeyDevice, cursor

W, H = 76, 22


class Recorder:
    """后台线程采样光标位置。"""

    def __init__(self, interval: float = 0.003) -> None:
        self.points: list[tuple[int, int, float]] = []
        self._stop = threading.Event()
        self._interval = interval
        self._th: threading.Thread | None = None

    def __enter__(self) -> "Recorder":
        self._t0 = time.perf_counter()
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._th:
            self._th.join(timeout=1.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            x, y = cursor.position()
            self.points.append((x, y, time.perf_counter() - self._t0))
            time.sleep(self._interval)


def analyze(points: list[tuple[int, int, float]]) -> dict:
    pts = [(x, y) for x, y, _ in points]
    ts = [t for _, _, t in points]
    # 去掉采样期间没有实际位移的重复点
    uniq: list[tuple[int, int]] = []
    for p in pts:
        if not uniq or p != uniq[-1]:
            uniq.append(p)
    if len(uniq) < 3:
        return {}

    path = sum(
        math.dist(uniq[i - 1], uniq[i]) for i in range(1, len(uniq))
    )
    line = math.dist(uniq[0], uniq[-1])
    speeds = [
        math.dist(uniq[i - 1], uniq[i]) / max(1e-6, ts[i] - ts[i - 1])
        for i in range(1, min(len(uniq), len(ts)))
    ]
    speeds = [s for s in speeds if s > 0]
    # 对起终点连线的最大侧偏
    x0, y0 = uniq[0]
    x1, y1 = uniq[-1]
    ln = max(1e-6, math.dist((x0, y0), (x1, y1)))
    dev = max(
        abs((x1 - x0) * (y0 - p[1]) - (x0 - p[0]) * (y1 - y0)) / ln for p in uniq
    )
    return {
        "直线距离": line,
        "路径长度": path,
        "弯曲比": path / line if line > 1 else float("nan"),
        "最大侧偏": dev,
        "平均速度": sum(speeds) / len(speeds) if speeds else 0,
        "峰值速度": max(speeds) if speeds else 0,
        "速度峰均比": (max(speeds) / (sum(speeds) / len(speeds))) if speeds else 0,
        "样点数": len(uniq),
    }


def plot(points: list[tuple[int, int, float]], title: str) -> None:
    uniq: list[tuple[int, int]] = []
    for x, y, _ in points:
        if not uniq or (x, y) != uniq[-1]:
            uniq.append((x, y))
    if len(uniq) < 2:
        print("(轨迹点太少)")
        return
    xs = [p[0] for p in uniq]
    ys = [p[1] for p in uniq]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    spanx = max(1, maxx - minx)
    spany = max(1, maxy - miny)
    grid = [[" "] * W for _ in range(H)]
    for i, (x, y) in enumerate(uniq):
        gx = int((x - minx) / spanx * (W - 1))
        gy = int((y - miny) / spany * (H - 1))
        ch = "o" if i == 0 else ("X" if i == len(uniq) - 1 else "*")
        grid[gy][gx] = ch
    print(f"  {title}   ({minx},{miny}) -> ({maxx},{maxy})")
    print("  ┌" + "─" * W + "┐")
    for row in grid:
        print("  │" + "".join(row) + "│")
    print("  └" + "─" * W + "┘")
    print("   o=起点  X=终点  *=途经点")


def main() -> None:
    origin = cursor.position()

    def run(name: str, fn) -> None:
        cursor.set_position(300, 800)
        time.sleep(0.15)
        with Recorder() as rec:
            fn()
        time.sleep(0.1)
        print("=" * 80)
        print(f"【{name}】")
        print("=" * 80)
        plot(rec.points, name)
        info = analyze(rec.points)
        for k, v in info.items():
            print(f"    {k:<8} = {v:,.1f}" if isinstance(v, float) else f"    {k:<8} = {v}")
        print()

    with JDKeyDevice() as km:
        run("拟人轨迹", lambda: km.move_human(700, -300))

        def robot() -> None:
            # 典型"机器人"做法：直线、匀速、大步长
            km.mouse(0, 127, -54)
            time.sleep(0.05)
            km.mouse(0, 127, -54)
            time.sleep(0.05)
            km.mouse(0, 127, -54)
            time.sleep(0.05)
            km.mouse(0, 127, -54)
            time.sleep(0.05)
            km.mouse(0, 100, -44)

        run("机器人直线移动", robot)

        run("拟人轨迹（再来一次，看随机性）", lambda: km.move_human(700, -300))

    cursor.set_position(*origin)
    print(f"光标已还原到 {origin}")


if __name__ == "__main__":
    main()
