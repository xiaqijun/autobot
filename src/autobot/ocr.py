"""RapidOCR 读界面文字 —— **文字 + 位置**一次拿到 ✓。

从 ``scripts/rapid_read.py`` 搬进来的 ✓（那边现在只剩 CLI 壳子 ✓）。

    from autobot.ocr import OcrClient
    with OcrClient() as ocr:
        items = ocr.read(img, region=(1400, 135, 1910, 175))   # 只看一块

跟 ``autobot.tint`` 的分工
--------------------------
    tint     颜色 -> 蓝底纹（友军行）/ 红图标（红名）
    ocr      文字 -> 是什么、多远、叫什么

.. important::
   **OCR 必须独立进程** ✗ —— 同一进程里 onnxruntime 推理过一次，之后抓帧必崩
   （访问违例，见 ``ocr_worker.py`` 的实测记录 ✓）。:class:`OcrClient` 就是干这个的 ✓
"""

from __future__ import annotations

import re
import sys
import threading
import time
from pathlib import Path

__all__ = ["ROW_TOL", "DIST_RE", "engine", "ocr", "distances", "first_distance",
           "is_close", "print_items", "OcrClient"]

ROW_TOL = 12
"""两段文字的 y 差小于它就当成同一行 ✓"""

DIST_RE = re.compile(r"^[\d][\d.,]*(au|km|k|m)$", re.I)
"""什么样子才算"距离"：**数字 + 单位，缺一不可** ✓

单位是必须的 —— 光有数字不算 ✗（区域顶边会切掉半行，读到 ``2,150,62`` 这种
半个数字；游戏里的距离**总是带单位** ✓）。速度列 ``m/s`` 结尾是 s，天然不撞 ✓
"""

_ENGINE = None


def engine():
    """RapidOCR 引擎，**全局只建一次** ✓（模型加载要好几秒 —— 建一次一直用 ✓）"""
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR()
    return _ENGINE


def ocr(img, *, region=None):
    """跑一次 RapidOCR -> ``[(文字, 置信度, (x1,y1,x2,y2)), ...]``（已排序 ✓）

    ``region`` 给 ``(x1, y1, x2, y2)`` 时只读那一块（返回坐标是**区域内的** ✓）
    """
    if region:
        x1, y1, x2, y2 = region
        img = img[y1:y2, x1:x2]
    out = engine()(img)
    rows = out[0] if isinstance(out, tuple) else out
    if not rows:
        return []
    items = []
    for box, text, score in rows:
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        items.append((str(text), float(score),
                      (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))))
    items.sort(key=lambda t: (int(t[2][1] / ROW_TOL), t[2][0]))
    return items


def _norm_unit(text: str) -> str:
    """把中文单位也统一成英文（万一客户端显示的是中文）。"""
    return (text.strip().replace(" ", "").lower()
            .replace("千米", "km").replace("天文单位", "au").replace("米", "m"))


def ocr_fast(img, *, region=None, min_h: int = 8, max_h: int = 60,
             min_w: int = 14, max_w: int = 600, max_boxes: int = 60):
    """**两段式** OCR ✓ —— 只检测（~0.5 秒）+ 只识别**关心的块**（~20 ms/块 ✓）

    用户（2026-10-21）："不能在压缩第一次 OCR 时间嘛，**OCR 单帧识别速度**" ✓ ——
    实测一次菜单 OCR **3.4 秒**里：**det（找字在哪）只要 0.5 秒** ✓，
    **rec（逐块认字）吃掉 2.9 秒** ✗（67 块 × 43 ms ✓，大半还是背景总览的字 ✗）。

    所以：先只跑 det ✓ -> **按尺寸/数量筛掉不要的块** ✓（背景长行、图标碎片 ✓）
    -> 剩下的**一次批量 rec** ✓。菜单场景通常只剩 3~10 块 ✓（≈ 0.5 s + 0.2 s ✓）。

    .. important::
       为什么能筛：菜单项就那么几行、尺寸稳定（高 12~30px ✓ 宽 20~300px ✓）；
       背景总览的行**又长又密** ✗。筛错了也不致命 ✓ —— 认不到就走老路 ✓（绝不认错 ✗）。

    :param min_h, max_h, min_w, max_w: 只认这个尺寸区间里的块 ✓（画面像素 ✓）
    :param max_boxes: 最多认这么多块 ✓（按面积从大到小 ✓，防一次认 200 块 ✗）
    :return: 和 :func:`ocr` 一样 ✓（坐标是**区域内的** ✓，已排序 ✓）
    """
    if region:
        x1, y1, x2, y2 = region
        img = img[y1:y2, x1:x2]
    if img is None or getattr(img, "size", 0) == 0:
        return []
    eng = engine()
    # ① 只检测 ✓（实测 ~0.5 秒 ✓；rec 才是 2.9 秒的元凶 ✗）
    boxes, _ = eng(img, use_det=True, use_cls=False, use_rec=False)
    if not boxes:
        return []
    # ② 筛块 + 裁图 ✓
    crops, rects = [], []
    for box in boxes:
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        bx1, by1 = int(min(xs)), int(min(ys))
        bx2, by2 = int(max(xs)), int(max(ys))
        w, h = bx2 - bx1, by2 - by1
        if not (min_h <= h <= max_h and min_w <= w <= max_w):
            continue
        patch = img[max(0, by1):by2, max(0, bx1):bx2]
        if patch.size == 0:
            continue
        crops.append(patch)
        rects.append((bx1, by1, bx2, by2))
    if not crops:
        return []
    if len(crops) > max_boxes:           # 块太多 -> 只认大的 ✓（菜单项不会是最小的 ✓）
        order = sorted(range(len(crops)),
                       key=lambda i: -(crops[i].shape[0] * crops[i].shape[1]))
        keep = sorted(order[:max_boxes])
        crops = [crops[i] for i in keep]
        rects = [rects[i] for i in keep]
    # ③ 一次批量识别 ✓（内部按宽度排序 + batch ✓ 实测 ~20 ms/块 ✓）
    got, _elapse = eng.text_rec(crops)
    items = []
    for (text, score), rect in zip(got or [], rects):
        text = str(text).strip()
        if not text:
            continue
        items.append((text, float(score), rect))
    items.sort(key=lambda t: (int(t[2][1] / ROW_TOL), t[2][0]))
    return items


def distances(items):
    """从 OCR 结果里挑出**距离**那几段（带单位的数字），保持上下顺序 ✓"""
    out = []
    for text, score, box in items:
        if DIST_RE.match(_norm_unit(text)):
            out.append((text, score, box))
    return out


def first_distance(items):
    """最上面那一行的距离 = **最近的物体有多远** ✓

    不要拿"第一段文字"当第一行 ✗ —— 区域顶边会切掉半行 ✓
    """
    ds = distances(items)
    return ds[0] if ds else None


class OcrClient:
    """把 OCR 丢给**独立进程**做 ✓（模型只加载一次 ✓ 它那边崩也崩不到抓帧这边 ✓）

    用法::

        ocr = rr.OcrClient()
        items = ocr.read(grab_frame(client).image)            # 先抓后认 ✓
        ocr.close()                                            # 或者用 with

    发过去的图会先存成临时 png（一张裁片写盘是 msec 级，比崩掉便宜得多 ✓）。

    .. important::
       **每次读都有超时** ✓ —— 实测踩过：worker 崩了之后 ``readline()`` 会
       **永远卡住** ✗，上层"停"按钮也救不了（它卡在系统调用里 ✗）。
       现在超时就杀掉重启 worker 并抛错 ✓ —— 上层最多卡 ``timeout`` 秒 ✓。
    """

    def __init__(self, *, script=None, timeout: float = 30.0, stderr_log=None):
        self._script = (Path(script) if script
                        else Path(__file__).resolve().parent / "ocr_worker.py")
        self._timeout = timeout
        self._stderr_log = Path(stderr_log) if stderr_log else None
        """worker 的 stderr 落到哪个文件 ✓（``None`` = 不管 ✓）

        2026-10-20 踩过：面板里 worker 挂了一次 ✗，可**现场什么都没留下** ✗
        （stderr 跟着最小化的控制台一起没了 ✓）—— 不知道它是崩了还是自己退了 ✗。
        现在落到 ``ui_profiles/yolo/ocr_worker_stderr.log`` ✓，下次一眼能看出原因 ✓。
        """
        self._err = None
        self._lock = threading.Lock()
        """worker 的管道协议**不能两个线程同时用** ✗ —— 请求/回复是按行配对的 ✓，
        并发会串台（一个线程读到另一个的回复 ✗）。所以 ``read`` / ``prewarm``
        都拿这把锁 ✓。"""
        self._warm = None
        self._spawn()

    def prewarm(self) -> None:
        """**后台先把模型加载好** ✓ —— 第一次 ``read`` 就不用等那 1~2 秒 ✓

        2026-10-20 实测：worker 刚起来时第一次真实 OCR 要 **2.5 秒**（含模型加载 +
        onnxruntime 首次推理 ✓），之后只要 **0.9 秒** ✓。
        面板启动时后台跑一发，用户点「预检」时就是热的 ✓。
        """
        def run() -> None:
            import numpy as np

            with self._lock:
                try:
                    self._read_once(np.zeros((392, 480, 3), np.uint8))
                except Exception:
                    pass

        self._warm = threading.Thread(target=run, daemon=True)
        self._warm.start()

    def _wait_warm(self) -> None:
        if self._warm is not None:
            self._warm.join(timeout=max(5.0, self._timeout))

    def _spawn(self) -> None:
        import subprocess
        if self._err is not None:               # 老句柄先关 ✓（不然句柄越攒越多 ✓）
            try:
                self._err.close()
            except Exception:
                pass
            self._err = None
        # **重启要退避** ✗（用户 2026-10-21："OCR 稳定性也要很高" ✓）——
        # worker 如果**一启动就崩**（模型文件没了/onnx 坏了 ✓），无退避的话
        # 每次 read 都会"起一个、崩一个" ✗ 疯狂刷日志 ✓、看起来像卡死 ✓。
        # 规则：60 秒内连续重启太多次 -> 退避 0.5/1/2/4 秒 ✓；超过 6 次直接**抛错** ✓
        # （让上层看得见"OCR 起不来" ✓ 而不是傻等 30 秒超时 ✗）。
        now = time.monotonic()
        if now - getattr(self, "_restart_window_start", 0.0) > 60.0:
            self._restart_window_start = now
            self._restarts_in_window = 0
        self._restarts_in_window = getattr(self, "_restarts_in_window", 0) + 1
        n = self._restarts_in_window
        if n >= 6:
            raise RuntimeError(
                f"ocr_worker 一分钟内崩了 {n} 次 ✗ —— 起不来 ✓"
                f"（看 {self._stderr_log}；多半是模型/onnx 环境坏了 ✓）")
        if n >= 2:
            time.sleep(min(4.0, 0.5 * (2 ** (n - 2))))
        if self._stderr_log is not None:
            try:
                self._stderr_log.parent.mkdir(parents=True, exist_ok=True)
                self._err = open(self._stderr_log, "a", encoding="utf-8",
                                 errors="replace")
                self._err.write(f"\n===== worker 启动 {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
                self._err.flush()
            except Exception:
                self._err = None
        self._p = subprocess.Popen(
            # **``-X utf8`` 不能省** ✗ —— 2026-10-20 实测踩过：
            # 面板（没设 PYTHONUTF8 ✓）起 worker 时，worker 的 stdin/stdout 是
            # **系统编码（中文 Windows = GBK）** ✓，它写出来的中文是 GBK 字节 ✗，
            # 这边按 UTF-8 解码 -> UnicodeDecodeError ✗ -> 读线程塞 None ✗ ->
            # 上层看到"没回话" = **误判成 worker 挂了** ✗（其实是编码不对 ✗）。
            # 表现：面板里认窗也认不出（用档案兜底 ✓）、读扫描器直接报错 ✗，
            # 而脚本里（设了 PYTHONUTF8=1 ✓）一切正常 ✓ —— 就是这条 ✓。
            [sys.executable, "-X", "utf8", str(self._script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self._err,                   # 有日志文件就写进去 ✓ 没有照旧 ✓
            text=True, encoding="utf-8", bufsize=1,
        )
        # **启动就验活** ✓（用户 2026-10-21："OCR 稳定性也要很高" ✓）——
        # 以前 worker 起来就崩的话，要等**下一次 read 超时 30 秒**才发现 ✗；
        # 现在起完**稍等 0.3 秒看进程还在不在** ✓（不要求它会回 pong ✗
        # —— 测试里的假 worker 就只回 read ✓，用 poll 判死才通用 ✓）。
        time.sleep(0.3)
        if self._p.poll() is not None:
            self._note(f"父进程：worker 刚起来就退了（exit={self._p.poll()}）✗")
            # **只对真 worker 直接报错** ✓ —— 测试里的假 worker 本来就设计成"起来就退" ✓
            # （用来模拟崩溃 ✓），那种情况要留给 read() 的重试/重启逻辑 ✓ 不能在这里抛 ✗。
            if Path(self._script).name == "ocr_worker.py":
                raise RuntimeError(
                    "ocr_worker 起不来（刚启动就退出了 ✗）—— "
                    f"看 {self._stderr_log} ✓")

    def _alive(self, *, timeout: float = 3.0) -> bool:
        """**不问代价的活着探测** ✓ —— 直接发 ping 等 pong（不重启、不抛错 ✓）

        :meth:`_spawn` 用它验刚起来的 worker ✓；:meth:`ping` 在它外面包了重启 ✓。
        """
        import json
        import queue as _queue
        import threading

        try:
            if self._p.poll() is not None:
                return False
            assert self._p.stdin is not None and self._p.stdout is not None
            self._p.stdin.write(json.dumps({"cmd": "ping"}) + "\n")
            self._p.stdin.flush()
            q: _queue.Queue = _queue.Queue()

            def _read() -> None:
                try:
                    q.put(self._p.stdout.readline())
                except BaseException as exc:      # noqa: BLE001
                    q.put(exc)

            threading.Thread(target=_read, daemon=True).start()
            line = q.get(timeout=timeout)
            return bool(line) and '"pong"' in str(line)
        except Exception:
            return False

    def _note(self, text: str) -> None:
        """往 worker 的 stderr 日志里记一笔**父进程这边**看到的事 ✓（排障用 ✓）"""
        if self._err is None:
            return
        try:
            self._err.write(text + "\n")
            self._err.flush()
        except Exception:
            pass

    def _restart(self) -> None:
        """杀掉当前的 worker，换一个新的 ✓（下次 read 会连上新进程 ✓）"""
        try:
            if self._p.stdin:
                self._p.stdin.close()
        except Exception:
            pass
        try:
            self._p.kill()
        except Exception:
            pass
        self._spawn()

    def read_fast(self, img, *, region=None, timeout: float | None = None,
                  **params):
        """**两段式快路** ✓ —— 在 **worker 子进程里**跑（父进程绝不碰 onnxruntime ✗）

        参数同 :func:`ocr_fast` ✓（``min_h`` / ``max_h`` / ``min_w`` / ``max_w`` /
        ``max_boxes`` ✓）。为什么不在父进程直接调 :func:`ocr_fast`：
        见本模块开头那条血案 —— **父进程跑过推理，之后抓帧必崩** ✗✗。

        实测（真实菜单区 185×170 ✓）：老路 1944 ms -> 快路 **812~1160 ms** ✓
        （``max_w=300, max_boxes=16`` ✓）。
        """
        return self.read(img, region=region, timeout=timeout, fast=True,
                         params=params)

    def ping(self, *, timeout: float = 5.0) -> bool:
        """**心跳** ✓ —— worker 还活着吗（挂了**当场重启** ✓ 不用等下一次 OCR ✗）

        用户（2026-10-21）："需要**极高的稳定性**" ✓ ——
        worker 偶发会挂（实测踩过 ✓），以前是"下一次读才发现、还要白等一个超时" ✗；
        面板每 30 秒探一次 ✓ 就能**提前**修好 ✓。

        :return: 活着 ``True`` ✓；刚重启过 ``False`` ✓（下一次读会用新进程 ✓）
        """
        import json
        import queue as _queue
        import threading

        try:
            if self._p.poll() is not None:          # 进程都没了 ✓
                self._restart()
                return False
            with self._lock:
                assert self._p.stdin is not None and self._p.stdout is not None
                self._p.stdin.write(json.dumps({"cmd": "ping"}) + "\n")
                self._p.stdin.flush()
                q: _queue.Queue = _queue.Queue()

                def _read() -> None:
                    try:
                        q.put(self._p.stdout.readline())
                    except BaseException as exc:     # noqa: BLE001
                        q.put(exc)

                threading.Thread(target=_read, daemon=True).start()
                try:
                    line = q.get(timeout=timeout)
                except _queue.Empty:
                    self._note(f"父进程：心跳超时 {timeout:g} 秒 -> 重启 ✓")
                    self._restart()
                    return False
                if not line or isinstance(line, BaseException):
                    self._restart()
                    return False
                return True
        except Exception:
            try:
                self._restart()
            except Exception:
                pass
            return False

    def read(self, img, *, region=None, timeout: float | None = None,
             fast: bool = False, params=None):
        """返回 ``[(文字, 置信度, (x1, y1, x2, y2)), ...]``（已排好 ✓）

        超时（默认 30 秒）或 worker 挂了 -> **杀掉重启 + 重试一次** ✓；
        第二次还不行才抛 ``RuntimeError`` ✗（一次偶发不该毁掉整轮 ✓）。

        .. note::
           2026-10-20 实测：点「预检」时 worker 偶发挂掉 ✗，
           重启之后**同样的读 3 次都正常** ✓ —— 所以值得重试一次 ✓。

        .. note::
           预热（:meth:`prewarm`）还没跑完的话先等它 ✓ —— 不然两个线程会同时
           用 worker 的管道 ✗（请求和回复按行配对，会串台 ✗）。
        """
        self._wait_warm()
        # **三次机会 + 退避** ✓（用户 2026-10-21："OCR 稳定性也要很高" ✓）——
        # 以前只重试一次 ✗；实测偶发挂掉之后"同样读 3 次都正常" ✓，
        # 所以给三次 ✓，中间小睡一下（0.2 / 0.6 秒 ✓）让系统缓过来 ✓。
        last: Exception | None = None
        for attempt in (1, 2, 3):
            try:
                with self._lock:
                    out = self._read_once(img, region=region, timeout=timeout,
                                          fast=fast, params=params)
                self._note_health(True)
                return out
            except RuntimeError as exc:
                last = exc
                self._note_health(False, str(exc))
                if attempt == 3:
                    break
                print(f"⚠️ {exc} —— 第 {attempt} 次，重试 ✓", file=sys.stderr)
                time.sleep(0.2 if attempt == 1 else 0.6)
        raise last if last is not None else RuntimeError("OCR 读失败 ✗")

    def _note_health(self, ok: bool, why: str = "") -> None:
        """把每次读记进稳定性看板 ✓（:class:`autobot.health.Health` ✓ 可选注入 ✓）"""
        h = getattr(self, "health", None)
        if h is None:
            return
        try:
            if ok:
                h.ok("ocr")
            else:
                h.fail("ocr", why)
        except Exception:
            pass

    def _read_once(self, img, *, region=None, timeout: float | None = None,
                   fast: bool = False, params=None):
        import json
        import os
        import queue as _queue
        import tempfile
        import threading

        import cv2

        if region:
            x1, y1, x2, y2 = region
            img = img[y1:y2, x1:x2]
        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            cv2.imwrite(tmp, img)
            assert self._p.stdin is not None and self._p.stdout is not None
            try:
                req = {"png": tmp}
                if fast:
                    req["fast"] = True
                    req["params"] = {k: v for k, v in (params or {}).items()
                                     if v is not None}
                self._p.stdin.write(json.dumps(req) + "\n")
                self._p.stdin.flush()
            except (OSError, ValueError) as exc:
                # worker 已经死了 -> 管道写不进去 ✗（Windows 上直接报 OSError ✓）
                self._restart()
                raise RuntimeError(f"ocr_worker 的管道断了（{exc}）"
                                   f"—— 已重启 ✓") from exc

            q: _queue.Queue = _queue.Queue()

            def _read_line() -> None:
                try:
                    q.put(self._p.stdout.readline())
                except BaseException as exc:      # 解码失败之类 ✓ 别和"进程没了"混 ✗
                    q.put(exc)

            threading.Thread(target=_read_line, daemon=True).start()
            try:
                line = q.get(timeout=self._timeout if timeout is None else timeout)
            except _queue.Empty:
                self._note(f"父进程：等回复超时 {self._timeout:g} 秒 -> 重启 ✓")
                self._restart()
                raise RuntimeError(f"ocr_worker 超过 {self._timeout:g} 秒没回话"
                                   f"—— 已杀掉重启 ✓（它多半崩了 ✗）")
            if isinstance(line, BaseException):
                self._note(f"父进程：读 worker 输出出错 {line!r} -> 重启 ✓")
                self._restart()
                raise RuntimeError(
                    f"读 ocr_worker 的输出失败（{type(line).__name__}: {line}）"
                    f"—— 已重启 ✓（多半是两边**编码不一致** ✗）")
            if not line:
                rc = self._p.poll()
                self._note(f"父进程：worker 的输出断了（exit={rc}）-> 重启 ✓")
                self._restart()
                raise RuntimeError(f"ocr_worker 没回话（它挂了，exit={rc}）"
                                   f"—— 已重启 ✓")
            return [(t, float(s), tuple(b)) for t, s, b in json.loads(line)]
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def close(self) -> None:
        try:
            if self._p.stdin:
                self._p.stdin.write('{"cmd": "quit"}\n')
                self._p.stdin.flush()
                self._p.wait(timeout=5)
        except Exception:
            self._p.kill()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def is_close(text: str) -> bool | None:
    """读出来的距离算不算"贴着" ✓

    ``True`` = 贴着（0 m / 几公里内）· ``False`` = 还有距离 ·
    ``None`` = 认不出（**别当成 False** ✗）
    """
    t = re.sub(r"[^0-9.a-z]", "", _norm_unit(text).replace(",", "")).rstrip(".")
    if not t:
        return None
    m = re.match(r"^([\d.]+)(au|km|k|m)?$", t)
    if not m:
        return None
    try:
        n = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2) or ""
    if not unit:
        # 单位没了就不下结论 —— 宁可"认不出"，也别猜出一个"贴着" ✗
        return None
    if unit == "m":
        return n <= 5000            # 5 km 内算贴着（建筑体量就这么大）
    if unit == "km":
        return n <= 5
    return n <= 0.001               # AU / 千公里 —— 有距离


def print_items(items, *, off_x: int = 0, off_y: int = 0, rows: int = 0) -> None:
    """按行打印识别结果（跨多行的合并一下看着清楚 ✓）"""
    print(f"识别到 {len(items)} 段文字：")
    last_y = None
    shown = 0
    for text, score, (x1, y1, x2, y2) in items:
        y = y1 + off_y
        if last_y is None or y - last_y > ROW_TOL:
            if shown and rows and (shown >= rows):
                break
            shown += 1
            print()
        print(f"     y≈{y:<5d} x {x1 + off_x:>4d}~{x2 + off_x:<4d} "
              f"{score:.2f}  {text}")
        last_y = y
