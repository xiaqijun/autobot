"""分两步查：OCR 管线本身是否可用？中文小字是否读不了？

先用一张**合成的英文大字图**验证管线 —— 如果这张都读不出来，问题在管线
（图怎么传给 OCR 的方式不对），跟中文、字号都无关。

管线确认可用之后，再用**系统字体渲染的大号中文**验证中文能力，
最后才是 EVE 那个 12px 的小字。
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")

SHOTS = Path(os.path.expandvars(r"%LOCALAPPDATA%\Temp\opencode\autobot_shots"))


def engine(tag: str = ""):
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    e = OcrEngine.try_create_from_user_profile_languages()
    if e is None and tag:
        e = OcrEngine.try_create_from_language(Language(tag))
    if e is None:
        raise RuntimeError("没有可用的 OCR 引擎")
    return e


async def ocr(e, img: np.ndarray) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    img = np.ascontiguousarray(img)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("编码失败")
    stream = InMemoryRandomAccessStream()
    w = DataWriter(stream.get_output_stream_at(0))
    w.write_bytes(buf.tobytes())
    await w.store_async()
    await w.flush_async()
    stream.seek(0)
    dec = await BitmapDecoder.create_async(stream)
    bmp = await dec.get_software_bitmap_async()
    res = await e.recognize_async(bmp)
    return res.text.strip()


async def main_async() -> int:
    e = engine("en-US")
    print(f"引擎: {e.recognizer_language.language_tag}\n")

    # ---- ① 合成英文大字，验证管线 ----
    print("=" * 74)
    print("① 管线验证：合成英文大字")
    print("=" * 74)
    img = np.full((160, 760, 3), 255, np.uint8)
    cv2.putText(img, "HELLO WORLD 12345", (20, 70),
                cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 0, 0), 4, cv2.LINE_AA)
    cv2.putText(img, "Anomaly List Test", (20, 130),
                cv2.FONT_HERSHEY_SIMPLEX, 1.4, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.imwrite(str(SHOTS / "ocr_synth.png"), img)
    got = await ocr(e, img)
    print(f"  期望: HELLO WORLD 12345 / Anomaly List Test")
    print(f"  实得:「{got}」")
    pipeline_ok = "HELLO" in got.upper()
    print(f"  {'✅ 管线可用' if pipeline_ok else '❌ 管线有问题 —— 先修这个'}")
    if not pipeline_ok:
        return 1

    # ---- ② 反色版（深底浅字），模拟游戏画面 ----
    print()
    print("=" * 74)
    print("② 同内容但反色（深底浅字，与游戏一致）")
    print("=" * 74)
    inv = cv2.bitwise_not(img)
    cv2.imwrite(str(SHOTS / "ocr_synth_inv.png"), inv)
    got2 = await ocr(e, inv)
    print(f"  实得:「{got2}」")
    print(f"  {'✅ 能读' if 'HELLO' in got2.upper() else '⚠️ 读不出来 —— 说明极性很重要'}")

    # ---- ③ 用 Windows 系统字体渲染中文（借 GDI 的字体），验证中文能力 ----
    print()
    print("=" * 74)
    print("③ 中文能力：用系统字体渲染的大号中文")
    print("=" * 74)
    zh = engine("zh-Hans-CN")
    for size, name in ((32, "32px"), (20, "20px"), (14, "14px"), (12, "12px")):
        canvas = np.full((size * 3, size * 14, 3), 30, np.uint8)
        # cv2 的 Hershey 字体没有中文。用 GDI 的 CreateFontW + TextOutW 画。
        text, ok = gdi_text("古斯塔斯圣坛难度10", size)
        if not ok:
            print(f"  {name}: GDI 渲染失败")
            continue
        h, w = text.shape[:2]
        canvas = np.full((h + 20, w + 20, 3), 30, np.uint8)
        canvas[10:10 + h, 10:10 + w] = text
        cv2.imwrite(str(SHOTS / f"ocr_zh_{size}.png"), canvas)
        got3 = await ocr(zh, canvas)
        norm = got3.replace(" ", "")
        hit = "古斯塔斯" in norm
        print(f"  {name:<6} {'✅' if hit else '❌'} 「{got3}」")
    return 0


def gdi_text(text: str, size: int) -> tuple[np.ndarray, bool]:
    """用 GDI 在内存位图上画中文，返回 BGR 图。cv2 的字体没有中文。"""
    import ctypes
    from ctypes import wintypes

    gdi32 = ctypes.WinDLL("gdi32")
    user32 = ctypes.WinDLL("user32")

    w, h = size * len(text) + 20, size * 2
    hdc = user32.GetDC(0)
    memdc = gdi32.CreateCompatibleDC(hdc)

    bmi = ctypes.create_string_buffer(40)
    fields = (ctypes.c_uint32 * 10).from_buffer(bmi)
    fields[0] = 40
    fields[1] = w
    fields[2] = -h
    fields[3] = 1
    fields[4] = 32
    bitmap = gdi32.CreateDIBSection(memdc, bmi, 0, None, None, 0)
    if not bitmap:
        return np.zeros((h, w, 3), np.uint8), False

    gdi32.SelectObject(memdc, bitmap)
    # 深底
    brush = gdi32.CreateSolidBrush(0x1E1E1E)
    rect = (ctypes.c_long * 4)(0, 0, w, h)
    user32.FillRect(memdc, rect, brush)

    gdi32.SetBkMode(memdc, 1)          # TRANSPARENT
    gdi32.SetTextColor(memdc, 0xE0E0E0)
    font = gdi32.CreateFontW(
        -size, 0, 0, 0, 400, 0, 0, 0, 134, 0, 0, 0, 0, "Microsoft YaHei"
    )
    gdi32.SelectObject(memdc, font)
    user32.TextOutW(memdc, 10, size // 2, text, len(text))

    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetBitmapBits(bitmap, w * h * 4, buf)
    arr = np.frombuffer(buf, np.uint8).reshape(h, w, 4)[:, :, :3]

    gdi32.DeleteObject(font)
    gdi32.DeleteObject(brush)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(memdc)
    user32.ReleaseDC(0, hdc)
    return arr, True


def main() -> int:
    try:
        return asyncio.run(main_async())
    except Exception as exc:  # noqa: BLE001
        import traceback

        print(f"❌ {type(exc).__name__}: {exc}")
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
