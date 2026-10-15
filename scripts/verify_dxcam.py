"""验证 dxcam 的 grab() 到底是不是"真的抓帧"。

做法：在画面持续变化时（用驱动设备的空报文无意义，这里直接看时间戳），
连续 grab 并检查返回的对象是否每次都不同，再用 video 模式测持续帧率。
"""

from __future__ import annotations

import time

import dxcam
import numpy as np


def main() -> None:
    cam = dxcam.create(output_color="BGR")
    if cam is None:
        print("dxcam 初始化失败")
        return

    print("=== 1) grab() 是否返回新帧 ===")
    frames = []
    for i in range(6):
        f = cam.grab()
        frames.append(None if f is None else id(f))
        time.sleep(0.05)
    print(f"  连续 6 次 grab 的对象 id: {frames}")
    uniq = len({x for x in frames if x is not None})
    print(f"  不同对象数: {uniq}  → {'每次都是新帧' if uniq == 6 else '存在复用/缓存'}")

    print()
    print("=== 2) 单次 grab 的真实耗时（强制等待新帧）===")
    cam.release()
    cam = dxcam.create(output_color="BGR")
    ts = []
    for _ in range(30):
        t0 = time.perf_counter()
        f = cam.grab()
        ts.append(time.perf_counter() - t0)
        if f is None:
            pass
        time.sleep(0.01)  # 让画面有机会更新
    ts.sort()
    print(f"  中位 {ts[len(ts)//2]*1000:.2f}ms   最小 {ts[0]*1000:.2f}ms   最大 {ts[-1]*1000:.2f}ms")

    print()
    print("=== 3) video 模式：持续抓取 3 秒，数实际帧数 ===")
    cam.release()
    cam = dxcam.create(output_color="BGR")
    cam.start(target_fps=144, video_mode=True)
    t0 = time.perf_counter()
    seen = {}
    last = None
    count = 0
    while time.perf_counter() - t0 < 3.0:
        f = cam.get_latest_frame()
        if f is None:
            continue
        count += 1
        key = f[0, 0].tobytes()
        seen[key] = seen.get(key, 0) + 1
        last = f
    dt = time.perf_counter() - t0
    cam.stop()
    print(f"  实际拿到 {count} 帧 / {dt:.2f}s = {count/dt:.0f} fps")
    print(f"  画面内容不同的帧种类: {len(seen)}（静止桌面时只有 1~2 种属正常）")

    cam.release()

    print()
    print("=== 4) 全屏 grab 的像素完整性 ===")
    cam = dxcam.create(output_color="BGR")
    f = cam.grab()
    if f is not None:
        print(f"  形状 {f.shape}  均值 {f.mean():.1f}  是否全黑: {f.max() == 0}")
    cam.release()


if __name__ == "__main__":
    main()
