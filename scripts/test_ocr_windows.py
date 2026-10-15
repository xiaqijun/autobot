"""OCR 到底行不行？拿剪贴板当标准答案，逐行量准确率。

为什么拿剪贴板当答案
--------------------
``page_entries`` 已经能精确给出**这一屏是哪几条**（点一行 + 复制，游戏亲口说的）。
所以可以直接拿它当 ground truth，去比 OCR 认出来的字 —— 不用人工标注。

为什么用 3 倍放大
-----------------
参考实现（``EVE Toools``）用的就是 ``OCR_SCALE = 3``，注释写着
"EVE 的界面字只有十几个像素高，原尺寸直接喂进去错得厉害"。
这次也测原尺寸和 3 倍，看差多少。

判据
----
每行 OCR 出来的整行文字里，**能不能找到标准答案里的站点名**。
（能"部分认出"没用 —— 要按名字选，一个字错就可能选错类型。）
"""

from __future__ import annotations

import asyncio
import random
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.actions import grab_frame  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import page_entries  # noqa: E402
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"

from winrt.windows.globalization import Language  # noqa: E402
from winrt.windows.graphics.imaging import (  # noqa: E402
    BitmapAlphaMode,
    BitmapPixelFormat,
    SoftwareBitmap,
)
from winrt.windows.media.ocr import OcrEngine  # noqa: E402
from winrt.windows.storage.streams import DataWriter  # noqa: E402


def make_engine():
    """挑一个能用的 OCR 引擎，并把可用的语言打出来。"""
    print("  可用的 OCR 语言：")
    try:
        langs = OcrEngine.available_recognizer_languages
        for lang in langs:
            print(f"    {lang.language_tag}  {lang.display_name}")
    except Exception as exc:                                   # pragma: no cover
        print(f"    （列不出来：{exc}）")

    for tag in ("zh-Hans-CN", "zh-CN", "zh-Hans", "en-US"):
        try:
            engine = OcrEngine.try_create_from_language(Language(tag))
            if engine is not None:
                print(f"  -> 用 {tag}")
                return engine
        except Exception:
            continue
    engine = OcrEngine.try_create_from_user_profile_languages()
    print("  -> 用用户配置的语言" if engine else "  -> ❌ 一个都用不了")
    return engine


def to_bitmap(bgr: np.ndarray) -> SoftwareBitmap:
    """BGR 数组 -> SoftwareBitmap（BGRA8）。"""
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    h, w = bgra.shape[:2]
    writer = DataWriter()
    writer.write_bytes(bgra.tobytes())
    buf = writer.detach_buffer()
    try:
        return SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.BGRA8, w, h, BitmapAlphaMode.PREMULTIPLIED
        )
    except TypeError:
        return SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, w, h)


def preprocess(bgr: np.ndarray, scale: int, mode: str) -> np.ndarray:
    """放大 + 可选二值化。EVE 的字是浅色压在深色半透明底上。"""
    img = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if mode == "raw":
        return img
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if mode == "otsu":
        _, out = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    elif mode == "inv":
        _, out = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    else:
        out = gray
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


async def ocr_once(engine, bgr: np.ndarray, scale: int, mode: str = "raw") -> str:
    img = preprocess(bgr, scale, mode)
    result = await engine.recognize_async(to_bitmap(img))
    return " ".join(str(result.text).split())


def normalize(text: str) -> str:
    import unicodedata
    return "".join(unicodedata.normalize("NFKC", text).split())


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    engine = make_engine()
    if engine is None:
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    km = JDKeyDevice()
    rng = random.Random()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        frame = grab_frame(client)
        win = finder.find_best(frame, "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(frame, win)
        print(f"\n可见 {len(rows)} 行")
        if not rows:
            return 1

        # 剪贴板当标准答案：这一屏到底是哪几条
        truth = page_entries(client, km, rows, rng=rng)
        if not truth:
            print("读不到标准答案（剪贴板），跑不了")
            return 1
        print(f"标准答案 {len(truth)} 条（剪贴板给的）")
        for entry in truth:
            print(f"    {entry.ident:<9} {entry.name}")

        image = frame.image
        n = min(len(truth), len(rows))
        print()
        print("=" * 74)
        print("逐行 OCR 比对")
        print("=" * 74)

        for scale, mode in ((3, "raw"), (6, "raw"), (4, "otsu"), (6, "otsu"), (6, "inv")):
            hits = 0
            print(f"\n  ── 放大 {scale} 倍 / 预处理 {mode} ──")
            for i in range(n):
                row = rows[i]
                entry = truth[i]
                crop = image[row.top:row.bottom, row.x1 + 4:row.x2 - 30]
                t0 = time.perf_counter()
                text = asyncio.run(ocr_once(engine, crop, scale, mode))
                dt = time.perf_counter() - t0
                want = normalize(entry.name)
                ok = want in normalize(text)
                hits += ok
                mark = "✅" if ok else "❌"
                print(f"    {mark} {entry.ident:<9} 期望「{entry.name}」  ({dt:.2f}s)")
                print(f"        OCR: {text[:88]}")
            print(f"\n    命中 {hits}/{n} = {hits / n * 100:.0f}%")

        print()
        print("=" * 74)
        print("结论怎么读")
        print("=" * 74)
        print("  要按名字选站点，**一个字都不能错**（错一个字就可能选错类型）。")
        print("  所以看的是「整条名字完全命中」的比例，不是'认出了大概'。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
