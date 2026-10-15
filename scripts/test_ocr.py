"""实测 Windows 自带 OCR（Windows.Media.Ocr）读 EVE 异常名称的质量。

为什么先测这个
--------------
"按名称选异常"要读文字。可选方案：

  · Windows.Media.Ocr —— **系统自带，零安装**（纯 Python ctypes 投影，不编译）
  · pytesseract      —— 要装 Tesseract（几十 MB），EVE Toools 用的这个
  · 按名称建模板库    —— 不做 OCR，但每种异常要一张小图，换分辨率就废

先测第一条：如果它能准确读出「古斯塔斯圣坛（难度10）」，就不用装任何东西。

方法：拿之前存的 scan_win.png（探针扫描器窗口区域），
按行裁出「名字」栏，逐行 OCR，和我肉眼读到的内容对比。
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

# 我肉眼从截图里读到的内容（ground truth）
EXPECTED = [
    "中型艾克诺岩和双多特石",
    "古斯塔斯圣坛（难度10）",
    "古斯塔斯圣坛（难度10）",
    "古斯塔斯庇护所（难度3）",
    "古斯塔斯庇护所（难度3）",
    "古斯塔斯老巢（难度8）",
    "古斯塔斯老巢（难度8）",
    "古斯塔斯贼窝（难度4）",
    "古斯塔斯贼窝（难度4）",
    "古斯塔斯贼窝（难度4）",
    "古斯塔斯贼窝（难度4）",
    "古斯塔斯避难所（难度9）",
    "古斯塔斯避难所（难度9）",
    "古斯塔斯避难所（难度9）",
]

# 名字栏在窗口内的横向范围（从截图量的）
NAME_X0, NAME_X1 = 152, 300
ROW_Y0, ROW_H = 85, 20


def ocr_engine():
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is not None:
        print(f"  引擎（用户语言）: {engine.recognizer_language.language_tag}")
        return engine
    for tag in ("zh-Hans-CN", "zh-CN", "en-US"):
        engine = OcrEngine.try_create_from_language(Language(tag))
        if engine is not None:
            print(f"  引擎（回退到 {tag}）: {engine.recognizer_language.language_tag}")
            return engine
    raise RuntimeError("系统没有可用的 OCR 语言包")


async def ocr_image(engine, img: np.ndarray) -> str:
    """把 numpy 图交给 Windows OCR。要走一趟"编码成 PNG -> 流 -> 位图"。"""
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("PNG 编码失败")

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream.get_output_stream_at(0))
    writer.write_bytes(buf.tobytes())
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)

    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)
    return result.text


async def main_async() -> int:
    path = SHOTS / "scan_win.png"
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        print(f"读不出 {path} —— 先跑一次 scripts/shot.py 并重跑 test_rows.py")
        return 1
    print(f"源图 {path.name}  {img.shape[1]}x{img.shape[0]}")

    print("\n初始化 OCR 引擎…")
    engine = ocr_engine()

    # ---- 先试整块名字栏（一次 OCR 多行，比逐行快）----
    print()
    print("=" * 78)
    print("① 整块名字栏一次性识别")
    print("=" * 78)
    x0, x1 = NAME_X0, NAME_X1
    y0 = ROW_Y0
    y1 = ROW_Y0 + ROW_H * 14
    block = img[y0:y1, x0:x1]
    big = cv2.resize(block, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    text = await ocr_image(engine, big)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    print(f"  识别到 {len(lines)} 行（期望 14 行）:")
    for i, ln in enumerate(lines[:16]):
        exp = EXPECTED[i] if i < len(EXPECTED) else "?"
        mark = "✅" if exp in ln or ln in exp else "⚠️"
        print(f"    {mark} {ln}")
    return await detail(engine, img)


async def detail(engine, img: np.ndarray) -> int:
    print()
    print("=" * 78)
    print("② 逐行识别（每行单独裁、放大 3 倍）")
    print("=" * 78)
    exact = 0
    for i in range(14):
        y = ROW_Y0 + i * ROW_H
        crop = img[y + 2:y + ROW_H - 2, NAME_X0:NAME_X1]
        big = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        got = (await ocr_image(engine, big)).strip()
        exp = EXPECTED[i]
        # 宽松比对：去掉空格、全半角括号差异
        norm = lambda s: s.replace(" ", "").replace("(", "（").replace(")", "）")
        ok = norm(exp) in norm(got) or norm(got) in norm(exp)
        exact += ok
        print(f"  行 {i:>2}  {'✅' if ok else '⚠️'} 期望「{exp}」")
        if not ok or got != exp:
            print(f"          实得「{got}」")
    print()
    print(f"  逐行命中 {exact}/14")
    return 0


def main() -> int:
    try:
        return asyncio.run(main_async())
    except Exception as exc:  # noqa: BLE001
        print(f"\n❌ 失败: {type(exc).__name__}: {exc}")
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
