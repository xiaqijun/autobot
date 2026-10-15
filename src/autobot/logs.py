"""EVE 日志尾随与解析 —— 精确状态源。

为什么优先用日志而不是 OCR
==========================
日志是**游戏自己写出来的结构化文本**：零识别误差、零延迟、零 CPU。
OCR 要去猜像素，而日志直接把答案写在纸上。

日志文件与编码（实测，猜的话必错）
==================================
================================  ====================  ==========================
目录                              编码                  行格式
================================  ====================  ==========================
``Gamelogs/``                     **UTF-8（无 BOM）**   ``[ 时间 ] (类型) 文本``
``Chatlogs/``                     **UTF-16（带 BOM）**  ``[ 时间 ] 说话人 > 文本``
================================  ====================  ==========================

文件名形如 ``20261015_012146_2124780916.txt``：时间戳 + 会话 ID。
``Chatlogs`` 的频道名是**本地化的**（``新手帮助`` = Rookie Help），
所以匹配频道要用 ``Channel ID``（``system_263238_263259``），不能用名字。

三个必须知道的坑
================
1. **``</localized>`` 大多不存在** —— 实测 293 个开标签只有 77 个闭标签。
   真正终止本地化术语的是结尾的 ``*``：

       ``<localized hint="Venerate">维内雷特* 恒星系。``

2. **``Chatlogs`` 每条消息前都有一个 BOM** —— 实测 651 处，形如
   ``\\r\\n\\ufeff[ 时间 ] 说话人 > 文本``。**不剥掉就匹配不到行首的 ``[``**。

3. **标记不是合法 XML** —— ``<color>`` 出现 764 次从没闭合，``<font>`` 开 382 闭 188。
   **不能用 XML 解析器**，只能用正则清理。

语言无关的匹配锚点
==================
消息里带 ``<localized hint="英文名">``，这正是我们需要的：

    从<localized hint="Venerate">维内雷特*跳到<localized hint="Gallant">加兰特*

即使客户端是中文，**``hint`` 里的英文名也是稳定的**。
:attr:`GameLogEntry.hints` 把它们抽出来，用英文名做匹配就不会被客户端语言影响。
同理 ``<a href="showinfo:52996">`` 里的数字是**物品类型 ID**。
"""

from __future__ import annotations

import codecs
import ctypes
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

__all__ = [
    "GAMELOG_ENCODING",
    "CHATLOG_ENCODING",
    "GameLogEntry",
    "ChatMessage",
    "ChatChannel",
    "GameLogWatcher",
    "ChatLogWatcher",
    "clean_text",
    "extract_hints",
    "default_log_dir",
    "find_latest_gamelog",
    "list_chat_channels",
    "find_chatlog",
]

GAMELOG_ENCODING = "utf-8"
"""``Gamelogs/`` 的编码。实测无 BOM。"""

CHATLOG_ENCODING = "utf-16"
"""``Chatlogs/`` 的编码。实测带 BOM，且**每条消息前还有一个 BOM**。"""

# ---------------------------------------------------------------- 标记清理

# 本地化术语：取到结尾的 `*`，没有 `*` 就取到下一个 `<` 或行尾。
# `*` 是 EVE 标记"这是翻译过的术语"的符号，也是实测唯一可靠的终止符 ——
# 因为 </localized> 在 293 个开标签里只出现了 77 次。
_LOCALIZED_RE = re.compile(r'<localized\s+hint="([^"]*)"\s*>([^<]*?)(?:\*|(?=<)|$)')
_HINT_RE = re.compile(r'<localized\s+hint="([^"]*)"')
_SHOWINFO_RE = re.compile(r"showinfo:(\d+)")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")
_BOM_RE = re.compile("^\ufeff+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_TRAIL_WS_RE = re.compile(r"[ \t]+\n")


def extract_hints(text: str) -> tuple[str, ...]:
    """抽出所有 ``<localized hint="...">`` 里的**英文名**。

    这是语言无关的匹配锚点：无论客户端是中文还是英文，
    ``hint`` 里都是同一种语言（英文）的正式名称。
    """
    return tuple(_HINT_RE.findall(text))


def clean_text(text: str) -> str:
    """把 EVE 的富文本标记清理成可读纯文本。

    处理顺序有讲究：

    1. 先把 ``<localized>`` 换成它的**本地化显示名**（丢掉 ``hint`` 和结尾的 ``*``）
    2. ``<br>`` 换成换行
    3. 剩下的标签一律删掉

    注意**不能**用 XML 解析器 —— 这些标记不是良构的
    （``<color>`` 出现 764 次从没闭合过）。
    """
    out = _LOCALIZED_RE.sub(lambda m: m.group(2).strip(), text)
    out = _BR_RE.sub("\n", out)
    out = _TAG_RE.sub("", out)
    out = out.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    out = _TRAIL_WS_RE.sub("\n", out)
    out = _MULTI_NL_RE.sub("\n\n", out)
    return out.strip()


def item_type_ids(text: str) -> tuple[int, ...]:
    """抽出 ``showinfo:<数字>`` 里的**物品类型 ID**，也是语言无关的。"""
    return tuple(int(x) for x in _SHOWINFO_RE.findall(text))


# ---------------------------------------------------------------- 数据结构

_GAMELOG_LINE_RE = re.compile(
    r"^\[\s*(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2}):(\d{2})\s*\]\s*"
    r"(?:\(([^)]*)\)\s*)?(.*)$"
)
_CHATLOG_LINE_RE = re.compile(
    r"^\[\s*(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2}):(\d{2})\s*\]\s*"
    r"([^>]*?)\s*>\s*(.*)$"
)
_CHANNEL_ID_RE = re.compile(r"Channel\s+ID:\s*(\S+)")
_CHANNEL_NAME_RE = re.compile(r"Channel\s+Name:\s*(.+?)\s*$", re.MULTILINE)
_LISTENER_RE = re.compile(r"Listener:\s*(.+?)\s*$", re.MULTILINE)
_SESSION_STARTED_RE = re.compile(r"Session\s+started:\s*(.+?)\s*$", re.MULTILINE)


def _parse_ts(groups: tuple[str, ...]) -> datetime:
    y, mo, d, h, mi, s = (int(g) for g in groups)
    return datetime(y, mo, d, h, mi, s)


@dataclass(frozen=True)
class GameLogEntry:
    """``Gamelogs`` 里的一条逻辑条目。

    注意"逻辑"二字：一条条目可能跨多个物理行（含 ``<br>`` 的对话会换行）。
    解析器会把续行合并进来。

    :param timestamp: 日志时间戳（**本地时间**，EVE 写的，精度到秒）。
    :param kind: 事件类型，实测有 ``combat`` / ``notify`` / ``question`` /
        ``info`` / ``bounty`` / ``hint`` / ``warning``，以及空串（跳星系、离站等）。
    :param text: 清理后的纯文本。
    :param raw: 原始文本（未清理），便于调试或自行解析。
    :param hints: ``<localized hint="...">`` 里的英文名，**语言无关**。
    """

    timestamp: datetime
    kind: str
    text: str
    raw: str
    hints: tuple[str, ...] = ()

    @property
    def is_dialog(self) -> bool:
        """是否是等待玩家确认的弹窗（``question`` / ``warning``）。

        这类事件通常需要**立刻处理**，否则会卡住客户端。
        """
        return self.kind in ("question", "warning")

    def mentions(self, english_name: str) -> bool:
        """条目里是否提到了某个**英文名**（不区分大小写）。

        用 ``hints`` 匹配，所以不受客户端语言影响。
        """
        want = english_name.strip().lower()
        return any(h.lower() == want for h in self.hints)

    def __str__(self) -> str:
        flat = self.text.replace("\n", " ")
        return f"[{self.timestamp:%H:%M:%S}] ({self.kind or '-'}) {flat[:80]}"


@dataclass(frozen=True)
class ChatMessage:
    """``Chatlogs`` 里的一条消息。"""

    timestamp: datetime
    channel_id: str
    channel_name: str
    speaker: str
    text: str

    @property
    def is_system(self) -> bool:
        """是否是系统消息（EVE 系统 / EVE System）。"""
        return self.speaker.strip().lower() in ("eve系统", "eve system")

    def __str__(self) -> str:
        return f"[{self.timestamp:%H:%M:%S}] {self.speaker} > {self.text[:80]}"


@dataclass(frozen=True)
class ChatChannel:
    """一个聊天频道日志文件的元信息。"""

    path: Path
    channel_id: str
    channel_name: str
    listener: str
    session_id: str


# ---------------------------------------------------------------- 底层尾随


class LogTail:
    """按字节偏移增量读取一个文本文件，产出**新增的完整行**。

    处理三件事：
      · **增量解码** —— 多字节字符可能被切成两半，用增量解码器跨次保存状态
      · **半行** —— 文件可能正写到一半，最后一行不完整时留到下次
      · **文件被替换/截断** —— 大小变小就重置（EVE 每次会话写新文件）
    """

    def __init__(self, path: str | Path, encoding: str, *, from_start: bool = False) -> None:
        self.path = Path(path)
        self.encoding = encoding
        self._decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        self._buffer = ""
        self._pos = 0
        self._opened = False
        # 「第一次打开时是否跳到末尾」只对**第一次**有效：
        # 之后的重开都是因为文件被截断/轮转，那种情况必须从头读新内容。
        self._at_end_on_first_open = not from_start
        self._first_open = True
        # **构造时就把位置定下来**，不要拖到第一次 poll。
        # 惰性打开会让"构造之后、首次 poll 之前"写入的内容被整个跳过 ——
        # 因为"跳到末尾"那一步会把当时的文件大小当成起点。
        self._open()
        if not self._opened:
            # 构造时文件还不存在。那么它之后出现时应当**从头读** ——
            # 对调用方来说那些内容都是新的，沿用在末尾起步的语义会整个跳过它。
            self._at_end_on_first_open = False

    def _open(self) -> None:
        """打开（或重新打开）文件并确定起始偏移。"""
        try:
            size = self.path.stat().st_size
        except OSError:
            self._opened = False
            return
        if self._first_open and self._at_end_on_first_open:
            self._pos = size
        else:
            # 被截断 / 换成了新文件 / 文件刚出现 —— 都要从头读
            self._pos = 0
        self._first_open = False
        self._decoder.reset()
        self._buffer = ""
        self._opened = True

    def poll(self) -> list[str]:
        """返回自上次调用以来新增的**完整行**。文件不存在时返回空列表。"""
        try:
            stat = self.path.stat()
        except OSError:
            # 文件没了（会话结束/被清理）—— 不报错，静默等待
            self._opened = False
            return []

        # 大小变小说明文件被截断或换成了新文件，必须重置偏移
        if self._opened and stat.st_size < self._pos:
            self._open()
        if not self._opened:
            self._open()

        if stat.st_size == self._pos:
            return []

        try:
            with self.path.open("rb") as fh:
                fh.seek(self._pos)
                chunk = fh.read()
        except OSError:
            return []
        self._pos += len(chunk)

        text = self._decoder.decode(chunk)
        if not text:
            return []

        self._buffer += text
        # 保留最后一个不完整的行（没有换行符结尾的部分）
        lines = self._buffer.split("\n")
        self._buffer = lines.pop()
        return [line.rstrip("\r") for line in lines]

    def peek_buffer(self) -> str:
        """看一眼缓冲区里那段**没有换行结尾**的残留内容（**不清空**）。

        .. note::
           为什么是"看一眼"而不是"取走"：残留内容可能只是一行的**前半截**
           （比如 ``[ 2026.01.0``）。直接取走会把它丢掉，后续写入的内容
           就再也拼不回这一行了 —— 而 EVE 确实可能写一半停一下。

           所以由调用方判断它是否已经是一整条（能用行正则匹配上就说明是），
           确认收下之后再调 :meth:`drop_buffer`。
        """
        return self._buffer.rstrip("\r")

    def drop_buffer(self) -> None:
        """丢弃缓冲区的残留内容。只在确认它已被收下之后调用。"""
        self._buffer = ""

    def file_idle(self, seconds: float) -> bool:
        """文件是否已经静默了至少 ``seconds`` 秒。

        EVE 写完一条日志后不一定立刻写换行，也可能停一会儿再写下一条。
        "多久没动过"是判断"这一批写完了"最可靠的依据。

        .. note::
           ``seconds <= 0`` 一律当作"不等待"直接返回 ``True``。

           不这么写会出一个**偶发**的怪 bug：Windows 的文件时间戳可能比
           ``time.time()`` **快几毫秒**（系统时钟按 ~15.6ms 的粒度更新，
           而 NTFS 时间戳更精细），于是 ``time.time() - mtime`` 是**负数**，
           ``>= 0`` 就不成立 —— 表现为"明明设了 ``flush_idle=0``，
           却什么都吐不出来"。这个 bug 在满负载跑测试时大约 5 次出现 1 次。
        """
        if seconds <= 0:
            return True
        try:
            return time.time() - self.path.stat().st_mtime >= seconds
        except OSError:
            return True


# ---------------------------------------------------------------- 游戏日志


class GameLogWatcher:
    """尾随 ``Gamelogs``，产出完整的 :class:`GameLogEntry`。

    :param path: 指定日志文件。与 ``log_dir`` 二选一。
    :param log_dir: 日志根目录，自动跟随最新的会话日志。
    :param session_id: 多开时指定会话 ID（文件名里那串数字），
        不指定则跟随最新的。
    :param from_start: ``False``（默认）从文件**末尾**开始，只读新增内容 ——
        否则一启动就会把历史事件当成"刚发生"重放一遍。
        做回测/分析时传 ``True``。
    :param flush_idle: 文件静默多少秒后，把没换行结尾的那行也交出来。
    :param switch_interval: 检查"有没有更新的会话日志"的间隔（秒）。

    用法::

        w = GameLogWatcher()          # 跟随最新会话
        while True:
            for e in w.poll():
                if e.is_dialog:
                    print("需要处理弹窗:", e.text)
            time.sleep(0.2)
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        log_dir: str | Path | None = None,
        session_id: str | None = None,
        from_start: bool = False,
        flush_idle: float = 0.4,
        switch_interval: float = 2.0,
    ) -> None:
        if path is None and log_dir is None:
            log_dir = default_log_dir()
        self._explicit_path = Path(path) if path is not None else None
        self._log_dir = Path(log_dir) if log_dir is not None else None
        self._session_id = session_id
        self._from_start = from_start
        self._flush_idle = flush_idle
        self._switch_interval = switch_interval

        self._tail: LogTail | None = None
        self._pending: list[str] = []
        self._pending_ts: datetime | None = None
        self._pending_kind: str = ""
        self._last_check = 0.0

        if self._explicit_path is not None:
            self._start(self._explicit_path)

    # ---- 生命周期 ----

    def _start(self, path: Path) -> None:
        self._tail = LogTail(path, GAMELOG_ENCODING, from_start=self._from_start)
        self._reset()

    def _reset(self) -> None:
        self._pending = []
        self._pending_ts = None
        self._pending_kind = ""

    def _maybe_switch(self) -> list[GameLogEntry]:
        """发现更新的会话日志就切过去，返回**旧文件里剩下的条目**。

        刻意把残留条目交出去而不是丢弃：客户端重启会开新日志文件，
        切换瞬间旧文件里可能正好有待处理的弹窗，丢了就会漏事件。
        """
        if self._log_dir is None:
            return []
        now = time.time()
        if now - self._last_check < self._switch_interval:
            return []
        self._last_check = now
        newest = find_latest_gamelog(self._log_dir, session_id=self._session_id)
        if newest is None:
            return []
        current = getattr(self._tail, "path", None)
        if current is not None and newest == current:
            return []
        leftover = self._drain(force_flush=True) if self._tail is not None else []
        self._start(newest)
        return leftover

    # ---- 解析 ----

    def _feed(self, line: str) -> None:
        """把一行喂给解析器。以 ``[ 时间 ] (类型)`` 开头则开启新条目，否则算续行。"""
        m = _GAMELOG_LINE_RE.match(line)
        if m:
            self._pending = [line]
            try:
                self._pending_ts = _parse_ts(m.groups()[:6])
            except ValueError:
                self._pending_ts = None
            self._pending_kind = m.group(7) or ""
        elif self._pending:
            self._pending.append(line)

    def _take(self, out: list[GameLogEntry]) -> None:
        """把当前 pending 作为一条**完整**条目交给 ``out``，然后清空。

        ``text`` 只保留**正文**：开头的 ``[ 时间 ] (类型)`` 已经拆进了
        :attr:`GameLogEntry.timestamp` 和 :attr:`GameLogEntry.kind`，
        再留在正文里就是重复。
        """
        if self._pending and self._pending_ts is not None:
            raw = "\n".join(self._pending)
            head = _GAMELOG_LINE_RE.match(_BOM_RE.sub("", self._pending[0]))
            body_lines = ([head.group(8)] if head else []) + self._pending[1:]
            out.append(
                GameLogEntry(
                    timestamp=self._pending_ts,
                    kind=self._pending_kind,
                    text=clean_text("\n".join(body_lines)),
                    raw=raw,
                    hints=extract_hints(raw),
                )
            )
        self._reset()

    def _drain(self, *, force_flush: bool = False) -> list[GameLogEntry]:
        """把文件里现有的内容解析成完整条目。**不做会话切换检查。**"""
        if self._tail is None:
            return []
        out: list[GameLogEntry] = []
        for line in self._tail.poll():
            clean = _BOM_RE.sub("", line)
            if self._pending and _GAMELOG_LINE_RE.match(clean):
                self._take(out)  # 新条目开始 -> 上一条可以交出去了
            self._feed(clean)

        # 文件静默够久说明"这一批写完了"
        if force_flush or self._tail.file_idle(self._flush_idle):
            frag = _BOM_RE.sub("", self._tail.peek_buffer())
            if frag and _GAMELOG_LINE_RE.match(frag):
                # 没有换行结尾，但已经是一整条了（EVE 有时不写换行）—— 收下
                self._tail.drop_buffer()
                if self._pending:
                    self._take(out)
                self._feed(frag)
            # 不像完整一行就**留在缓冲区**，等后续内容补全。直接扔掉的话，
            # 一条被切成 "[ 2026.01.0" + "1 00:00:01 ] ..." 的日志就永远丢了。
            self._take(out)
        return out

    def poll(self) -> list[GameLogEntry]:
        """返回自上次调用以来**已经完整**的条目。

        .. note::
           一条条目只有在下一条条目开始、或文件静默超过 ``flush_idle`` 秒后
           才算"完整" —— 因为一份多行条目只能这样确定边界。
           所以最多有 ``flush_idle`` 的延迟，这是解析正确性的代价。
           需要零延迟响应的场景（比如等一个弹窗出现），可以调小 ``flush_idle``。
        """
        return self._maybe_switch() + self._drain()


# ---------------------------------------------------------------- 聊天日志


class ChatLogWatcher:
    """尾随一个 ``Chatlogs`` 文件，产出 :class:`ChatMessage`。

    **匹配频道要用 ``channel_id`` 而不是名字** —— 频道名是本地化的
    （本机上是 ``新手帮助``，英文客户端上会是 ``Rookie Help``）。
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        log_dir: str | Path | None = None,
        channel_id: str | None = None,
        from_start: bool = False,
        flush_idle: float = 0.4,
    ) -> None:
        if path is None:
            if log_dir is None:
                log_dir = default_log_dir()
            found = find_chatlog(channel_id, log_dir=log_dir)
            if found is None:
                raise FileNotFoundError(
                    f"没找到聊天频道 {channel_id or '(任意)'} 的日志，目录 {log_dir}"
                )
            path = found.path
        self.path = Path(path)
        info = _read_chat_header(self.path)
        self.channel_id = info.channel_id
        self.channel_name = info.channel_name
        self.listener = info.listener
        self._tail = LogTail(self.path, CHATLOG_ENCODING, from_start=from_start)
        self._flush_idle = flush_idle
        # 头部占的几行会被当成普通行吐出来，解析时自然被忽略（不以 `[` 开头）

    def _parse(self, line: str) -> ChatMessage | None:
        # 每条消息前的 BOM 必须剥掉，否则匹配不到行首的 `[`
        line = _BOM_RE.sub("", line)
        m = _CHATLOG_LINE_RE.match(line)
        if not m:
            return None
        try:
            ts = _parse_ts(m.groups()[:6])
        except ValueError:
            return None
        return ChatMessage(
            timestamp=ts,
            channel_id=self.channel_id,
            channel_name=self.channel_name,
            speaker=m.group(7).strip(),
            text=m.group(8).strip(),
        )

    def poll(self) -> list[ChatMessage]:
        """返回新增的聊天消息。"""
        lines = self._tail.poll()
        # 文件静默够久，缓冲区里可能是"没有换行结尾"的最后一条。
        # 只收**能被消息正则匹配上**的；否则留在缓冲区等后续内容补全。
        if self._tail.file_idle(self._flush_idle):
            frag = self._tail.peek_buffer()
            if frag and _CHATLOG_LINE_RE.match(_BOM_RE.sub("", frag)):
                self._tail.drop_buffer()
                lines.append(frag)
        out: list[ChatMessage] = []
        for line in lines:
            msg = self._parse(line)
            if msg is not None:
                out.append(msg)
        return out


# ---------------------------------------------------------------- 发现日志


def default_log_dir() -> Path:
    """EVE 的日志根目录。

    从 Windows 的"文档"已知文件夹推导，而**不是**猜 ``~/Documents`` ——
    "文档"可能被重定向到别的盘（本机就是：用户目录在 ``C:``，
    文档实际在 ``D:\\Users\\xiaqi\\Documents``）。
    """
    docs: Path | None = None
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_PERSONAL = 0x0005，0x0000 = SHGFP_TYPE_CURRENT
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0005, None, 0, buf) == 0:
                docs = Path(buf.value)
        except (OSError, AttributeError):
            docs = None
    if docs is None:
        docs = Path.home() / "Documents"
    return docs / "EVE" / "logs"


def _session_id_of(path: Path) -> str:
    """从文件名里取会话 ID（``20261015_012146_2124780916.txt`` → ``2124780916``）。"""
    stem = path.stem
    parts = stem.split("_")
    return parts[2] if len(parts) >= 3 else ""


def find_latest_gamelog(
    log_dir: str | Path | None = None, *, session_id: str | None = None
) -> Path | None:
    """找最新的游戏日志文件。

    :param session_id: 多开时指定会话 ID（文件名里那串数字）。
        不指定则返回全局最新的。

    .. note::
       ``log_dir`` 一律指 **logs 根目录**（含 ``Gamelogs/`` 和 ``Chatlogs/`` 的那层），
       子目录由本函数拼接。早先版本把 ``log_dir`` 当成了 ``Gamelogs`` 本身，
       调用方传根目录就会静默找不到任何文件。

    客户端刚启动时会先建一个**只有表头**的日志（约 177 字节，没有"收听者"行），
    登录后才建真正的会话日志。两者都会被找到，但真正的会话日志会持续增长，
    所以"按修改时间取最新"在正常运行时总能选对。
    """
    root = Path(log_dir) if log_dir is not None else default_log_dir()
    directory = root / "Gamelogs"
    if not directory.is_dir():
        return None
    best: Path | None = None
    best_mtime = -1.0
    for p in directory.glob("*.txt"):
        if session_id is not None and _session_id_of(p) != session_id:
            continue
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if mtime > best_mtime:
            best, best_mtime = p, mtime
    return best


def _read_chat_header(path: Path) -> ChatChannel:
    """读聊天日志的表头，拿到频道 ID / 名称 / 收听者。"""
    try:
        with path.open("rb") as fh:
            raw = fh.read(2048)
        text = raw.decode(CHATLOG_ENCODING, errors="replace")
    except OSError:
        text = ""
    id_m = _CHANNEL_ID_RE.search(text)
    name_m = _CHANNEL_NAME_RE.search(text)
    listener_m = _LISTENER_RE.search(text)
    return ChatChannel(
        path=path,
        channel_id=id_m.group(1) if id_m else "",
        channel_name=name_m.group(1) if name_m else path.stem.split("_")[0],
        listener=listener_m.group(1) if listener_m else "",
        session_id=_session_id_of(path),
    )


def list_chat_channels(
    log_dir: str | Path | None = None, *, session_id: str | None = None
) -> list[ChatChannel]:
    """列出所有聊天频道日志，按修改时间从新到旧。

    用 ``channel_id`` 匹配频道，**不要用 ``channel_name``** ——
    后者是本地化的，中文客户端和英文客户端的名字不一样。

    ``log_dir`` 指 **logs 根目录**，子目录由本函数拼接。
    """
    root = Path(log_dir) if log_dir is not None else default_log_dir()
    directory = root / "Chatlogs"
    if not directory.is_dir():
        return []
    items: list[tuple[float, ChatChannel]] = []
    for p in directory.glob("*.txt"):
        if session_id is not None and _session_id_of(p) != session_id:
            continue
        try:
            items.append((p.stat().st_mtime, _read_chat_header(p)))
        except OSError:
            continue
    items.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in items]


def find_chatlog(
    channel_id_or_name: str | None = None,
    *,
    log_dir: str | Path | None = None,
    session_id: str | None = None,
) -> ChatChannel | None:
    """按 ``channel_id`` 找频道日志；``None`` 则返回最新的那个。

    找不到精确的 ``channel_id`` 时会退回按**文件名前缀**匹配，
    方便传 ``"新手帮助"`` 这类人类可读的名字去调试。
    """
    channels = list_chat_channels(log_dir, session_id=session_id)
    if not channels:
        return None
    if channel_id_or_name is None:
        return channels[0]
    want = channel_id_or_name.strip()
    for c in channels:
        if c.channel_id == want:
            return c
    for c in channels:
        if c.channel_name == want or c.path.stem.startswith(want):
            return c
    return None
