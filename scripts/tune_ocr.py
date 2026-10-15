"""调 OCR 预处理：找到能让 Windows OCR 读准 EVE 字体的一套处理。

背景：直接喂原图（浅字深底、字高约 12px）识别结果是空的。
常见原因有两个，逐个试：

  ① **极性**：OCR 一般更认"深字浅底"。EVE 是"浅字深底"，要反色
  ② **字号**：字只有 12px 高，放大 2~4 倍通常能显著提升

试完自动挑出最好的一套，并打印识别结果供核对。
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
EXPECT = "古斯塔斯圣坛（难度10）"


def engine():
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    e = OcrEngine.try_create_from_user_profile_languages()
    if e is None:
        e = OcrEngine.try_create_from_language(Language("zh-Hans-CN"))
    return e


async def ocr(e, img: np.ndarray) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    # OCR 要 3 通道或灰度都行，但必须是连续的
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


def variants(crop: np.ndarray) -> list[tuple[str, np.ndarray]]:
    out: list[tuple[str, np.ndarray]] = []
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    inv = cv2.bitwise_not(gray)
    for scale in (2, 3, 4):
        for tag, base in (("原色", crop), ("灰度", gray), ("反色", inv)):
            big = cv2.resize(base, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            if big.ndim == 2:
                big = cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)
            out.append((f"{tag} x{scale}", big))
    # 反色 + 二值化（把灰阶压成纯黑白，常常最有效）
    for scale in (3, 4):
        big = cv2.resize(inv, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        _, bw = cv2.threshold(big, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        out.append((f"反色二值 x{scale}", cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)))
    return out


async def main_async() -> int:
    img = cv2.imread(str(SHOTS / "scan_win.png"), cv2.IMREAD_COLOR)
    if img is None:
        print("读不出 scan_win.png")
        return 1
    e = engine()
    print(f"OCR 引擎: {e.recognizer_language.language_tag}")
    print(f"期望识别: 「{EXPECT}」\n")

    x0, x1, y = 180, 350, 107      # 第 1 行的名字栏
    crop = img[y:y + 20, x0:x1]

    print("=" * 78)
    print("逐个预处理试")
    print("=" * 78)
    best: tuple[int, str, str] | None = None
    for tag, v in variants(crop):
        try:
            got = await ocr(e, v)
        except Exception as exc:  # noqa: BLE001
            print(f"  {tag:<14} 出错 {type(exc).__name__}: {exc}")
            continue
        norm = lambda s: s.replace(" ", "")
        score = 2 if norm(got) == norm(EXPECT) else (1 if norm(EXPECT)[:4] in norm(got) else 0)
        mark = {2: "✅ 完全正确", 1: "🟡 部分正确", 0: "❌"}[score]
        print(f"  {tag:<14} {mark:<10} 「{got}」")
        if best is None or score > best[0]:
            best = (score, tag, got)

    print()
    print("=" * 78)
    if best and best[0] > 0:
        print(f"最好的预处理: {best[1]}   ->  「{best[2]}」")
        # 用它跑完整一列
        print()
        print("用它跑完整 14 行：")
        tag = best[1]
        for i in range(14):
            yy = 85 + i * 20
            c = img[yy + 2:yy + 18, x0:x1]
            v = dict(variants(c))[tag]
            got = await ocr(e, v)
            print(f"  行 {i:>2}: 「{got}」")
    else:
        print("所有预处理都读不出来 —— Windows OCR 对这个字体/字号不行")
        print("备选：pytesseract（要装 Tesseract 二进制），或按名称建模板库")
    return 0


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
