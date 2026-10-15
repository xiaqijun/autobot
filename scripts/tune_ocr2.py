"""裁紧 + 多种预处理，把 EVE 那 12px 的中文名读出来。

上一轮读不出来的原因有两个，都不在 OCR 本身：

  ① **裁到了行间的绿色分隔线** —— 分隔线横穿裁剪区中下部，把字切成两半
  ② **字的顶部被切掉** —— 裁剪起点落在字中间

这一轮按**行顶 + 偏移**精确裁，并试几种留白/放大的组合。
管线本身已经验证过是好的（英文大字能读准）。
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

# 每行在窗口内的顶边（实测：85 + i*20），字大约占行顶往下 1~15 像素
ROW_TOPS = [85 + i * 20 for i in range(14)]
NAME_X0, NAME_X1 = 180, 352

EXPECT = [
    "中型艾克诺岩和双多特石",
    "古斯塔斯圣坛10", "古斯塔斯圣坛10",
    "古斯塔斯庇护所3", "古斯塔斯庇护所3",
    "古斯塔斯老巢8", "古斯塔斯老巢8",
    "古斯塔斯贼窝4", "古斯塔斯贼窝4", "古斯塔斯贼窝4", "古斯塔斯贼窝4",
    "古斯塔斯避难所9", "古斯塔斯避难所9", "古斯塔斯避难所9",
]


def engine():
    from winrt.windows.media.ocr import OcrEngine

    e = OcrEngine.try_create_from_user_profile_languages()
    if e is None:
        raise RuntimeError("没有可用的 OCR 引擎")
    return e


async def ocr(e, img: np.ndarray) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    img = np.ascontiguousarray(img)
    ok, buf = cv2.imencode(".png", img)
    stream = InMemoryRandomAccessStream()
    w = DataWriter(stream.get_output_stream_at(0))
    w.write_bytes(buf.tobytes())
    await w.store_async()
    await w.flush_async()
    stream.seek(0)
    dec = await BitmapDecoder.create_async(stream)
    bmp = await dec.get_software_bitmap_async()
    return (await e.recognize_async(bmp)).text.strip()


def prep(crop: np.ndarray, *, scale: int, pad: int, invert: bool, binary: bool) -> np.ndarray:
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    if invert:
        g = cv2.bitwise_not(g)
    if binary:
        g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        _, g = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_LANCZOS4)
    if pad:
        g = cv2.copyMakeBorder(g, pad, pad, pad, pad, cv2.BORDER_CONSTANT,
                               value=255 if invert else 0)
    return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)


def norm(s: str) -> str:
    for ch in "（）() 　,，。.":
        s = s.replace(ch, "")
    return s.replace("难度", "")


async def main_async() -> int:
    img = cv2.imread(str(SHOTS / "scan_win.png"), cv2.IMREAD_COLOR)
    e = engine()
    print(f"OCR 引擎: {e.recognizer_language.language_tag}")

    # 逐行精确裁：从行顶往下 0~15，避开 y=15 附近的分隔线
    def crop_row(i: int, *, top_off: int, height: int) -> np.ndarray:
        y = ROW_TOPS[i] + top_off
        return img[y:y + height, NAME_X0:NAME_X1]

    print("\n" + "=" * 78)
    print("① 先在第 1 行上找最合适的裁剪偏移与预处理")
    print("=" * 78)
    print(f"  期望「{EXPECT[1]}」")
    best: tuple[float, str, dict] | None = None
    for top_off in (0, 1, 2, 3):
        for height in (13, 15, 17):
            c = crop_row(1, top_off=top_off, height=height)
            if c.size == 0:
                continue
            for scale in (3, 4, 6):
                for pad in (0, 12):
                    for invert in (False, True):
                        v = prep(c, scale=scale, pad=pad, invert=invert, binary=False)
                        got = await ocr(e, v)
                        want = norm(EXPECT[1])
                        score = 1.0 if norm(got) == want else (
                            0.5 if "古斯塔斯" in norm(got) else 0.0)
                        if score and (best is None or score > best[0]):
                            best = (score, got, dict(top_off=top_off, height=height,
                                                     scale=scale, pad=pad, invert=invert))
                        if score:
                            print(f"  ✅ top+{top_off} h{height} x{scale} pad{pad} "
                                  f"{'反色' if invert else '原色'} -> 「{got}」")
    if best is None:
        print("  这一行所有组合都读不出 —— 换整列一起读试试")
        return 1

    print(f"\n  最佳组合: {best[2]}  ->「{best[1]}」")

    print("\n" + "=" * 78)
    print("② 用最佳组合跑完整 14 行")
    print("=" * 78)
    p = best[2]
    hit = 0
    records: list[str] = []
    for i in range(14):
        c = crop_row(i, top_off=p["top_off"], height=p["height"])
        got = await ocr(e, prep(c, scale=p["scale"], pad=p["pad"],
                                invert=p["invert"], binary=False))
        exp = EXPECT[i]
        ok = norm(exp)[:4] in norm(got) or norm(got)[:4] in norm(exp)
        hit += ok
        records.append(f"行 {i:>2} {'OK ' if ok else '~~ '} 期望「{exp}」  实得「{got}」")
        print(f"  行 {i:>2} {'✅' if ok else '⚠️'} 期望「{exp}」  实得「{got}」")
    print(f"\n  命中 {hit}/14")

    # 终端是 GBK，中文会被显示成问号 —— 另存一份 UTF-8 供逐字核对
    out = SHOTS / "ocr_result.txt"
    out.write_text(
        f"引擎: {e.recognizer_language.language_tag}\n"
        f"最佳组合: {p}\n\n" + "\n".join(records) + f"\n\n命中 {hit}/14\n",
        encoding="utf-8",
    )
    print(f"  逐字结果已写入 {out}（终端显示不了中文，用编辑器看）")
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
