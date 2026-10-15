"""``autobot.logs`` 的单元测试。

用 ``os.utime`` 精确控制文件的修改时间来驱动"文件是否已静默"的判断，
所以**不需要 sleep**，整套跑得很快，而且结果是确定的。
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

import pytest

from autobot.logs import (
    CHATLOG_ENCODING,
    GAMELOG_ENCODING,
    ChatLogWatcher,
    ChatMessage,
    GameLogEntry,
    GameLogWatcher,
    clean_text,
    extract_hints,
    item_type_ids,
)

# ---------------------------------------------------------------- 工具


def touch_ago(path: Path, seconds: float) -> None:
    """把文件的修改时间设成 ``seconds`` 秒之前 —— 用来确定性地触发"文件已静默"。"""
    t = time.time() - seconds
    os.utime(path, (t, t))


def append(path: Path, text: str, encoding: str = GAMELOG_ENCODING) -> None:
    with path.open("a", encoding=encoding, newline="") as fh:
        fh.write(text)


def make_gamelog(tmp_path: Path, body: str = "") -> Path:
    p = tmp_path / "20260101_000000_999.txt"
    p.write_text(
        "------------------------------------------------------------\n"
        "  游戏记录\n"
        "  收听者: tester\n"
        "  进程开始: 2026.01.01 00:00:00\n"
        "------------------------------------------------------------\n",
        encoding=GAMELOG_ENCODING,
    )
    if body:
        append(p, body)
    return p


def entry_line(ts: str, kind: str, text: str) -> str:
    return f"[ 2026.01.01 {ts} ] ({kind}) {text}\r\n"


# ---------------------------------------------------------------- 标记清理


@pytest.mark.parametrize(
    ("src", "want"),
    [
        ("舰船正在停止", "舰船正在停止"),
        ("<br>", ""),
        ("第一行<br>第二行", "第一行\n第二行"),
        ("<color=0xff00ffff><b>5</b> 点伤害", "5 点伤害"),
        ("<font size=10>对</font> 目标", "对 目标"),
        # 本地化术语：结尾的 `*` 是终止符，`</localized>` 通常根本不存在
        ('<localized hint="Venerate">维内雷特*恒星系', "维内雷特恒星系"),
        ('<localized hint="Gallant">加兰特*</localized>', "加兰特"),
        # 没有 `*` 也没有闭标签时，退到下一个 `<` 或行尾
        ('<localized hint="Foo">名字<other>尾巴', "名字尾巴"),
        ("&amp;&lt;&gt;", "&<>"),
    ],
)
def test_clean_text(src: str, want: str) -> None:
    assert clean_text(src) == want


def test_clean_text_keeps_plain_text_intact() -> None:
    s = "从维内雷特跳到加兰特"
    assert clean_text(s) == s


def test_extract_hints_is_language_independent() -> None:
    """hint 里的英文名不受客户端语言影响，这是匹配的锚点。"""
    raw = '从<localized hint="Venerate">维内雷特*跳到<localized hint="Gallant">加兰特*'
    assert extract_hints(raw) == ("Venerate", "Gallant")


def test_extract_hints_empty_when_none() -> None:
    assert extract_hints("舰船正在停止") == ()


def test_item_type_ids() -> None:
    assert item_type_ids('<a href="showinfo:52996">星币</a>') == (52996,)
    assert item_type_ids("无") == ()


# ---------------------------------------------------------------- 数据结构


def make_entry(kind: str = "notify", text: str = "x", hints: tuple[str, ...] = ()) -> GameLogEntry:
    return GameLogEntry(
        timestamp=datetime(2026, 1, 1, 0, 0, 0),
        kind=kind, text=text, raw=text, hints=hints,
    )


@pytest.mark.parametrize("kind", ["question", "warning"])
def test_is_dialog_true(kind: str) -> None:
    """question/warning 是等待玩家确认的弹窗，通常必须立刻处理。"""
    assert make_entry(kind).is_dialog is True


@pytest.mark.parametrize("kind", ["notify", "combat", "info", "bounty", ""])
def test_is_dialog_false(kind: str) -> None:
    assert make_entry(kind).is_dialog is False


def test_mentions_uses_hints_case_insensitively() -> None:
    e = make_entry(hints=("Venerate", "Gallant"))
    assert e.mentions("venerate")
    assert e.mentions("GALLANT")
    assert not e.mentions("Vexor")


def test_mentions_does_not_match_display_text() -> None:
    """必须用英文 hint 匹配 —— 用中文显示名会在英文客户端上失效。"""
    e = make_entry(text="从维内雷特跳到加兰特", hints=("Venerate", "Gallant"))
    assert not e.mentions("维内雷特")


def test_chat_message_is_system() -> None:
    def msg(speaker: str) -> ChatMessage:
        from datetime import datetime
        return ChatMessage(datetime(2026, 1, 1), "local", "本地", speaker, "hi")

    assert msg("EVE系统").is_system
    assert msg("EVE System").is_system
    assert msg("EVE系统 ").is_system
    assert not msg("Alice").is_system


# ---------------------------------------------------------------- 增量尾随


def test_file_idle_zero_means_no_waiting(tmp_path: Path) -> None:
    """``file_idle(0)`` 必须是"不等待"，**无条件**。

    不这么保证会出一个偶发怪 bug：Windows 的文件时间戳可能比 ``time.time()``
    快几毫秒（系统时钟按 ~15.6ms 粒度更新，NTFS 时间戳更精细），
    于是 ``time.time() - mtime`` 是**负数**，``>= 0`` 不成立 ——
    表现为"设了 ``flush_idle=0`` 却什么都不吐"。

    实测满负载跑全套时大约 5 次出 1 次，所以单独钉住。
    """
    from autobot.logs import LogTail

    p = make_gamelog(tmp_path)
    tail = LogTail(p, GAMELOG_ENCODING, from_start=True)
    for _ in range(20):  # 反复调用，把"时间戳比 now 快"的情形覆盖到
        assert tail.file_idle(0.0) is True
        assert tail.file_idle(-1.0) is True


def test_file_idle_positive_waits_for_real_idleness(tmp_path: Path) -> None:
    """正的阈值仍然要真的等 —— 别把上面的修复写成"永远空闲"。"""
    from autobot.logs import LogTail

    p = make_gamelog(tmp_path)
    tail = LogTail(p, GAMELOG_ENCODING, from_start=True)
    touch_ago(p, 0.0)
    assert tail.file_idle(5.0) is False
    touch_ago(p, 10.0)
    assert tail.file_idle(5.0) is True


def test_from_start_false_skips_existing_history(tmp_path: Path) -> None:
    """默认必须从末尾开始 —— 否则一启动就会把历史事件当"刚发生"重放。"""
    p = make_gamelog(tmp_path, body=entry_line("00:00:01", "notify", "历史事件"))
    w = GameLogWatcher(p, from_start=False)
    assert w.poll() == []


def test_from_start_true_reads_history(tmp_path: Path) -> None:
    p = make_gamelog(tmp_path, body=entry_line("00:00:01", "notify", "历史事件"))
    w = GameLogWatcher(p, from_start=True, flush_idle=0.0)
    got = w.poll()
    assert len(got) == 1
    assert got[0].text == "历史事件"


def test_partial_line_is_not_emitted(tmp_path: Path) -> None:
    p = make_gamelog(tmp_path)
    w = GameLogWatcher(p, from_start=False, flush_idle=0.5)
    append(p, "[ 2026.01.01 00:00:01 ] (notify) 写了一半")
    touch_ago(p, 0.0)  # 文件刚被动过 -> 不算静默
    assert w.poll() == []


def test_partial_line_emitted_once_file_goes_idle(tmp_path: Path) -> None:
    p = make_gamelog(tmp_path)
    w = GameLogWatcher(p, from_start=False, flush_idle=0.5)
    append(p, "[ 2026.01.01 00:00:01 ] (notify) 写了一半")
    touch_ago(p, 10.0)  # 静默够久 -> 认定为写完了
    got = w.poll()
    assert len(got) == 1
    assert got[0].text == "写了一半"


def test_multibyte_character_split_across_writes(tmp_path: Path) -> None:
    """UTF-8 的中文占 3 字节，写入可能把它切成两半 —— 增量解码器要能接住。"""
    p = make_gamelog(tmp_path)
    w = GameLogWatcher(p, from_start=False, flush_idle=0.5)
    raw = entry_line("00:00:01", "info", "中文测试").encode(GAMELOG_ENCODING)
    with p.open("ab") as fh:
        fh.write(raw[:12])  # 切在某个字符中间
    touch_ago(p, 10.0)
    assert w.poll() == [], "半个字符不该产出任何东西"
    with p.open("ab") as fh:
        fh.write(raw[12:])
    touch_ago(p, 10.0)
    got = w.poll()
    assert len(got) == 1
    assert got[0].text == "中文测试"


def test_timestamp_prefix_is_stripped_from_text(tmp_path: Path) -> None:
    """正文里不该再带 [ 时间 ] (类型) 前缀 —— 那已经是单独字段了。"""
    p = make_gamelog(tmp_path, body=entry_line("00:00:01", "notify", "舰船正在停止"))
    w = GameLogWatcher(p, from_start=True, flush_idle=0.0)
    got = w.poll()
    assert got[0].text == "舰船正在停止"
    assert got[0].kind == "notify"
    assert got[0].timestamp.hour == 0 and got[0].timestamp.second == 1


def test_multiline_entry_is_merged(tmp_path: Path) -> None:
    """含 <br> 的对话会跨物理行，必须合并成一条。"""
    p = make_gamelog(tmp_path)
    w = GameLogWatcher(p, from_start=False, flush_idle=0.5)
    append(p, "[ 2026.01.01 00:00:03 ] (question) 第一行<br>\r\n\r\n第二行\r\n")
    touch_ago(p, 10.0)
    got = w.poll()
    assert len(got) == 1
    assert got[0].kind == "question"
    assert got[0].text == "第一行\n\n第二行"
    assert "\n" in got[0].text


def test_next_entry_terminates_the_previous_one(tmp_path: Path) -> None:
    p = make_gamelog(tmp_path)
    w = GameLogWatcher(p, from_start=False, flush_idle=100.0)  # 不会因静默而 flush
    append(
        p,
        entry_line("00:00:01", "notify", "第一条")
        + entry_line("00:00:02", "notify", "第二条"),
    )
    touch_ago(p, 0.0)
    got = w.poll()
    # 第一条因为"下一条开始了"而完整；第二条还悬着
    assert [e.text for e in got] == ["第一条"]


def test_truncated_file_resets_offset(tmp_path: Path) -> None:
    """客户端重启会新建/截断日志，偏移必须重置，否则读不到新内容。"""
    p = make_gamelog(tmp_path, body=entry_line("00:00:01", "notify", "旧会话"))
    w = GameLogWatcher(p, from_start=False, flush_idle=0.5)
    p.write_text("", encoding=GAMELOG_ENCODING)  # 截断
    append(p, entry_line("00:00:09", "notify", "新会话第一条"))
    touch_ago(p, 10.0)
    got = w.poll()
    assert any("新会话第一条" in e.text for e in got), got


def test_hints_survive_into_entry(tmp_path: Path) -> None:
    p = make_gamelog(tmp_path)
    w = GameLogWatcher(p, from_start=False, flush_idle=0.5)
    append(p, entry_line("00:00:01", "", '从<localized hint="Venerate">维内雷特*跳到'
                              '<localized hint="Gallant">加兰特*'))
    touch_ago(p, 10.0)
    got = w.poll()
    assert got[0].hints == ("Venerate", "Gallant")
    assert got[0].mentions("Gallant")
    assert got[0].text == "从维内雷特跳到加兰特"


def test_watcher_on_missing_file_is_silent(tmp_path: Path) -> None:
    """文件不存在时不该抛异常，静默返回空。"""
    w = GameLogWatcher(tmp_path / "nope.txt", from_start=False)
    assert w.poll() == []


def test_missing_file_appearing_later_is_picked_up(tmp_path: Path) -> None:
    p = tmp_path / "later.txt"
    w = GameLogWatcher(p, from_start=False, flush_idle=0.5)
    assert w.poll() == []
    append(p, entry_line("00:00:01", "notify", "出现了"))
    touch_ago(p, 10.0)
    assert [e.text for e in w.poll()] == ["出现了"]


# ---------------------------------------------------------------- 聊天


CHAT_HEADER = (
    "\n\n        ---------------------------------------------------------------\n"
    "          Channel ID:      system_1_2\n"
    "          Channel Name:    TestChannel\n"
    "          Listener:        tester\n"
    "          Session started: 2026.01.01 00:00:00\n"
    "        ---------------------------------------------------------------\n\n"
)


def make_chatlog(tmp_path: Path, body: str = "") -> Path:
    p = tmp_path / "TestChannel_20260101_000000_999.txt"
    p.write_bytes(CHAT_HEADER.encode(CHATLOG_ENCODING))
    if body:
        append(p, body, encoding=CHATLOG_ENCODING)
    return p


def test_chatlog_header_is_parsed(tmp_path: Path) -> None:
    p = make_chatlog(tmp_path)
    cw = ChatLogWatcher(p, from_start=False)
    assert cw.channel_id == "system_1_2"
    assert cw.channel_name == "TestChannel"
    assert cw.listener == "tester"


def test_chatlog_leading_bom_is_stripped(tmp_path: Path) -> None:
    """实测每条消息行前都带一个 BOM —— 不剥掉就匹配不到行首的 `[`。"""
    p = make_chatlog(tmp_path)
    cw = ChatLogWatcher(p, from_start=False, flush_idle=0.5)
    append(
        p,
        "\ufeff[ 2026.01.01 00:00:01 ] EVE系统 > 欢迎\r\n"
        "\ufeff[ 2026.01.01 00:00:02 ] Alice > 你好\r\n",
        encoding=CHATLOG_ENCODING,
    )
    touch_ago(p, 10.0)
    msgs = cw.poll()
    assert len(msgs) == 2, msgs
    assert msgs[0].speaker == "EVE系统" and msgs[0].text == "欢迎"
    assert msgs[0].is_system
    assert msgs[1].speaker == "Alice" and msgs[1].text == "你好"
    assert msgs[1].channel_id == "system_1_2"


def test_chatlog_header_lines_are_ignored(tmp_path: Path) -> None:
    """表头那些不以 `[` 开头的行不该被当成消息。"""
    p = make_chatlog(tmp_path)
    cw = ChatLogWatcher(p, from_start=True, flush_idle=0.0)
    assert cw.poll() == []


def test_chatlog_message_carries_channel_identity(tmp_path: Path) -> None:
    p = make_chatlog(tmp_path)
    cw = ChatLogWatcher(p, from_start=False, flush_idle=0.5)
    append(p, "\ufeff[ 2026.01.01 00:00:05 ] Bob > hi\r\n", encoding=CHATLOG_ENCODING)
    touch_ago(p, 10.0)
    m = cw.poll()[0]
    assert m.channel_id == "system_1_2"
    assert m.channel_name == "TestChannel"
    assert m.timestamp.minute == 0 and m.timestamp.second == 5
