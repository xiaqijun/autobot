"""找窗口 —— **不靠训练** ✓（边框颜色 + 标题文字 ✓ 大小/位置随便变 ✓）

为什么要有这一套
----------------
YOLO 是"照着训练样本认" ✓ —— 窗口**大小/比例**改动大了，置信度会掉 ✗；
换一个客户端摆法不同 ✗ 又得再训一次 ✗（用户："每次都要训练嘛" ✗）。
所以这里用**纯图像规则**兜底 ✓：

    1. 窗口边框是固定色 ``(36,35,34)`` ✓（实测：所有窗口同一个色 ✓）
    2. 边框围出来的"洞" = 窗口内部 ✓（``findContours`` ✓ 和大小无关 ✓）
    3. 底色占比 >= 50% 才是真窗口 ✓（太空/伪影过不了 ✓）
    4. 每个候选框的**标题行**单独 OCR ✓ -> 认出这是哪扇窗 ✓

**不写死位置、不依赖模型** ✓ —— 任何大小/任何摆放都能认 ✓（慢一点 ✗，
只在一开始/认不到时跑一次 ✓）。

这套规则原来只用在"打标"脚本里（``scripts/yolo/mask.py`` ✓），
现在搬进运行时当**兜底** ✓：YOLO 认不到的类 -> 这里找 ✓。
"""

from __future__ import annotations

import numpy as np

__all__ = ["find_boxes", "name_boxes", "ANCHORS", "interior_ratio", "CLASSES", "CLASS_CN"]

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly", "safespot", "drones",
           "prod"]
"""窗口类（顺序沿用旧模型 ✓ 档案/日志里好对照 ✓）"""

CLASS_CN = {"scanner": "扫描器", "warpwin": "跃迁窗口", "local": "本地(Local)",
            "spawn": "刷怪(总览)", "friendly": "友军(总览)", "safespot": "安全点",
            "drones": "无人机", "prod": "生产（残骸）"}

BORDER = (36, 35, 34)
"""窗口边框色 ✓（实测 2026-10-16 / 用户客户端 ✓ 均匀不透明 ✓）"""

INTERIOR = (12, 11, 10)
"""窗口内部底色 ✓（"连续一大片"的那个色 ✓）"""

TOL = 1
"""边框色容差（±1 ✓ 实测差 1~2 级就找不到 ✗）"""

MIN_W, MIN_H = 150, 140
"""最小窗口宽高 ✓（假块 103x85 过不了 ✓ 真窗口最小 184x196 ✓）"""

MAX_MARGIN = 120
"""离屏幕边这么近的"整屏大洞"不要 ✓"""

PAD = 1
RATIO_MIN = 50.0
"""框内底色占比低于它丢掉 ✓（真窗口 66~95% ✓ 太空 0~12% ✗）"""

ANCHORS = (
    # (标题关键词, 类名) —— 顺序即优先级 ✓
    ("信号", "scanner"),
    ("刷怪", "spawn"),
    ("友军", "friendly"),
    ("生产", "prod"),
    ("敌对", "hostile"),
    ("本地", "local"),
    ("军团", "local"),
    ("安全点", "safespot"),
    ("太空中的无人机", "drones"),
    ("挂舱中的无人机", "drones"),
    ("跃迁", "warpwin"),
)
"""**锚点写全** ✗：只写"无人机"会被扫描器里的"无人机小队"命中 ✗✓"""


def interior_ratio(img, box) -> float:
    """框内"窗口底色"的占比（%）✓"""
    x1, y1, x2, y2 = box
    seg = img[y1:y2, x1:x2].reshape(-1, 3).astype(int)
    if not len(seg):
        return 0.0
    return 100.0 * (np.abs(seg - np.array(INTERIOR)).max(axis=1) <= 2).mean()


def find_boxes(img) -> list:
    """边框色掩膜 -> 洞 -> ``[((x1,y1,x2,y2), 底色占比), ...]`` ✓"""
    import cv2

    h, w = img.shape[:2]
    m = (np.abs(img.astype(int) - np.array(BORDER)).max(axis=2) <= TOL)
    m = m.astype(np.uint8) * 255
    m[0, :] = 255
    m[-1, :] = 255
    m[:, 0] = 255
    m[:, -1] = 255                                   # 屏幕边缘当墙 ✓
    cnts, hier = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    if hier is None:
        return out
    hier = hier[0]
    for i, c in enumerate(cnts):
        if hier[i][3] == -1:                          # 不是"洞"✗
            continue
        if cv2.contourArea(c) <= 3000:
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        if bw < MIN_W or bh < MIN_H or bw > w - MAX_MARGIN or bh > h - MAX_MARGIN:
            continue
        box = (max(0, x - PAD), max(0, y - PAD),
               min(w, x + bw + PAD), min(h, y + bh + PAD))
        out.append((box, interior_ratio(img, box)))
    out.sort(key=lambda r: (r[0][1], r[0][0]))
    return out


def name_boxes(ocr, img, boxes, *, title_h: int = 42, gap: int = 8) -> dict:
    """给候选框**读标题行**命名 ✓ -> ``{类名: 框}``

    * 每个框只切**标题行** ✓（上沿 ~42px ✓）
    * 所有标题行**拼成一张图一次 OCR** ✓（8 次 x 2.8 秒 -> 1 次 ~2 秒 ✓✓）
    * 不做全屏 OCR ✗（6~10 秒 ✗ 太慢 ✓）
    * ``ocr`` = :class:`autobot.ocr.OcrClient`（传进来，不在这里建 ✓）
    """
    import cv2

    strips = []
    for box in boxes:
        x1, y1, x2, y2 = box
        strip = img[y1:min(y2, y1 + title_h), x1:x2]
        if strip.size:
            strips.append((strip, box))
    if not strips:
        return {}
    w = max(s.shape[1] for s, _b in strips)
    h = sum(s.shape[0] for s, _b in strips) + gap * (len(strips) - 1)
    canvas = np.zeros((h, w, 3), dtype=np.uint8)
    spans = []
    y = 0
    for s, b in strips:
        canvas[y:y + s.shape[0], 0:s.shape[1]] = s
        spans.append((y, y + s.shape[0], b))
        y += s.shape[0] + gap
    try:
        items = ocr.read(canvas)
    except Exception:
        return {}
    named: dict = {}
    for y0, y1, box in spans:
        text = "".join(t for t, _s, bb in items
                       if y0 <= (bb[1] + bb[3]) // 2 < y1).replace(" ", "")
        for kw, cls in ANCHORS:
            if cls in named:
                continue
            if kw in text:
                named[cls] = box
                break
    return named
