"""最后一轮 OCR 调优：换放大与锐化方式，看能救回多少。

已知问题是字形太小（12px）导致形近字混淆（塔→堪、巢→崬、贼窝→丢失）。
常见的对策：
  · 整数倍最近邻放大 —— 保留像素原貌，不引入插值糊
  · **先最近邻 2 倍、再 LANCZOS** —— 很多 OCR 对"像素字体"这招最有效
  · 非锐化掩模（unsharp）—— 增强笔画边缘
  · CLAHE —— 局部对比度均衡
  · 二值化阈值扫描

拿最难的两行（贼窝、庇护所）和最好的一行（圣坛）当标尺。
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
ROW_TOPS = [85 + i * 20 for i in range(14)]
NAME_X0, NAME_X1 = 180, 352
TOP_OFF, HEIGHT = 1, 13

# (行号, 期望名)
CASES = [(1, "古斯塔斯圣坛"), (3, "古斯塔斯庇护所"), (7, "古斯塔斯贼窝"), (11, "古斯塔斯避难所")]


def engine():
    from winrt.windows.media.ocr import OcrEngine

    return OcrEngine.try_create_from_user_profile_languages()


async def ocr(e, img: np.ndarray) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    img = np.ascontiguousarray(img)
    _, buf = cv2.imencode(".png", img)
    stream = InMemoryRandomAccessStream()
    w = DataWriter(stream.get_output_stream_at(0))
    w.write_bytes(buf.tobytes())
    await w.store_async()
    await w.flush_async()
    stream.seek(0)
    dec = await BitmapDecoder.create_async(stream)
    bmp = await dec.get_software_bitmap_async()
    return (await e.recognize_async(bmp)).text.strip()


def strip_spaces(s: str) -> str:
    return s.replace(" ", "").replace("\u3000", "")


def variants(g: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """输入是灰度小图，输出若干种预处理。"""
    out: list[tuple[str, np.ndarray]] = []

    def add(tag: str, a: np.ndarray) -> None:
        if a.ndim == 2:
            a = cv2.cvtColor(a, cv2.COLOR_GRAY2BGR)
        a = cv2.copyMakeBorder(a, 14, 14, 14, 14, cv2.BORDER_CONSTANT, value=(0, 0, 0))
        out.append((tag, a))

    # 基线：LANCZOS x3（上一轮最佳）
    add("lanczos3", cv2.resize(g, None, fx=3, fy=3, interpolation=cv2.INTER_LANCZOS4))
    # 最近邻整数倍
    for k in (2, 4, 6):
        add(f"nearest{k}", cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_NEAREST))
    # 最近邻 2x 再 LANCZOS 2x（像素字体常用）
    n2 = cv2.resize(g, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
    add("nearest2+lanczos2", cv2.resize(n2, None, fx=2, fy=2, interpolation=cv2.INTER_LANCZOS4))
    n2b = cv2.resize(n2, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
    add("nearest4", n2b)
    # 锐化
    blur = cv2.GaussianBlur(g, (0, 0), 1.2)
    sharp = cv2.addWeighted(g, 1.6, blur, -0.6, 0)
    add("unsharp3", cv2.resize(sharp, None, fx=3, fy=3, interpolation=cv2.INTER_LANCZOS4))
    add("unsharp4", cv2.resize(sharp, None, fx=4, fy=4, interpolation=cv2.INTER_LANCZOS4))
    # CLAHE
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4))
    add("clahe3", cv2.resize(clahe.apply(g), None, fx=3, fy=3, interpolation=cv2.INTER_LANCZOS4))
    # 二值化（几个阈值）
    for t in (90, 120, 150):
        _, bw = cv2.threshold(g, t, 255, cv2.THRESH_BINARY)
        add(f"bin{t}", cv2.resize(bw, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST))
    return out


async def main_async() -> int:
    img = cv2.imread(str(SHOTS / "scan_win.png"), cv2.IMREAD_COLOR)
    e = engine()
    print(f"引擎 {e.recognizer_language.language_tag}\n")

    results: dict[str, int] = {}
    detail: list[str] = []

    tags = [t for t, _ in variants(cv2.cvtColor(
        img[ROW_TOPS[1] + TOP_OFF:ROW_TOPS[1] + TOP_OFF + HEIGHT, NAME_X0:NAME_X1],
        cv2.COLOR_BGR2GRAY))]
    print(f"{'预处理':<22}" + "".join(f"{exp[3:6]:<8}" for _, exp in CASES) + "得分")
    print("-" * 66)

    for tag in tags:
        score = 0
        cells = []
        for row, exp in CASES:
            g = cv2.cvtColor(
                img[ROW_TOPS[row] + TOP_OFF:ROW_TOPS[row] + TOP_OFF + HEIGHT,
                    NAME_X0:NAME_X1], cv2.COLOR_BGR2GRAY)
            v = dict(variants(g))[tag]
            got = strip_spaces(await ocr(e, v))
            key = exp[3:]          # 站点类型那几个字，例如 "圣坛"
            ok = key in got
            # 宽松一点：前两个字对上也给分（字形混淆常见）
            if not ok and len(key) >= 2 and key[:2] in got:
                ok = "~"
            score += 1 if ok is True else 0
            cells.append(f"{'✅' if ok is True else ('~' if ok else '❌'):<8}")
            detail.append(f"{tag:<22} 行{row:>2} 期望「{exp}」  实得「{got}」")
        results[tag] = score
        print(f"{tag:<22}" + "".join(cells) + f"{score}/4")

    print()
    ranked = sorted(results.items(), key=lambda kv: -kv[1])
    print("排名：", ", ".join(f"{t}({s}/4)" for t, s in ranked[:5]))

    out = SHOTS / "ocr_tune2.txt"
    out.write_text("排名:\n" + "\n".join(f"  {t}: {s}/4" for t, s in ranked)
                   + "\n\n逐条:\n" + "\n".join(detail) + "\n", encoding="utf-8")
    print(f"逐字结果 {out}")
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
