"""**日志标准化** ✓ —— 每条日志都带 `[标签]` 前缀，机器和人看着都顺 ✓

用户（2026-10-21）："**将日志信息标准化**" ✓ —— 按"工程化"落地成**一份规范 + 一个入口** ✓：

1. **可 grep** ✓：每行 `[标签]` 开头，一眼知道是哪一步（`[菜单] [跃迁] [落地] …` ✓）
2. **不手改几百处** ✗：用**上下文**自动加前缀 ✓ ——
   进一个动作就 `with bot.log_ctx("菜单"):`，块里所有 `say/alarm` 自动带前缀 ✓
3. **风格统一** ✓：前缀 + 正文 + 结尾状态符（✓ 成功 / ✗ 失败 / ⚠ 要注意 / ⏭ 跳过）
4. **单一事实来源** ✓：`[标签]`/`⚠` 的拼法**只在本模块实现一次** ✓ ——
   `client._log_prefix` 直接调 `format_prefix` ✓（两处各拼一遍迟早不一致 ✗）

标签表（**新增动作就从这里挑，别现编** ✗）::

    初始化 认窗 扫描器 菜单 跃迁 落地 无人机 锁定 环绕 打怪 跑路 占点 恢复 配置 OCR 看门狗 面板 输出

日志长这样::

    21:43:26  [菜单] 候选：50km内 ✓
    21:43:27  [跃迁] ✅ 验证：HUD「船在跳」✓
    21:43:40  [落地] 速度 29.2 m/s（<= 50 ✓）
    21:44:02  [跑路][菜单] ⚠ 没找到安全点，改朝建筑 ⚠
    21:44:05  [面板] 稳定性：菜单 12/12 100% ✓

`parse_line` 反过来把一行拆回 `(时间, 标签栈, 正文)` ✓ ——
测试拿它验证"前缀真的加对了"✓，排查时也能直接按标签统计 ✓。
"""

from __future__ import annotations

import functools
import re
import unicodedata

TAGS = (
    "初始化", "认窗", "扫描器", "菜单", "跃迁", "落地", "无人机", "锁定",
    "环绕", "打怪", "跑路", "占点", "恢复", "配置", "OCR", "看门狗", "面板",
    "输出",
)
"""标准标签 ✓（新动作从这里挑 ✓ —— 别现编一串新的 ✗）

`面板` = GUI 自己说的话 ✓（`scripts/gui.py` 的 `ensure_tag` 统一兜住 ✓ ——
37 个调用点一个不用改 ✓，日志里"哪句是机器人说的、哪句是面板说的"一眼分得开 ✓）
"""

MARK = {"warn": "⚠ ", "skip": "⏭ ", "error": "❌ "}
"""级别标记 ✓ —— 和行尾的 ✓/✗ 分工：标记表"严重程度"，行尾表"结果" """

UNKNOWN_TAGS: set[str] = set()
"""用到过但不在 `TAGS` 里的标签 ✓（**不抛异常** ✓ —— 日志写错不该拦着机器人干活 ✗，
但测试会断言它必须是空的 ✓，等于把 typo 拦在提交前 ✓）"""

# 只允许"干净"的标签：不许空格/方括号/换行 —— 否则前缀会把日志行切碎 ✗
_BAD_TAG_RE = re.compile(r"[\s\[\]\x00-\x1f]")

_TAG_RE = re.compile(r"\[([^\[\]]*)\]")
_TS_RE = re.compile(r"^(?P<ts>\d{2}:\d{2}:\d{2})\s+(?P<rest>.*)$")
_LEAD_RE = re.compile(r"^(?P<prefix>(?:\[[^\[\]]*\]\s*)+)(?P<body>.*)$")


def check_tag(tag: str) -> str:
    """标签体检 ✓ —— 有空隙/方括号就 `ValueError` ✗（这种标签会毁掉 grep ✓）

    不在 `TAGS` 里**只登记不报错** ✓：`UNKNOWN_TAGS` 攒着交给测试断言 ✓。
    """
    tag = str(tag).strip()
    if not tag:
        raise ValueError("日志标签不能为空 ✗")
    if _BAD_TAG_RE.search(tag):
        raise ValueError(f"日志标签不能含空格/方括号/换行：{tag!r} ✗")
    if tag not in TAGS:
        UNKNOWN_TAGS.add(tag)
    return tag


def tagged(tag: str):
    """装饰器：整个方法体都在 ``[标签]`` 下 ✓（不用改一行缩进 ✓）

    用法::

        @tagged("菜单")
        def click_menu_text(self, ...):
            self.say("候选：50km内 ✓")     # -> [菜单] 候选：50km内 ✓

    嵌套装饰器 = 嵌套前缀 ✓（``[跑路][菜单] …`` ✓），异常退出也保证出栈 ✓
    （否则一个异常就会让后面所有日志挂错标签 ✗✗）。

    **没 `log_ctx` 也照跑** ✓：对象是测试替身 / 半初始化时，日志是**旁路** ✓ ——
    绝不能因为"加不上前缀"把主流程打断 ✗（日志挂掉不能带崩机器人 ✓）。
    """
    tag = check_tag(tag)

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            ctx = getattr(self, "log_ctx", None)
            if ctx is None:
                return fn(self, *args, **kwargs)
            with ctx(tag):
                return fn(self, *args, **kwargs)

        return wrapper

    return deco


def format_prefix(stack, *, kind: str = "info") -> str:
    """标签栈 -> 前缀 ✓（``[外层][内层] `` ✓；``kind="warn"`` 再多一个 ``⚠ `` ✓）

    >>> format_prefix(["跑路", "菜单"], kind="warn")
    '[跑路][菜单] ⚠ '
    """
    tags = [str(t) for t in (stack or []) if str(t)]
    if not tags:
        return ""
    return "".join(f"[{t}]" for t in tags) + " " + MARK.get(kind, "")


def format_line(tag: str, text: str, *, kind: str = "info") -> str:
    """把一行日志排成标准样子 ✓ -> ``"[标签] 正文"``

    >>> format_line("菜单", "候选：50km内 ✓")
    '[菜单] 候选：50km内 ✓'
    >>> format_line("落地", "HUD 没动 ✗", kind="warn")
    '[落地] ⚠ HUD 没动 ✗'
    """
    return format_prefix([str(tag).strip() or "?"], kind=kind) + str(text).strip()


def parse_line(line: str) -> dict:
    """一行日志 -> ``{"ts": "21:43:26", "tags": ["跑路", "菜单"], "kind": "warn", "text": "…"}`` ✓

    认不出时间戳也不报错 ✓（``ts`` 给 `""`）—— 只要求前缀能拆 ✓。
    """
    line = str(line).rstrip("\n")
    if line.startswith("\ufeff"):        # 别的工具写的文件可能带 BOM ✓（别让它吃掉第一行的时间戳 ✗）
        line = line.lstrip("\ufeff")
    m = _TS_RE.match(line)
    ts = m.group("ts") if m else ""
    rest = (m.group("rest") if m else line).strip()
    pm = _LEAD_RE.match(rest)
    tags = _TAG_RE.findall(pm.group("prefix")) if pm else []
    body = pm.group("body") if pm else rest
    kind = "info"
    for name, mark in MARK.items():
        if body.startswith(mark):
            kind = name
            body = body[len(mark):]
            break
    return {"ts": ts, "tags": tags, "kind": kind, "text": body}


def ensure_tag(text: str, tag: str = "面板") -> str:
    """一行（可能带时间戳）**没标签就补上** ✓ -> 面板 / 监控线程收口用 ✓

    * 已带 `[菜单]` 的原样返回 ✓（机器人说的话绝不能被改成 `[面板]` ✗）
    * 有时间戳就**补在时间戳后面** ✓，且保持"两个空格"的排版 ✓

    >>> ensure_tag("切屏热键已注册 ✓")
    '[面板] 切屏热键已注册 ✓'
    >>> ensure_tag("18:13:40  切屏热键已注册 ✓")
    '18:13:40  [面板] 切屏热键已注册 ✓'
    >>> ensure_tag("18:13:40  [菜单] 候选 ✓")
    '18:13:40  [菜单] 候选 ✓'
    """
    m = _TS_RE.match(text)
    if m:                                   # 注意用 end("ts") ✓ —— end() 是整个匹配（含正文 ✗）
        head, rest = text[: m.end("ts")], text[m.end("ts"):]
    else:
        head, rest = "", text
    body = rest.strip()
    if body.startswith("["):
        return text
    return f"{head}  {format_prefix([tag])}{body}" if head else format_prefix([tag]) + body


def _w(text: str) -> int:
    """显示宽度 ✓（中文占两格 ✓ —— 不然表格列对不齐 ✗）"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _w(text))


def summarize(lines, *, tail: int = 0) -> dict:
    """日志行 -> 按标签的账本 ✓（标准化的意义就在这：**数得出来** ✓）

    ``by_tag`` 只按**最内层标签**记账 ✓（外层是上下文，外层也记会重复计数 ✗）。
    ``fail`` = 行尾带 ✗ 或 level=error ✓（"失败了几次"是最该看的数 ✓）。
    """
    rows = []
    for raw in lines:
        s = str(raw).rstrip("\n").strip()
        if not s or s.startswith("====="):          # 空行 / 面板分隔线 ✓
            continue
        rows.append(parse_line(s))
    if tail and tail > 0:
        rows = rows[-tail:]

    by_tag: dict = {}
    untagged = 0
    for p in rows:
        tags = p["tags"]
        if not tags:
            untagged += 1
            continue
        d = by_tag.setdefault(tags[-1], {"n": 0, "warn": 0, "skip": 0, "error": 0, "fail": 0})
        d["n"] += 1
        if p["kind"] in ("warn", "skip", "error"):
            d[p["kind"]] += 1
        if p["kind"] == "error" or "✗" in p["text"]:
            d["fail"] += 1
    return {"total": len(rows), "untagged": untagged, "by_tag": by_tag}


def format_summary(summary: dict, *, top: int = 0) -> str:
    """账本 -> 一张对齐的表 ✓（按行数从多到少 ✓）"""
    total = max(1, summary["total"])
    items = sorted(summary["by_tag"].items(), key=lambda kv: (-kv[1]["n"], kv[0]))
    if top and top > 0:
        items = items[:top]

    head = ("标签", "行数", "注意", "失败", "占比")
    rows = [head]
    for tag, d in items:
        rows.append((tag, str(d["n"]), str(d["warn"] + d["skip"]),
                     str(d["fail"]), f"{d['n'] / total * 100:.1f}%"))

    w0 = max(_w(r[0]) for r in rows)
    w = [max(len(r[i]) for r in rows) for i in (1, 2, 3, 4)]
    out = []
    for r in rows:
        out.append(_pad(r[0], w0) + "  " + "  ".join(r[i].rjust(w[i - 1]) for i in range(1, 5)))
    out.append("")
    out.append(f"共 {summary['total']} 行，无标签 {summary['untagged']} 行 ✓")
    return "\n".join(out)
