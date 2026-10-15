"""``autobot.vision`` 的验证。

核心思路：**用画面自己裁出来的模板去匹配画面本身** —— 这样"正确答案"是已知的
（就是裁切位置），可以精确到 0 像素地检验，不需要人工标注。

重点看四件事：
  ① 准确率：能不能原样找回去
  ② **粗到细检索是否牺牲精度** —— 降采样只该缩小搜索范围，不该改变坐标
  ③ 抗干扰：亮度变化/噪声/轻微缩放之后还找不找得到
  ④ 各档提速手段的实际收益
"""

from __future__ import annotations

import statistics
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, ".")

from autobot.screengrab import WindowGrabber  # noqa: E402
from autobot.vision import (  # noqa: E402
    COLOR_PRESETS,
    FrameView,
    Matcher,
    Template,
    count_color_ratio,
    find_blobs_by_hsv,
    non_max_suppress,
)
from autobot.window import find_eve_clients  # noqa: E402

PATCH = (360, 260)   # 裁出来的模板尺寸 (宽, 高)


def textured_regions(img: np.ndarray, count: int, pw: int, ph: int) -> list[tuple[int, int]]:
    """自动挑纹理最强的几个区域（用 Sobel 梯度能量找），避开空白处。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    energy = cv2.boxFilter(np.abs(gx) + np.abs(gy), -1, (pw, ph), normalize=True)
    h, w = energy.shape
    energy[: ph // 2, :] = -1
    energy[:, : pw // 2] = -1
    energy[h - ph // 2 :, :] = -1
    energy[:, w - pw // 2 :] = -1

    picks: list[tuple[int, int]] = []
    work = energy.copy()
    for _ in range(count):
        _, best, _, loc = cv2.minMaxLoc(work)
        if best <= 0:
            break
        x, y = loc[0] - pw // 2, loc[1] - ph // 2
        # 清掉附近，避免挑到一模一样的区域
        radius = max(pw, ph)
        work[max(0, y - radius): y + radius, max(0, x - radius): x + radius] = -1
        if x >= 0 and y >= 0 and x + pw <= w and y + ph <= h:
            picks.append((x, y))
    return picks


def timeit(fn, n: int = 10) -> float:
    """跑 n 次取中位数（毫秒）。"""
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t0) * 1000)
    return statistics.median(ts)


def main() -> None:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端窗口，无法取真实画面。")
        return
    client = clients[0]
    if not client.capturable:
        print("EVE 窗口处于最小化状态，先还原它。")
        return

    print("=" * 98)
    print(f"取一帧真实画面（{client.character}）")
    print("=" * 98)
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            print("拿不到画面")
            return
        time.sleep(0.3)
        frame = FrameView(g.latest())
    print(f"  画面 {frame.size[0]}x{frame.size[1]}")

    spots = textured_regions(frame.image, 3, *PATCH)
    if not spots:
        print("画面纹理太少，挑不出测试区域")
        return
    print(f"  自动挑出 {len(spots)} 个高纹理区域作测试目标: {spots}")

    m = Matcher(scales=(1.0,), canny=(60, 160))
    targets = []
    for i, (x, y) in enumerate(spots):
        patch = frame.image[y: y + PATCH[1], x: x + PATCH[0]]
        tmpl = m.add(f"t{i}", patch)
        targets.append((f"t{i}", tmpl, x, y))
        print(f"    t{i}: 裁自 ({x},{y}) 尺寸 {tmpl.size[0]}x{tmpl.size[1]}")

    # ---------------------------------------------------------------- ①
    print()
    print("=" * 98)
    print("① 准确率：用画面自己裁的模板，必须能精确找回去")
    print("=" * 98)
    print(f"  {'模板':<6} {'期望位置':<14} {'找到位置':<14} {'误差':<8} {'分数':<8} 结果")
    print("  " + "-" * 74)
    ok_count = 0
    for name, tmpl, ex, ey in targets:
        hit = m.find_best(frame, tmpl)
        if hit is None:
            print(f"  {name:<6} ({ex},{ey}){'':<6} {'—':<14} {'—':<8} {'—':<8} ❌ 没找到")
            continue
        err = max(abs(hit.x - ex), abs(hit.y - ey))
        ok = err == 0
        ok_count += ok
        print(f"  {name:<6} ({ex},{ey}){'':<6} ({hit.x},{hit.y}){'':<6} "
              f"{err}px{'':<5} {hit.score:.3f}{'':<3} {'✅' if ok else '❌'}")
    print(f"\n  {ok_count}/{len(targets)} 精确命中（0 像素误差）")

    # ---------------------------------------------------------------- ②
    print()
    print("=" * 98)
    print("② 粗到细检索的精度 —— 降采样只该缩小搜索范围，不该改变坐标")
    print("=" * 98)
    print(f"  {'模板':<6} {'全分辨率':<16} {'coarse=2':<16} {'coarse=4':<16} 一致?")
    print("  " + "-" * 74)
    all_same = True
    for name, tmpl, ex, ey in targets:
        full = m.find_best(frame, tmpl, coarse=1)
        c2 = m.find_best(frame, tmpl, coarse=2)
        c4 = m.find_best(frame, tmpl, coarse=4)
        spots_str = []
        for h in (full, c2, c4):
            spots_str.append(f"({h.x},{h.y})" if h else "None")
        same = all(
            h is not None and (h.x, h.y) == (full.x, full.y) for h in (c2, c4)
        ) if full else False
        all_same &= same
        print(f"  {name:<6} {spots_str[0]:<16} {spots_str[1]:<16} {spots_str[2]:<16} "
              f"{'✅' if same else '❌'}")
    print(f"\n  {'✅ 三种档位坐标完全一致' if all_same else '❌ 有偏差 —— 粗筛牺牲了精度'}")

    # ---------------------------------------------------------------- ③
    print()
    print("=" * 98)
    print("③ 三种模式：分数与耗时")
    print("=" * 98)
    print(f"  {'模式':<8} {'t0 分数':<12} {'t0 位置':<14} {'耗时':<10} 说明")
    print("  " + "-" * 74)
    name0, tmpl0, ex0, ey0 = targets[0]
    for mode, note in (("edge", "Canny 边缘（默认）"), ("gray", "灰度"),
                       ("color", "原始 BGR")):
        hit = m.find_best(frame, tmpl0, mode=mode)
        ms = timeit(lambda: m.find_best(frame, tmpl0, mode=mode), 5)
        loc = f"({hit.x},{hit.y})" if hit else "None"
        score = f"{hit.score:.3f}" if hit else "—"
        print(f"  {mode:<8} {score:<12} {loc:<14} {ms:>7.1f}ms  {note}")

    # ---------------------------------------------------------------- ④
    print()
    print("=" * 98)
    print("④ 抗干扰：画面变了之后还找不找得到（edge 模式应该最稳）")
    print("=" * 98)
    base = frame.image

    def hue_shift(bgr: np.ndarray, delta: int, sat_scale: float = 1.0) -> np.ndarray:
        """整体转动色调 / 缩放饱和度 —— 模拟太阳光、护盾特效造成的色偏。"""
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        hsv = hsv.astype(np.int16)
        hsv[:, :, 0] = (hsv[:, :, 0] + delta) % 180
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * sat_scale, 0, 255)
        return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)

    variants: list[tuple[str, np.ndarray]] = [
        ("原样", base),
        ("亮度 +40", cv2.convertScaleAbs(base, alpha=1.0, beta=40)),
        ("亮度 -40", cv2.convertScaleAbs(base, alpha=1.0, beta=-40)),
        ("对比度 ×1.5", cv2.convertScaleAbs(base, alpha=1.5, beta=0)),
        ("色相 +15°", hue_shift(base, 15)),
        ("色相 +40°", hue_shift(base, 40)),
        ("饱和度 ×1.6", hue_shift(base, 0, 1.6)),
        ("高斯噪声 σ=12", np.clip(
            base.astype(np.int16)
            + np.random.default_rng(0).normal(0, 12, base.shape).astype(np.int16),
            0, 255).astype(np.uint8)),
    ]
    modes = ("edge", "gray", "color")
    print("  3 个模板的平均分数 + 最大坐标误差（漏 = 没找到）")
    print(f"  {'干扰':<16} " + "".join(f"{m:<18}" for m in modes))
    print("  " + "-" * 74)
    totals: dict[str, list[float]] = {mode: [] for mode in modes}
    for label, img in variants:
        v = FrameView(img)
        row = []
        for mode in modes:
            scores, errs, missed = [], [], 0
            for _name, tmpl, ex, ey in targets:
                hit = m.find_best(v, tmpl, mode=mode)
                if hit is None:
                    missed += 1
                else:
                    scores.append(hit.score)
                    errs.append(max(abs(hit.x - ex), abs(hit.y - ey)))
            if missed:
                row.append(f"\u6f0f {missed}/3")
            else:
                mean_score = statistics.mean(scores)
                totals[mode].append(mean_score)
                row.append(f"{mean_score:.3f}  \u2264{max(errs)}px")
        print(f"  {label:<16} " + "".join(f"{cell:<18}" for cell in row))
    print()
    print("  各模式在「全部命中」的那些干扰下的平均分：")
    for mode in modes:
        vals = totals[mode]
        if vals:
            print(f"    {mode:<8} {statistics.mean(vals):.3f}   （{len(vals)}/{len(variants)} 项全部命中）")
        else:
            print(f"    {mode:<8} 全部未命中")

    # ---------------------------------------------------------------- ⑤
    print()
    print("=" * 98)
    print("⑤ 提速手段的实际收益")
    print("=" * 98)
    w, h = frame.size
    # 区域要**包住**已知目标，否则测的是"能不能在别处找到"，没有意义。
    # 留一圈余量，正好验证粗到细在区域边界附近仍然准。
    pad_x, pad_y = 200, 150
    small_region = (
        max(0, ex0 - pad_x), max(0, ey0 - pad_y),
        min(w, ex0 + PATCH[0] + pad_x), min(h, ey0 + PATCH[1] + pad_y),
    )
    print(f"  测试区域 {small_region}（含目标 ({ex0},{ey0})）")
    cases = [
        ("全窗 + 全分辨率", dict(coarse=1)),
        ("全窗 + coarse=2", dict(coarse=2)),
        ("全窗 + coarse=4", dict(coarse=4)),
        ("局部区域 + 全分辨率", dict(coarse=1, region=small_region)),
        ("局部区域 + coarse=2", dict(coarse=2, region=small_region)),
        ("局部区域 + coarse=4", dict(coarse=4, region=small_region)),
    ]
    full_hit = m.find_best(frame, tmpl0, coarse=1)
    print(f"  {'配置':<24} {'耗时':<12} {'位置':<14} {'分数':<8} 与基准一致?")
    print("  " + "-" * 74)
    for label, kw in cases:
        hit = m.find_best(frame, tmpl0, **kw)
        ms = timeit(lambda: m.find_best(frame, tmpl0, **kw), 8)
        same = hit is not None and (hit.x, hit.y) == (full_hit.x, full_hit.y)
        loc = f"({hit.x},{hit.y})" if hit else "None"
        score = f"{hit.score:.3f}" if hit else "—"
        print(f"  {label:<24} {ms:>7.1f}ms  {loc:<14} {score:<8} "
              f"{'✅' if same else '⚠️ 区域外/不一致'}")

    m3 = Matcher(scales=(0.98, 1.0, 1.02))
    ms1 = timeit(lambda: m.find_best(frame, tmpl0, coarse=4), 5)
    ms3 = timeit(lambda: m3.find_best(frame, tmpl0, coarse=4), 5)
    print(f"\n  单尺度(1.0) + coarse=4     {ms1:>7.1f}ms")
    print(f"  三尺度(±2%) + coarse=4    {ms3:>7.1f}ms   "
          f"（{ms3 / max(ms1, 0.01):.1f}× 单尺度）")
    print("  → 用不到 ±2% 容忍度的话，scales=(1.0,) 能省下这些时间")

    # ---------------------------------------------------------------- ⑥
    print()
    print("=" * 98)
    print("⑥ 颜色分析")
    print("=" * 98)
    for preset, (lo, hi) in COLOR_PRESETS.items():
        blobs = find_blobs_by_hsv(frame, lo, hi, min_area=40)
        top = blobs[:3]
        print(f"  {preset:<10} 找到 {len(blobs):>3} 块  最大几块: {top}")

    # 反向验证：拿画面里出现最多的颜色，count_color_ratio 应该 > 0
    flat = frame.image.reshape(-1, 3)
    idx = np.random.default_rng(0).choice(len(flat), size=20000, replace=False)
    common = flat[idx]
    # 用中位数颜色当"某种常见颜色"
    med = tuple(int(v) for v in np.median(common, axis=0))
    ratio = count_color_ratio(frame, med, tolerance=30)
    print(f"\n  画面中位色 {med} 占比 {ratio * 100:.1f}%（容忍 30）")
    print(f"  纯色占比测试: 全黑画面找黑色 = "
          f"{count_color_ratio(np.zeros((50, 50, 3), np.uint8), (0, 0, 0), tolerance=10) * 100:.0f}%")

    # ---------------------------------------------------------------- ⑦
    print()
    print("=" * 98)
    print("⑦ 假阳性地板：把真目标排除在搜索区外，看最高能骗到多少分")
    print("=" * 98)
    print("  这个数字直接决定阈值该定多高 —— 阈值必须明显高于地板，否则会误点。")
    print(f"  {'模板':<6} {'模式':<8} {'假阳性地板':<14} {'真目标分数':<14} 余量")
    print("  " + "-" * 74)
    def peak_score(view: FrameView, tmpl, mode: str,
                   region: tuple[int, int, int, int] | None = None) -> float:
        """不设阈值，直接返回区域内 `TM_CCOEFF_NORMED` 的**最大值**。

        不能用 ``find_best(threshold=0)`` 代替：那会把上百万个位置都收成 Match 对象。
        这里只要那一个峰值。
        """
        img = view.crop(region).level(mode, 1)
        best = -1.0
        for _scale, patch in tmpl.variants(mode, 1):
            if patch.shape[0] > img.shape[0] or patch.shape[1] > img.shape[1]:
                continue
            res = cv2.matchTemplate(img, patch, cv2.TM_CCOEFF_NORMED)
            best = max(best, float(res.max()))
        return best

    verdict: dict[str, list[float]] = {mode: [] for mode in modes}
    for name, tmpl, ex, ey in targets:
        # 造一个**不含**真目标的搜索区域：按左右半屏切
        if ex + PATCH[0] <= w // 2:
            region = (w // 2, 0, w, h)
        elif ex >= w // 2:
            region = (0, 0, w // 2, h)
        else:
            continue  # 目标跨在中线上，切不干净
        for mode in modes:
            flo = peak_score(frame, tmpl, mode, region)
            tru = peak_score(frame, tmpl, mode)
            verdict[mode].append(tru - flo)
            flag = "✅" if tru - flo > 0.2 else "⚠️"
            print(f"  {name:<6} {mode:<8} {flo:<14.3f} {tru:<14.3f} "
                  f"{tru - flo:+.3f} {flag}")
    print()
    print("  各模式「真目标分数 − 假阳性地板」的平均余量（越大越安全）：")
    for mode in modes:
        if verdict[mode]:
            print(f"    {mode:<8} {statistics.mean(verdict[mode]):+.3f}")

    # ---------------------------------------------------------------- ⑧
    print()
    print("=" * 98)
    print("⑧ 非极大值抑制")
    print("=" * 98)
    from autobot.vision import Match
    raw = [
        Match("x", 100, 100, 40, 20, 0.95),
        Match("x", 102, 101, 40, 20, 0.93),   # 同一个目标
        Match("x", 104, 99, 40, 20, 0.91),    # 同一个目标
        Match("x", 300, 100, 40, 20, 0.88),   # 另一个目标
    ]
    kept = non_max_suppress(raw)
    print(f"  输入 {len(raw)} 个（前三个是同一目标）→ 保留 {len(kept)} 个: "
          f"{[(k.x, k.y, round(k.score, 2)) for k in kept]}")
    assert len(kept) == 2, kept
    print("  ✅ 同一个目标被合并，不同目标保留")

    print()
    print("=" * 98)
    print("验证完成")
    print("=" * 98)


if __name__ == "__main__":
    main()
