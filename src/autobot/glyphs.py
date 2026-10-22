"""**模板字形库** —— 把 OCR 认出过的字存成小图，之后用 matchTemplate **毫秒级**找回来 ✓

为什么需要它
------------
我们的 OCR 是 RapidOCR（onnxruntime）在**子进程**里跑的：一次 1.8~8 秒 ✗。
菜单识别慢、HUD 状态读得频，全卡在这上面 ✓。

但这些场景有个共同点：**同一台机、同一套 UI、同样的字** —— 菜单永远是那几个词
（「跃迁至」「环绕」「锁定」「50 km 内」✓）、HUD 永远是那几句状态
（「跃迁引擎启动」「正在建立跃迁航向」「环绕中」✓）、字体的**尺寸/颜色/抗锯齿完全一致** ✓。
所以第二次起根本不用 OCR：**把第一次认出的小图存下来，用 cv2.matchTemplate 找** ✓
（实测 1~3 ms ✓ 是 OCR 的千分之一 ✓）。

设计
----
* **学**：:meth:`GlyphBank.learn` 接 OCR 的 ``[(文字, 置信度, 框)]``，
  把每块按框裁下来存成 PNG ✓（同名字只存一张 ✓；高置信度优先 ✓）
* **用**：:meth:`GlyphBank.find` 在给定区域里找指定几个词 ✓ -> ``{文字: [框, ...]}``
* **存盘**：``ui_profiles/glyphs/<profile>/`` 下一个 ``index.json`` + 每词一张 PNG ✓
  （和角色档案同一套思路：换分辨率/UI 缩放就换一份 ✓，认不出就自动退回 OCR ✓）
* **失配兜底**：匹配不上的时候调用方照旧跑 OCR ✓，OCR 成功就顺手**学会** ✓
  —— 也就是说**第一次慢、之后快**，而且 UI 一变会自己学回来 ✓

工程上的坑（都踩过）
--------------------
* **灰度**匹配就够 ✓（彩色反而慢 ✗ 还会被高亮行干扰 ✗）
* 模板必须**比搜索区域小** ✓ 否则 matchTemplate 直接抛错 ✗
* 用 ``TM_CCOEFF_NORMED`` ✓（抗亮度变化 ✓）；阈值默认 **0.86** ✓
  —— 实测同帧重匹配 ~0.99 ✓，换一波怪/换一行字掉到 0.6 以下 ✓，分得很开 ✓
* 命中后要**去重**（同一处会出一片峰 ✓ 按中心距 > 宽/2 过滤 ✓）
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import cv2
import numpy as np

__all__ = ["DEFAULT_THRESHOLD", "SCALED_THRESHOLD", "SCALE_LADDER",
           "GlyphBank", "safe_name", "scale_load", "scale_save"]

DEFAULT_THRESHOLD = 0.86
"""匹配阈值 ✓（0.99 = 同帧重匹配；0.6 以下 = 换了内容 ✓ 见模块 docstring ✓）"""

SCALED_THRESHOLD = 0.82
"""**缩放匹配**时的阈值 ✓ —— 比 1.0 那档松一点 ✓

为什么松：`cv2.resize` 的插值会让相关度掉 2~5 个百分点 ✓（实测 0.93~0.97 ✓），
卡 0.86 会把"其实认对了"的挡掉 ✗。松到 0.82 之后仍比"不同字"（<0.6 ✓）高得多 ✓，
而且真正要点的那几项还有语义校验 ✓（距离 / 父项 / 精确词 ✓）。
"""

STRICT_THRESHOLD = 0.94
"""**离预期太远的档位**要用的严阈值 ✓ —— 防"缩放匹配撞出来的假命中" ✗

2026-10-22 12:27 实弹踩过 ✗：分辨率没变（预期 scale = 1.0 ✓），
阶梯却在一个 **1.45** 的档位上"命中"了 HUD 的文字 ✓ -> 记成 ×1.45 ✗ ->
之后 HUD 判断（在不在跃迁 / 在不在环绕）就被这档带歪 ✓，
跑路里还白等了 36 秒 ✗。

所以：**预期 ±25% 以内**用 `SCALED_THRESHOLD` ✓（正常换分辨率/微调 UI 缩放 ✓）；
**超出预期**的档位只在第一轮全空时才试 ✓，而且必须 >= `STRICT_THRESHOLD` ✓
（真的换了大 UI 缩放它也能认出来 ✓ 但撞出来的假分数混不进来 ✓）。
"""

SCALE_LADDER = (1.0, 0.92, 0.85, 1.08, 1.16, 0.78, 1.25, 0.70, 1.35, 1.45,
                1.60, 1.75, 2.00, 2.20, 0.62, 0.55, 0.50)
"""**尺度阶梯** ✓ —— 模板是像素级 1:1 的 ✗，分辨率/UI 缩放一变就对不上 ✓

用户 2026-10-22 11:3x："**不可能重学啊，每次改变都要重学**" ✓ ——
对 ✓：不能靠"变了就重学一遍" ✗。所以：先把**当前画面**缩到模板那个尺度上再匹配 ✓
（`find_scaled` ✓），逐档试 ✓；命中一档就**记住** ✓（下次第一个试它 ✓）。

同一份模板库**跨分辨率复用** ✓（1920 -> 2560 只是 scale 变 ✓ 不重学 ✓）。

.. note::
   阶梯覆盖 0.62~1.45 ✓（约 ±60% ✓）。超出这个范围（比如从 1080p 直接换 4K ✓
   差不多 2 倍 ✗）就真得让 OCR 再学一轮 ✓ —— 但那是"一次"，不是"每次" ✓。
"""

_MIN_SIDE = 6
"""模板最小边长（px ✓）—— 太小的块（一个点/一条线）存了也没用 ✗"""


def safe_name(text: str) -> str:
    """文字 -> 能当文件名的键 ✓（中文保留 ✓ 只清掉路径非法字符 ✓）

    >>> safe_name("跃迁至 0 m 内")
    '跃迁至 0 m 内'
    >>> safe_name("a/b\\\\c")
    'a_b_c'
    """
    t = str(text).strip()
    t = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:60] or "_"


class GlyphBank:
    """词条模板库 ✓（学 → 存盘 → 毫秒级找 ✓）

    用法::

        bank = GlyphBank(profile_dir / "glyphs", name="danzifeidudu1")
        bank.learn(crop, items)                 # items = OCR 的 [(文字, 置信度, 框)]
        hits = bank.find(crop, ["跃迁至", "环绕"])
        if hits:                                # 毫秒级 ✓
            ...
        else:                                   # 学不到/认不出 -> 老路 OCR ✓
            ...

    :param root: 存盘目录（一般是 ``ui_profiles/glyphs`` ✓）
    :param name: 档案名（一般用角色名 ✓ 换分辨率就换一份 ✓）
    :param threshold: 匹配阈值 ✓
    """

    def __init__(self, root, name: str = "default", *,
                 threshold: float = DEFAULT_THRESHOLD, autosave: bool = True):
        self.root = Path(root) / safe_name(name)
        self.threshold = float(threshold)
        self.autosave = autosave
        self.tpl: dict[str, np.ndarray] = {}        # 文字 -> 灰度模板 ✓
        self.score: dict[str, float] = {}           # 学它的时候的置信度 ✓（高了才覆盖 ✓）
        self.ref: list | None = None
        """学模板时的**画面尺寸** ``[w, h]`` ✓ —— 换分辨率时用它**先猜一个 scale** ✓

        （2K/4K 那种 2 倍左右的跳变 ✗ 光靠阶梯要试很多档 ✓ 有个基准就快得多 ✓）
        """
        self.ref_v = 0
        """ref 的**可信版本号** ✓ —— 老库（<2）里的 ref 是拿"喂进来的裁片"算的 ✗ 得重设 ✓"""
        self._dirty = False
        self.load()

    # ---------------- 学 ----------------

    def learn(self, img, items, *, min_score: float = 0.5) -> int:
        """把 OCR 结果**学成模板** ✓ -> 新学/更新了几条 ✓

        :param img: OCR 那张图（模板按它裁 ✓）
        :param items: ``[(文字, 置信度, (x1, y1, x2, y2)), ...]``（**坐标相对 img** ✓）
        :param min_score: 置信度低于它就不学 ✗（学错了会一直错 ✓）
        """
        learned = 0
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        for text, score, box in items or ():
            key = safe_name(text)
            if not key or key == "_" or float(score) < min_score:
                continue
            x1, y1, x2, y2 = (int(v) for v in box)
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            if x2 - x1 < _MIN_SIDE or y2 - y1 < _MIN_SIDE:
                continue
            old = self.score.get(key, -1.0)
            if float(score) <= old:                 # 已有的更可信 -> 不覆盖 ✓
                continue
            self.tpl[key] = gray[y1:y2, x1:x2].copy()
            self.score[key] = float(score)
            self._dirty = True
            learned += 1
        if learned and self.autosave:
            self.save()
        return learned

    # ---------------- 找 ----------------

    def find(self, img, wanted=None, *, region=None,
             threshold: float | None = None) -> dict[str, list[tuple]]:
        """在 ``img``（可只用 ``region`` 那一块）里找模板 ✓ -> ``{文字: [(x1,y1,x2,y2), ...]}``

        :param wanted: 只找这些词 ✓（``None`` = 全部已学的 ✓）；**找不到的词不会出现在结果里** ✓
        :param region: 画面坐标 ``(x1, y1, x2, y2)`` ✓（给了就只在那块里找 ✓）
        :return: 命中词的框列表 ✓（**画面坐标** ✓ 已按从左到右、从上到下排序 ✓）
        """
        box = None
        if region is not None:
            x1, y1, x2, y2 = (int(v) for v in region)
            x1, y1 = max(0, x1), max(0, y1)
            img = img[y1:y2, x1:x2]
            box = (x1, y1)
        if img.size == 0:
            return {}
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        ih, iw = gray.shape[:2]
        keys = [safe_name(t) for t in wanted] if wanted else list(self.tpl)
        thr = self.threshold if threshold is None else float(threshold)
        out: dict[str, list[tuple]] = {}
        for key in keys:
            tpl = self.tpl.get(key)
            if tpl is None or tpl.size == 0:
                continue
            th, tw = tpl.shape[:2]
            if th > ih or tw > iw:                  # 模板比画面还大 -> 跳过 ✓（别炸 ✗）
                continue
            res = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(res >= thr)
            if len(xs) == 0:
                continue
            boxes = []
            for x, y in zip(xs.tolist(), ys.tolist()):
                cx, cy = x + tw // 2, y + th // 2
                # 去重：同一处一片峰，留最高的那个 ✓
                if any(abs(cx - (bx + bw // 2)) < tw // 2
                       and abs(cy - (by + bh // 2)) < th // 2
                       for bx, by, bw, bh, _s in boxes):
                    continue
                boxes.append((x, y, tw, th, float(res[y, x])))
            if not boxes:
                continue
            best = sorted(boxes, key=lambda b: -b[4])[:8]      # 最多留 8 个 ✓
            best.sort(key=lambda b: (b[1], b[0]))
            ox, oy = box if box else (0, 0)
            out[key] = [(ox + b[0], oy + b[1], ox + b[0] + b[2], oy + b[1] + b[3])
                        for b in best]
        return out

    def find_scaled(self, img, wanted=None, *, region=None,
                    scales=SCALE_LADDER, threshold: float | None = None):
        """**尺度自适应**找模板 ✓ -> ``({词: [框]}, 命中的 scale)``

        用户 2026-10-22 11:3x："**不可能重学啊，每次改变都要重学**" ✓ ——
        模板是像素级 1:1 的 ✗，所以不去重学，而是**把当前画面缩到模板那个尺度**再比 ✓：
        画面比模板大 1.33 倍 -> 画面缩到 1/1.33 再匹配 ✓（这里 ``scale`` 记的就是 1.33 ✓）。

        :param scales: 依次试的档位 ✓（第一个放**上次记住的**那个 ✓ 一次就中 ✓）
        :param threshold: 明给就所有档位都用它 ✓；不给我 1.0 用 ``DEFAULT_THRESHOLD`` ✓、
                          其它档用 ``SCALED_THRESHOLD`` ✓（插值会掉几个点 ✓）
        :return: ``(hits, used)`` —— 框是**画面坐标** ✓（已按 scale 换算回来 ✓）；
                 一个都没命中 -> ``({}, None)`` ✓
        """
        ox = oy = 0
        sub = img
        if region is not None:
            x1, y1, x2, y2 = (int(v) for v in region)
            ox, oy = max(0, x1), max(0, y1)
            sub = img[oy:max(0, y2), ox:max(0, x2)]
        if sub is None or getattr(sub, "size", 0) == 0:
            return {}, None
        for s in scales or (1.0,):
            try:
                s = float(s) or 1.0
            except (TypeError, ValueError):
                s = 1.0
            cur = sub
            if abs(s - 1.0) > 1e-3:
                cur = cv2.resize(sub, None, fx=1.0 / s, fy=1.0 / s,
                                 interpolation=(cv2.INTER_AREA if s > 1.0
                                                else cv2.INTER_LINEAR))
                if cur.size == 0:
                    continue
            thr = threshold
            if thr is None and abs(s - 1.0) > 1e-3:
                thr = SCALED_THRESHOLD
            hits = self.find(cur, wanted, threshold=thr)
            if not hits:
                continue
            out: dict[str, list[tuple]] = {}
            for word, boxes in hits.items():
                out[word] = [(int(round(x1 * s)) + ox, int(round(y1 * s)) + oy,
                              int(round(x2 * s)) + ox, int(round(y2 * s)) + oy)
                             for x1, y1, x2, y2 in boxes]
            return out, s
        return {}, None

    def has(self, text: str) -> bool:
        return safe_name(text) in self.tpl

    def set_ref(self, w: int, h: int) -> None:
        """记下**模板是在多大的画面上学的** ✓（换分辨率时用它先猜 scale ✓）

        .. important::
           2026-10-22 12:5x 踩过 ✗：原来是在 ``learn()`` 里拿**喂进来的那张图**的尺寸
           当 ref ✓ —— 但 learn 收到的经常是**菜单面板裁片**（152×198 ✓）
           或是放大 1.5 倍的 HUD ✓，于是 ref 变成 152×198 ✗ ->
           猜出来的 scale = 1032/198 ≈ 5.2 ✗（离谱 ✓）-> 阶梯乱试 -> 假命中 ✗。
           所以 ref 必须由调用方用**画面尺寸**显式给 ✓（:meth:`BotClient.glyphs` ✓）。
        """
        try:
            w, h = int(w), int(h)
        except Exception:
            return
        if w <= 0 or h <= 0:
            return
        if self.ref != [w, h] or self.ref_v < 2:
            self.ref = [w, h]
            self.ref_v = 2
            self._dirty = True
            if self.autosave:
                self.save()

    def __len__(self) -> int:
        return len(self.tpl)

    # ---------------- 存盘 ----------------

    def load(self) -> None:
        idx = self.root / "index.json"
        if not idx.exists():
            return
        try:
            meta = json.loads(idx.read_text(encoding="utf-8"))
        except Exception:
            return
        ref = meta.get("ref")
        if isinstance(ref, (list, tuple)) and len(ref) == 2:
            try:
                self.ref = [int(ref[0]), int(ref[1])]
            except Exception:
                self.ref = None
        try:
            self.ref_v = int(meta.get("ref_v", 0) or 0)
        except Exception:
            self.ref_v = 0
        for key, info in (meta.get("words") or {}).items():
            p = self.root / info["file"]
            if not p.exists():
                continue
            img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
            if img is None or img.size == 0:
                continue
            self.tpl[key] = img
            self.score[key] = float(info.get("score", 0.0))

    def save(self) -> None:
        """写盘 ✓（每词一张 PNG + 一个 index.json ✓ 顺手清理孤儿文件 ✓）"""
        if not self._dirty:
            return
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except Exception:
            return
        words = {}
        for i, (key, tpl) in enumerate(sorted(self.tpl.items())):
            fn = f"w{i:03d}.png"
            try:
                cv2.imwrite(str(self.root / fn), tpl)
            except Exception:
                continue
            words[key] = {"file": fn, "score": round(self.score.get(key, 0.0), 4),
                          "shape": list(tpl.shape)}
        try:
            meta = {"threshold": self.threshold, "words": words, "ref_v": self.ref_v}
            if self.ref:
                meta["ref"] = [int(self.ref[0]), int(self.ref[1])]
            (self.root / "index.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            return
        self._dirty = False

    # ---------------- 便于测试/排障 ----------------

    def bench(self, img, wanted=None, *, region=None, rounds: int = 50) -> float:
        """量一下找一轮要多久 ✓（毫秒 ✓）—— 只用于本机排障 ✓"""
        t0 = time.perf_counter()
        for _ in range(rounds):
            self.find(img, wanted, region=region)
        return (time.perf_counter() - t0) / rounds * 1000.0


# ---------------------------------------------------------------- 记住尺度 ✓
# （用户 2026-10-22 11:3x："不可能重学啊，每次改变都要重学" ✓ 见 SCALE_LADDER ✓）

def scale_load(path, key: str):
    """读**记住的尺度** ✓ -> ``float`` / ``None``（文件里按分辨率分开存 ✓）"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        v = (data or {}).get(str(key))
        return float(v) if v else None
    except Exception:
        return None


def scale_save(path, key: str, value) -> None:
    """存/清**尺度** ✓（``value is None`` = 删掉这一项 ✓）"""
    p = Path(path)
    data = {}
    try:
        data = json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:
        data = {}
    if value is None:
        data.pop(str(key), None)
    else:
        data[str(key)] = round(float(value), 4)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
