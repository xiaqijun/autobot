"""按窗口抓屏（Windows.Graphics.Capture），用于抓被遮挡的后台窗口。

为什么用 WGC 而不是 DXGI：
  - **DXGI 桌面复制只能看到"桌面合成后的结果"** —— 窗口被挡住就只能拿到遮挡物
  - **WGC 抓的是"指定窗口自己的合成表面"** —— 跟谁盖在上面无关

能力边界（已实测）：
  ┌────────────┬──────┬────────────┐
  │ 窗口状态   │ DXGI │ WGC（本模块）│
  ├────────────┼──────┼────────────┤
  │ 前台显示   │  ✅  │     ✅      │
  │ 被遮挡     │  ❌  │     ✅      │
  │ 最小化     │  ❌  │     ❌      │  ← DWM 停止合成，任何 API 都拿不到
  └────────────┴──────┴────────────┘

帧率说明：**上限 = 目标窗口的渲染刷新率**（通常 60fps），实测 60.4fps / 帧间隔 16.69ms。
多客户端场景务必限帧 —— 1920x1080 一帧就是 8MB，10 个客户端全速会到 3.7GB/s。

内存说明：**每个抓取器约 12.6MB**（实测）。
其中只有一小部分是 ``region`` 对应的帧缓冲，**大头是 WGC 为整个窗口分配的 D3D 纹理**
（原窗口 BGRA 1936x1048 就有 8.1MB，帧池通常 2 个）。
所以 ``region`` **省不了这块内存**，它只让"拷贝出来的数据"变小。
按窗口尺寸推算：10 个 1920x1080 客户端约 **130MB 常驻**、单核约 **13% CPU**。

实测数据与完整验证过程见 ``docs/verification.md`` §5。


关于 ``windows-capture`` 的接口事实（读过它的源码后确认，不是猜的）
--------------------------------------------------------------------------
1. ``frame_handler`` / ``closed_handler`` 是 ``WindowsCapture.__init__`` 里设的
   **实例属性**，不是类属性（所以 ``hasattr(WindowsCapture, ...)`` 是 False，别被误导）。
   ``@capture.event`` 只是按函数名分发的语法糖：函数必须叫 ``on_frame_arrived``
   或 ``on_closed``，否则抛 ``ValueError``。
   **直接给这两个属性赋值可以绕开命名限制**，本模块就是这么做的。

2. **必须在 ``start_free_threaded()`` 之前设好 handler**，否则它直接抛
   ``RuntimeError("on_frame_arrived Event Handler Is Not Set")``。

3. ``frame.frame_buffer`` 是 ``(H, W, 4)`` 的 **BGRA 零拷贝视图**，
   底层是原生内存，回调返回后会被复用 —— **必须复制出去**，否则拿到的是脏数据。

4. ``frame.convert_to_bgr()`` **不是就地转换**，它返回一个新的 ``Frame``，
   其 buffer 是 ``frame_buffer[:, :, :3]`` 的**视图**（依然零拷贝、依然会失效）。
   所以别用它，直接自己切 ``[:, :, :3]`` 再 ``np.array(..., copy=True)`` 更清楚。

5. ``start_free_threaded()`` 返回的 ``CaptureControl`` 有
   ``stop()`` / ``wait()`` / ``is_finished``；接口就绪时会自动处理
   ``WM_QUIT`` / 会话失效，退出路径不用自己清理消息循环。
"""

from __future__ import annotations

import threading
import time

import numpy as np

__all__ = ["WindowGrabber", "GrabberPool", "GrabError", "Region"]

Region = tuple[int, int, int, int]  # (x1, y1, x2, y2)，窗口内相对坐标


class GrabError(RuntimeError):
    """抓屏相关错误。"""


class WindowGrabber:
    """按窗口句柄抓屏，后台持续抓，:meth:`latest` 零等待。

    :param hwnd: 目标窗口句柄（HWND）。用句柄而不是窗口名，
        避免"子串匹配抓到标题相似的别的窗口"。
    :param fps: 目标帧率。多客户端场景建议 1~5。
    :param region: 只保留这块区域（窗口内坐标 ``(x1, y1, x2, y2)``），
        大幅省内存和 CPU。**越界部分会被静默裁掉**（Python 切片语义），
        所以拿首帧后用 ``stats['shape']`` 核对一下实际尺寸，
        别让下游的坐标换算基于错误的前提。
    :param cursor: 是否把鼠标指针画进画面。默认关（指针会挡住目标元素）。
    :param draw_border: 是否保留 WGC 的黄色边框。默认关。
    """

    def __init__(
        self,
        hwnd: int,
        *,
        fps: float = 2.0,
        region: Region | None = None,
        cursor: bool = False,
        draw_border: bool = False,
        dirty_region: bool = False,
        ready_timeout: float = 8.0,
    ) -> None:
        from windows_capture import WindowsCapture

        self.hwnd = int(hwnd)
        self.region = region
        self.fps = fps

        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._stamp: float = 0.0
        self._count = 0
        self._shape: tuple[int, ...] | None = None
        self._closed = threading.Event()
        self._ready = threading.Event()

        interval = int(1000 / fps) if fps and fps > 0 else None
        self._capture = WindowsCapture(
            cursor_capture=cursor,
            draw_border=draw_border,
            window_hwnd=self.hwnd,
            minimum_update_interval=interval,
            dirty_region=dirty_region,
        )
        # 直接设 handler，绕开 event() 按函数名分发的限制
        self._capture.frame_handler = self._on_frame
        self._capture.closed_handler = self._on_closed

        self._control = self._capture.start_free_threaded()
        if ready_timeout > 0:
            self._ready.wait(ready_timeout)

    # ------------------------------------------------------------------ 内部

    def _on_frame(self, frame, control) -> None:  # noqa: ANN001
        try:
            buf = frame.frame_buffer
            if self.region is not None:
                x1, y1, x2, y2 = self.region
                buf = buf[y1:y2, x1:x2]
            # frame_buffer 是零拷贝视图，回调返回后底层内存会被复用 —— 必须复制
            data = np.array(buf[:, :, :3], copy=True)
        except Exception:  # noqa: BLE001
            return
        with self._lock:
            self._frame = data
            self._shape = data.shape
            self._stamp = time.monotonic()
            self._count += 1
        self._ready.set()

    def _on_closed(self) -> None:
        self._closed.set()
        self._ready.set()

    # ------------------------------------------------------------------ 对外

    def wait_ready(self, timeout: float = 5.0) -> bool:
        """等待首帧。返回 False 说明拿不到画面（多半是窗口最小化了）。"""
        return self._ready.wait(timeout) and self._frame is not None

    def latest(self) -> np.ndarray | None:
        """取最新一帧（BGR，``(H, W, 3)``）。零等待，没抓到时返回 None。

        .. note::
           拿到的画面**最多旧 ``1/fps`` 秒**。这是刻意的取舍：
           把"等待"移出关键路径，代价是画面新鲜度。
        """
        with self._lock:
            return None if self._frame is None else self._frame

    def _age_unlocked(self) -> float:
        """帧龄（秒）。从没抓到过返回 ``inf``。

        .. warning::
           **调用方必须已经持有 ``self._lock``。**
           存在的意义就是给 ``age`` 和 ``stats`` 共用 —— 它俩不能互相调用：
           ``stats`` 持有锁时再去调 ``age``，就会在同一把锁上二次加锁，
           而 ``threading.Lock`` 不可重入，**会当场死锁**（本模块第一版就是这么挂的，
           表现是调用 ``stats`` 后整个进程无声无息地停住）。
        """
        return float("inf") if self._stamp == 0.0 else time.monotonic() - self._stamp

    @property
    def age(self) -> float:
        """最新一帧距今多少秒；从没抓到过返回 ``inf``。"""
        with self._lock:
            return self._age_unlocked()

    @property
    def stats(self) -> dict:
        with self._lock:
            return {
                "hwnd": self.hwnd,
                "frames": self._count,
                "shape": self._shape,
                # 必须用 _age_unlocked：这里持着锁，不能再走 self.age
                "age": self._age_unlocked(),
                "closed": self._closed.is_set(),
                "region": self.region,
                "fps": self.fps,
            }

    @property
    def is_alive(self) -> bool:
        """窗口还开着、抓取还没断。"""
        return not self._closed.is_set()

    CLOSE_TIMEOUT = 3.0
    """close() 最多等抓帧线程这么久 ✓（等不到就放手 —— 见下 ✓）"""

    def close(self) -> None:
        """请求停止抓取，**最多等 :data:`CLOSE_TIMEOUT` 秒** ✓

        .. important::
           库的 ``control.wait()`` **没有超时** ✗ —— 实测它会**永远卡住**
           （现场：面板整个僵在"抓帧"这一步上 —— CPU 0、日志不动、
           "停"也无能为力 ✗✓✓）。它会卡是因为抓帧线程收尾时撞上了
           罕见状态（设备/帧投递时序 ✓），不是每次都卡 ✗。

           所以这里**自己开一个线程去等**，等不到就放手 ✓ ——
           卡住的只会是那个后台线程，调用方照常往下走 ✓。
        """
        try:
            self._control.stop()
        except Exception:  # noqa: BLE001
            pass
        waited = threading.Event()
        threading.Thread(target=self._wait_quiet, args=(waited,),
                         daemon=True).start()
        waited.wait(self.CLOSE_TIMEOUT)      # 到点就走，绝不无限等 ✓

    def _wait_quiet(self, waited: threading.Event) -> None:
        try:
            self._control.wait()
        except Exception:  # noqa: BLE001
            pass
        waited.set()

    def __enter__(self) -> "WindowGrabber":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class GrabberPool:
    """同时跟踪多个窗口，各自独立限帧。

    典型用法（7 个 EVE 客户端，后台那 6 个低频巡检）::

        pool = GrabberPool()
        pool.add(hwnd1, fps=2.0, region=(0, 0, 640, 480))
        pool.add(hwnd2, fps=1.0)
        ...
        frame = pool.latest(hwnd1)
        pool.close()
    """

    def __init__(self) -> None:
        self._grabbers: dict[int, WindowGrabber] = {}

    def add(self, hwnd: int, **kw) -> WindowGrabber:
        hwnd = int(hwnd)
        if hwnd in self._grabbers:
            raise GrabError(f"窗口 0x{hwnd:X} 已经在池子里了")
        g = WindowGrabber(hwnd, **kw)
        self._grabbers[hwnd] = g
        return g

    def get(self, hwnd: int) -> WindowGrabber | None:
        return self._grabbers.get(int(hwnd))

    def latest(self, hwnd: int) -> np.ndarray | None:
        g = self.get(hwnd)
        return None if g is None else g.latest()

    def remove(self, hwnd: int) -> None:
        g = self._grabbers.pop(int(hwnd), None)
        if g is not None:
            g.close()

    def report(self) -> list[dict]:
        """各窗口的抓取状态，用于排查"哪个客户端拿不到画面"。"""
        return [g.stats for g in self._grabbers.values()]

    def close(self) -> None:
        for g in list(self._grabbers.values()):
            g.close()
        self._grabbers.clear()

    def __enter__(self) -> "GrabberPool":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
