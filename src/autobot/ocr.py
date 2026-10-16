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

    def __init__(self, *, script=None, timeout: float = 30.0):
        self._script = (Path(script) if script
                        else Path(__file__).resolve().parent / "ocr_worker.py")
        self._timeout = timeout
        self._spawn()

    def _spawn(self) -> None:
        import subprocess
        self._p = subprocess.Popen(
            [sys.executable, str(self._script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )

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

    def read(self, img, *, region=None, timeout: float | None = None):
        """返回 ``[(文字, 置信度, (x1, y1, x2, y2)), ...]``（已排好 ✓）

        超时（默认 30 秒）或 worker 挂了 -> **杀掉它重启** + 抛 ``RuntimeError`` ✓
        """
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
            self._p.stdin.write(json.dumps({"png": tmp}) + "\n")
            self._p.stdin.flush()

            q: _queue.Queue = _queue.Queue()

            def _read_line() -> None:
                try:
                    q.put(self._p.stdout.readline())
                except Exception:
                    q.put(None)

            threading.Thread(target=_read_line, daemon=True).start()
            try:
                line = q.get(timeout=self._timeout if timeout is None else timeout)
            except _queue.Empty:
                self._restart()
                raise RuntimeError(f"ocr_worker 超过 {self._timeout:g} 秒没回话"
                                   f"—— 已杀掉重启 ✓（它多半崩了 ✗）")
            if not line:
                self._restart()
                raise RuntimeError("ocr_worker 没回话（它挂了）—— 已杀掉重启 ✓")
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
