"""用 RapidOCR 读 EVE 界面上的文字 —— **文字 + 位置**一次拿到。

    uv run python scripts/rapid_read.py              # 读总览区域
    uv run python scripts/rapid_read.py --full       # 读整个画面
    uv run python scripts/rapid_read.py --rows 3     # 只看前 3 行

用户："还是要用图像识别，使用 RapidOCR 和 yolo"

为什么换掉 tesseract
--------------------
    1 tesseract 对 12px 小字很吃力（中文字基本读不出、数字常缺胳膊少腿）
    2 **它不告诉你文字在哪** —— 所以窗口坐标全靠手工拍，
      前面因此框错三次（框到图标、框不全数字）✗
    3 RapidOCR 是 PP-OCR 系（中文出身），自带 DBNet 文字检测：
      返回 ``[box, text, score]``，**位置自己会给** ✓

跟 friendly_check 的分工
------------------------
    friendly_check   颜色  -> 蓝底纹（友军行）/ 红图标（红名）
    rapid_read       文字  -> 是什么、多远、叫什么

两者互补：颜色判"是不是友军"，文字判"是什么"。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import friendly_check as fc  # noqa: E402

from autobot.actions import grab_frame  # noqa: E402
from autobot.window import find_eve_clients, input_focus, restore_window  # noqa: E402

ROW_TOL = 12
"""两段文字的 y 差小于它就当成同一行。"""

DIST_RE = re.compile(r"^[\d][\d.,]*(au|km|k|m)$", re.I)
"""什么样子才算"距离"：**数字 + 单位，缺一不可**。

.. important::
   单位是必须的 —— 光有数字不算 ✗。实测区域顶边会切掉半行，
   读到 ``2,150,62`` 这种半个数字；要是允许"裸数字"就会被它冒充距离。
   游戏里的距离**总是带单位**（``0 m`` / ``12 km`` / ``3.4 AU``），所以这条够严。

   顺带：速度列是 ``m/s``（结尾是 s）—— 天然不会撞上 ✓。
"""

_ENGINE = None


def engine():
    """RapidOCR 引擎，**全局只建一次**。

    模型加载要好几秒 —— 建一次一直用；监控循环里反复 OCR 才不会每次重载。
    """
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR()
    return _ENGINE


def ocr(img, *, region=None):
    """跑一次 RapidOCR。

    返回 ``[(文字, 置信度, (x1, y1, x2, y2)), ...]``，按"先上下后左右"排序。

    ``region`` 给 ``(x1, y1, x2, y2)`` 时只读那一块（返回的坐标是**区域内的**）。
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
    """从 OCR 结果里挑出**距离**那几段（带单位的数字），保持上下顺序。"""
    out = []
    for text, score, box in items:
        if DIST_RE.match(_norm_unit(text)):
            out.append((text, score, box))
    return out


def first_distance(items):
    """最上面那一行的距离 = **最近的物体有多远**。

    .. important::
       不要拿"第一段文字"当第一行 ✗ —— 实测区域顶边会切掉半行，
       读到 ``2,150,62``（半个数字）。所以按 :data:`DIST_RE` 筛"带单位的"。
    """
    ds = distances(items)
    return ds[0] if ds else None


class OcrClient:
    """把 OCR 丢给**独立进程**做 —— 因为同一进程里 onnxruntime 跑过一次之后，
    抓帧就必崩（访问违例 ✗）。详见 ``ocr_worker.py`` 里的实测记录。

    用法::

        ocr = rr.OcrClient()
        items = ocr.read(grab_frame(client).image)           # 先抓后认 ✓
        items = ocr.read(img, region=(1400, 135, 1910, 175))  # 只看一块
        ocr.close()                                           # 或者用 with

    发过去的图会先存成临时 png（一张裁片写盘是 msec 级，比崩掉便宜得多 ✓）。
    """

    def __init__(self, *, script=None, timeout: float = 120.0):
        import subprocess
        self._script = (Path(script) if script
                        else Path(__file__).resolve().parent / "ocr_worker.py")
        self._timeout = timeout
        self._p = subprocess.Popen(
            [sys.executable, str(self._script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )

    def read(self, img, *, region=None):
        """返回 ``[(文字, 置信度, (x1, y1, x2, y2)), ...]``（已按先上下后左右排好）。"""
        import json
        import os
        import tempfile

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
            line = self._p.stdout.readline()
            if not line:
                raise RuntimeError("ocr_worker 没回话（它挂了？）")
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
    """读出来的距离算不算"贴着"。

    ``True`` = 贴着（0 m / 几公里内）· ``False`` = 还有距离 ·
    ``None`` = 认不出（**别当成 False**）。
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
    """按行打印识别结果（顺便把跨多行的行合并一下看着清楚）。"""
    print(f"识别到 {len(items)} 段文字：")
    last_y = None
    shown = 0
    for text, score, (x1, y1, x2, y2) in items:
        y = y1 + off_y
        if last_y is None or y - last_y > ROW_TOL:
            # 新的一行
            if shown and rows and (shown >= rows):
                break
            shown += 1
            print()
        print(f"     y≈{y:<5d} x {x1 + off_x:>4d}~{x2 + off_x:<4d} "
              f"{score:.2f}  {text}")
        last_y = y


def main() -> int:
    ap = argparse.ArgumentParser(description="RapidOCR 读界面文字（文字 + 位置一次拿到）")
    ap.add_argument("--region", type=fc.parse_region, default=None,
                    help=f"要读的区域；默认总览 {fc.DEFAULT_REGION}")
    ap.add_argument("--full", action="store_true", help="读整个画面（忽略 --region）")
    ap.add_argument("--rows", type=int, default=0, help="只看前几行（0 = 全看）")
    ap.add_argument("--distances", action="store_true",
                    help="只列距离（由上到下）并判\"贴着/有距离\" —— 判在不在建筑上用这个")
    ap.add_argument("--save", action="store_true", help="把读的区域存图（ui_profiles/ocr/）")
    args = ap.parse_args()

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了 —— 自动还原…")
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        client = find_eve_clients()[0]

    region = None if args.full else (args.region or fc.DEFAULT_REGION)
    with input_focus(client.hwnd):
        time.sleep(0.4)
        img = grab_frame(client).image

    if region:
        x1, y1, x2, y2 = region
        print(f"读区域 ({x1},{y1})-({x2},{y2})   {x2 - x1}x{y2 - y1}")
        if args.save:
            import cv2
            d = Path("ui_profiles/ocr")
            d.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(d / "region.png"), img[y1:y2, x1:x2])
            print("  区域图已存 ui_profiles/ocr/region.png")
        off_x, off_y = x1, y1
    else:
        print("读整个画面")
        if args.save:
            import cv2
            d = Path("ui_profiles/ocr")
            d.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(d / "full.png"), img)
            print("  全屏图已存 ui_profiles/ocr/full.png")
        off_x, off_y = 0, 0

    t0 = time.time()
    items = ocr(img, region=region)
    print(f"耗时 {time.time() - t0:.2f}s")
    print()

    if args.distances:
        ds = distances(items)
        if not ds:
            print("  没找到带单位的距离 ✗（区域对不对？）")
        else:
            print(f"距离（由上到下，共 {len(ds)} 个）：")
            for i, (text, score, box) in enumerate(ds):
                v = is_close(text)
                tag = "贴着" if v else ("还有距离" if v is False else "认不出")
                mark = "   ← **最近的**" if i == 0 else ""
                print(f"    {i + 1:>2}. [{score:.2f}] {text:<10} -> {tag}{mark}")
        print()
        fd = first_distance(items)
        if fd:
            v = is_close(fd[0])
            print(f"  最近的物体：{fd[0]!r}  (屏幕 y≈{fd[2][1] + off_y})"
                  f"  -> {'**贴着**' if v else ('还有距离' if v is False else '认不出')}")
            if v is True:
                print("  => 判定：**在建筑上** ✓")
            elif v is False:
                print("  => 判定：不在建筑上（最近的物体还有距离）")
            else:
                print("  => 判定：不确定 —— 距离文字读不出单位，别硬判")
        return 0

    print_items(items, off_x=off_x, off_y=off_y, rows=args.rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
