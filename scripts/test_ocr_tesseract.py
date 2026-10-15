"""tesseract 读中文站名行不行？拿剪贴板当标准答案，逐行量。

和 ``test_ocr_windows.py`` 的区别
--------------------------------
那个测的是 **Windows OCR**（``winrt``）—— 结果是 **0%**：ASCII 全对、
中文全是乱码，放大/二值化都救不回来。

这个测 **tesseract**（参考实现 ``EVE Toools`` 用的就是它，
``OCR_SCALE = 3``）。本机没预装，得先装：

    winget install --id UB-Mannheim.TesseractOCR
    # 再把 chi_sim.traineddata 放进一个 tessdata 目录

调用方式：``tesseract stdin stdout ...`` —— 图从标准输入喂进去、
文本从标准输出读回来，**不需要中间文件**。

判据
----
每行 OCR 出来的文字里，**能不能完整找到标准答案里的站点名**。
要按名字选站点，一个字都不能错，所以只看"整条名字完全命中"。
"""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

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
TESS_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
)
USER_TESSDATA = Path(os.path.expandvars(r"%LOCALAPPDATA%\autobot\tessdata"))


def find_tesseract() -> str | None:
    for path in TESS_CANDIDATES:
        if Path(path).is_file():
            return path
    return shutil.which("tesseract")


def prepare_tessdata(exe: str) -> Path | None:
    """保证有一个 tessdata 目录里同时有 chi_sim 和 eng。返回它。"""
    if not (USER_TESSDATA / "chi_sim.traineddata").is_file():
        print(f"  ❌ {USER_TESSDATA} 里没有 chi_sim.traineddata")
        return None
    # eng/osd 在安装目录里，按需拷过来（TESSDATA_PREFIX 只能指一个目录）
    install_tessdata = Path(exe).parent / "tessdata"
    for name in ("eng.traineddata", "osd.traineddata"):
        target = USER_TESSDATA / name
        source = install_tessdata / name
        if not target.is_file() and source.is_file():
            shutil.copy2(source, target)
            print(f"  拷来 {name}")
    return USER_TESSDATA


def run_tesseract(
    exe: str, tessdata: Path, image: np.ndarray, *, scale: int, psm: int, invert: bool
) -> tuple[str, float]:
    """把图喂给 tesseract，返回 (文本, 耗时秒)。"""
    img = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if invert:                      # EVE 是浅字压深底，有的引擎更认深字压浅底
        img = cv2.bitwise_not(img)
    ok, png = cv2.imencode(".png", img)
    if not ok:
        return "", 0.0
    env = dict(os.environ, TESSDATA_PREFIX=str(tessdata))
    t0 = time.perf_counter()
    proc = subprocess.run(
        [exe, "stdin", "stdout", "-l", "chi_sim+eng", "--psm", str(psm)],
        input=png.tobytes(), capture_output=True, env=env, timeout=30,
    )
    dt = time.perf_counter() - t0
    if proc.returncode != 0:
        return f"<错误 {proc.stderr.decode('utf-8', 'replace')[:60]}>", dt
    return " ".join(proc.stdout.decode("utf-8", "replace").split()), dt


def normalize(text: str) -> str:
    import unicodedata
    return "".join(unicodedata.normalize("NFKC", text).split())


def closest_in_vocab(ocr_text: str, vocab: list[str], window: int = 6) -> str | None:
    """在词表里找与 OCR 结果最像的名字。

    OCR 总会错一两个字（实测 ``古斯塔斯贼窝`` -> ``十斯堪斯贼密``），
    所以现实用法是"**OCR + 词表纠错**"：拿 OCR 结果去已知站点名里挑最近的。
    这里用滑动窗口 + 相似度，因为 OCR 行里还混着信号 ID 和距离。

    :param window: 词表里最长的名字长度 + 余量，用来切窗口。
    """
    import difflib

    text = normalize(ocr_text)
    if not text:
        return None
    best: tuple[float, str] | None = None
    for name in vocab:
        want = normalize(name)
        n = len(want)
        for start in range(0, max(1, len(text) - n + 1)):
            chunk = text[start:start + n + 1]
            ratio = difflib.SequenceMatcher(None, want, chunk).ratio()
            if best is None or ratio > best[0]:
                best = (ratio, name)
    return best[1] if best else None


def main() -> int:
    exe = find_tesseract()
    if not exe:
        print("❌ 找不到 tesseract.exe")
        return 1
    print(f"tesseract: {exe}")
    tessdata = prepare_tessdata(exe)
    if tessdata is None:
        return 1
    print(f"tessdata: {tessdata}")

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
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
        truth = page_entries(client, km, rows, rng=rng)
        if not truth:
            print("读不到标准答案（剪贴板）")
            return 1
        print(f"标准答案 {len(truth)} 条（剪贴板给的）：")
        for entry in truth:
            print(f"    {entry.ident:<9} {entry.name}")

        image = frame.image
        n = min(len(truth), len(rows))
        combos = [
            (2, 7, False), (3, 7, False), (3, 6, False),
            (4, 7, False), (3, 7, True), (4, 7, True),
        ]
        print()
        print("=" * 74)
        print("逐行 OCR 比对")
        print("=" * 74)

        vocab = [e.name for e in truth]   # 模拟"用户维护的站点名词表"
        best = (0, None)
        for scale, psm, invert in combos:
            hits = 0
            total_dt = 0.0
            label = f"放大{scale}x psm{psm}" + (" 反相" if invert else "")
            print(f"\n  ── {label} ──")
            texts = []
            for i in range(n):
                row, entry = rows[i], truth[i]
                crop = image[row.top:row.bottom, row.x1 + 4:row.x2 - 30]
                text, dt = run_tesseract(exe, tessdata, crop,
                                         scale=scale, psm=psm, invert=invert)
                texts.append((text, dt))
                total_dt += dt
                ok = normalize(entry.name) in normalize(text)
                hits += ok
                print(f"    {'✅' if ok else '❌'} {entry.ident:<9} 期望「{entry.name}」")
                print(f"        OCR({dt:.2f}s): {text[:90]}")
            pct = hits / n * 100 if n else 0
            print(f"    -> 原文命中 {hits}/{n} = {pct:.0f}%，平均 {total_dt / n:.2f} 秒/行")
            if hits > best[0]:
                best = (hits, label)
            if vocab:
                fixed = 0
                for i in range(n):
                    text, _ = texts[i]
                    guess = closest_in_vocab(text, vocab)
                    fixed += bool(guess and normalize(guess) == normalize(truth[i].name))
                print(f"    -> **词表纠错后 {fixed}/{n} = {fixed / n * 100:.0f}%**")

        print()
        print("=" * 74)
        print("结论")
        print("=" * 74)
        if best[1]:
            print(f"  最好的组合：**{best[1]}**，{best[0]}/{n} 命中")
        print("  要按名字选站点，一个字都不能错，所以看的是「整条名字完全命中」。")
        print("  对照：剪贴板 100%（游戏原文），Windows OCR 0%。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
