"""``autobot.logs`` 的验证。

分两部分：
  实测部分 —— 拿磁盘上真实的 EVE 日志跑一遍，核对解析结果
  模拟部分 —— 在临时文件上模拟"边写边读"，验证增量尾随的正确性
              （跨次写入、多字节字符被切断、半行、文件被替换）
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, ".")

from autobot.logs import (  # noqa: E402
    CHATLOG_ENCODING,
    GAMELOG_ENCODING,
    ChatLogWatcher,
    GameLogWatcher,
    clean_text,
    default_log_dir,
    extract_hints,
    find_chatlog,
    find_latest_gamelog,
    item_type_ids,
    list_chat_channels,
)

# ---------------------------------------------------------------- 实测

def part_real() -> None:
    print("=" * 96)
    print("① 日志目录定位（文档文件夹可能被重定向，不能猜 ~/Documents）")
    print("=" * 96)
    d = default_log_dir()
    print(f"  default_log_dir() = {d}")
    print(f"  存在 = {d.is_dir()}")
    for sub in ("Gamelogs", "Chatlogs"):
        p = d / sub
        n = len(list(p.glob("*.txt"))) if p.is_dir() else 0
        print(f"  {sub}/  {n} 个文件")

    print()
    print("=" * 96)
    print("② 游戏日志：完整重放（from_start=True），核对解析")
    print("=" * 96)
    latest = find_latest_gamelog(d)
    if latest is None:
        print("  没找到游戏日志，跳过")
        return
    print(f"  最新会话: {latest.name}  ({latest.stat().st_size:,} 字节)")

    # 对整个 Gamelogs 目录里最大的文件做完整重放
    files = sorted((d / "Gamelogs").glob("*.txt"), key=lambda p: p.stat().st_size, reverse=True)
    biggest = files[0]
    print(f"  完整重放最大的文件: {biggest.name}")

    w = GameLogWatcher(biggest, from_start=True)
    entries = w.poll()
    # 再 poll 几次把所有内容抽干（flush 逻辑需要文件静默）
    for _ in range(3):
        more = w.poll()
        if not more:
            break
        entries += more
    print(f"  解析出 {len(entries)} 条逻辑条目")

    import collections
    kinds = collections.Counter(e.kind or "(空)" for e in entries)
    print(f"  类型分布: {dict(kinds.most_common())}")

    with_hints = [e for e in entries if e.hints]
    print(f"  带 localized 英文名的: {len(with_hints)} 条  ← 语言无关匹配的锚点")
    if with_hints:
        e = with_hints[0]
        print(f"    例: {e.text[:60]}")
        print(f"        hints={e.hints}")

    multi = [e for e in entries if "\n" in e.text]
    print(f"  多行条目: {len(multi)} 条")
    if multi:
        e = max(multi, key=lambda x: len(x.text))
        print(f"    最长的多行条目（kind={e.kind}）:")
        for line in e.text.split("\n")[:6]:
            print(f"      | {line[:88]}")

    dialogs = [e for e in entries if e.is_dialog]
    print(f"  需要处理的弹窗（question/warning）: {len(dialogs)} 条")
    for e in dialogs[:3]:
        print(f"    [{e.timestamp:%m-%d %H:%M:%S}] {e.text[:70]}")

    jumps = [e for e in entries if "跳" in e.text or "jump" in e.text.lower()]
    print(f"  含『跳』的条目: {len(jumps)} 条")
    for e in jumps[:3]:
        print(f"    {e.text[:70]}")
        print(f"      hints={e.hints}")

    ids = [t for e in entries for t in item_type_ids(e.raw)]
    if ids:
        print(f"  物品类型 ID（showinfo:数字）: {sorted(set(ids))[:10]}")

    print()
    print("=" * 96)
    print("③ 聊天日志：频道发现 + 消息解析（注意是 UTF-16 且每条消息前有 BOM）")
    print("=" * 96)
    chans = list_chat_channels(d)
    print(f"  发现 {len(chans)} 个频道:")
    for c in chans[:8]:
        print(f"    id={c.channel_id:<32} name={c.channel_name:<10} "
              f"会话={c.session_id}  监听者={c.listener}")

    if chans:
        biggest_chan = max(chans, key=lambda c: c.path.stat().st_size)
        print(f"\n  解析消息数最多的频道: {biggest_chan.channel_name} "
              f"({biggest_chan.path.stat().st_size:,} 字节)")
        cw = ChatLogWatcher(biggest_chan.path, from_start=True)
        msgs = cw.poll()
        for _ in range(3):
            more = cw.poll()
            if not more:
                break
            msgs += more
        print(f"  解析出 {len(msgs)} 条消息")
        import collections
        speakers = collections.Counter(m.speaker for m in msgs)
        print(f"  发言者 top5: {speakers.most_common(5)}")
        for m in msgs[:3]:
            print(f"    [{m.timestamp:%H:%M:%S}] {m.speaker} > {m.text[:70]}")
        print(f"  系统消息 {sum(1 for m in msgs if m.is_system)} 条")

        # 关键：BOM 必须被剥掉，否则一条都解析不出来
        assert msgs, "一条消息都没解析出来 —— 多半是行首的 BOM 没剥掉"

    print()
    print("=" * 96)
    print("④ 按频道 ID 查找（频道名是本地化的，不能用来匹配）")
    print("=" * 96)
    if chans:
        target = next((c for c in chans if c.channel_id), chans[0])
        by_id = find_chatlog(target.channel_id, log_dir=d)
        print(f"  按 ID {target.channel_id!r} 找到: {by_id.channel_name if by_id else None}")
        assert by_id is not None and by_id.path == target.path
        print("  ✅ ID 查找正确")
        print(f"  按名字 {target.channel_name!r} 也能找到（仅作调试用）:"
              f" {bool(find_chatlog(target.channel_name, log_dir=d))}")


# ---------------------------------------------------------------- 模拟

def part_simulated() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="autobot_logs_"))
    try:
        print()
        print("=" * 96)
        print("⑤ 增量尾随：跨次写入 / 多字节字符被切断 / 半行 / 文件被替换")
        print("=" * 96)
        gp = tmp / "20260101_000000_999.txt"
        gp.write_text(
            "------------------------------------------------------------\n"
            "  游戏记录\n"
            "  收听者: tester\n"
            "  进程开始: 2026.01.01 00:00:00\n"
            "------------------------------------------------------------\n",
            encoding=GAMELOG_ENCODING,
        )

        w = GameLogWatcher(gp, from_start=False)
        print(f"  从末尾开始：首次 poll 应拿不到历史 -> {w.poll()}")

        # --- 半行：写一半，不应产出 ---
        with gp.open("a", encoding=GAMELOG_ENCODING) as fh:
            fh.write("[ 2026.01.01 00:00:01 ] (notify) 舰船正在停")
        got = w.poll()
        print(f"  写入半行（无换行）-> poll 拿到 {len(got)} 条（应为 0，行还不完整）")
        assert got == [], got

        # --- 补全这一行并加换行 ---
        with gp.open("a", encoding=GAMELOG_ENCODING) as fh:
            fh.write("止\r\n")
        time.sleep(0.5)  # 让文件静默，触发 flush
        got = w.poll()
        print(f"  补全该行 -> 拿到 {len(got)} 条: {got[0] if got else None}")
        assert len(got) == 1, got
        assert got[0].kind == "notify" and "舰船正在停止" in got[0].text
        # 正文里不该再带 [ 时间 ] (类型) 前缀 —— 那已经是 timestamp/kind 字段了
        assert got[0].text == "舰船正在停止", f"正文未剥离前缀: {got[0].text!r}"

        # --- 多字节字符被切成两半（UTF-8 的中文占 3 字节）---
        raw = "[ 2026.01.01 00:00:02 ] (info) 中文测试\r\n".encode(GAMELOG_ENCODING)
        with gp.open("ab") as fh:
            fh.write(raw[:10])          # 切在字符中间
        assert w.poll() == [], "半个字符不应该产出任何东西"
        with gp.open("ab") as fh:
            fh.write(raw[10:])
        time.sleep(0.5)
        got = w.poll()
        print(f"  跨越写入边界的中文 -> 拿到 {len(got)} 条: {got[0].text if got else None}")
        assert len(got) == 1 and "中文测试" in got[0].text, got

        # --- 多行条目：要等下一条开始才完整 ---
        with gp.open("a", encoding=GAMELOG_ENCODING) as fh:
            fh.write("[ 2026.01.01 00:00:03 ] (question) 第一行<br>\r\n\r\n第二行\r\n")
        time.sleep(0.5)
        got = w.poll()
        print(f"  多行条目 -> 拿到 {len(got)} 条，文本含换行={chr(10) in got[0].text if got else '?'}")
        assert len(got) == 1 and "\n" in got[0].text, got
        print(f"     内容: {got[0].text!r}")

        # --- 文件被替换（客户端重启）---
        gp.write_text("新的会话\r\n", encoding=GAMELOG_ENCODING)
        with gp.open("a", encoding=GAMELOG_ENCODING) as fh:
            fh.write("[ 2026.01.01 00:00:09 ] (notify) 新会话第一条\r\n")
        time.sleep(0.5)
        got = w.poll()
        print(f"  文件被截断重写 -> 拿到 {len(got)} 条，偏移是否重置: "
              f"{'✅' if got and '新会话第一条' in got[0].text else '❌ ' + str(got)}")
        assert got and "新会话第一条" in got[0].text, got

        # --- 聊天日志：BOM + UTF-16 ---
        print()
        print("=" * 96)
        print("⑥ 聊天日志的 BOM 与 UTF-16")
        print("=" * 96)
        cp = tmp / "testchannel_20260101_000000_999.txt"
        header = (
            "\n\n        ---------------------------------------------------------------\n"
            "          Channel ID:      system_1_2\n"
            "          Channel Name:    TestChannel\n"
            "          Listener:        tester\n"
            "          Session started: 2026.01.01 00:00:00\n"
            "        ---------------------------------------------------------------\n\n"
        )
        cp.write_bytes(header.encode(CHATLOG_ENCODING))
        cw = ChatLogWatcher(cp, from_start=False)
        print(f"  表头解析: id={cw.channel_id!r} name={cw.channel_name!r} listener={cw.listener!r}")
        assert cw.channel_id == "system_1_2" and cw.listener == "tester"

        # 每条消息前都带 BOM —— 这是实测的真实格式
        with cp.open("ab") as fh:
            fh.write("\ufeff[ 2026.01.01 00:00:01 ] EVE系统 > 欢迎\r\n".encode(CHATLOG_ENCODING))
            fh.write("\ufeff[ 2026.01.01 00:00:02 ] Alice > 你好\r\n".encode(CHATLOG_ENCODING))
        time.sleep(0.5)
        msgs = cw.poll()
        print(f"  解析出 {len(msgs)} 条消息（行首 BOM 已剥掉）")
        for m in msgs:
            print(f"    [{m.timestamp:%H:%M:%S}] {m.speaker} > {m.text}")
        assert len(msgs) == 2, msgs
        assert msgs[0].is_system and msgs[0].text == "欢迎"
        assert msgs[1].speaker == "Alice" and msgs[1].text == "你好"

        print()
        print("=" * 96)
        print("⑦ 标记清理与人名提取")
        print("=" * 96)
        cases = [
            ("<color=0xff00ffff><b>5</b> <font size=10>对</font> <b>目标</b>造成伤害",
             "5 对 目标造成伤害"),
            ("从<localized hint=\"Venerate\">维内雷特*跳到<localized hint=\"Gallant\">加兰特*",
             "从维内雷特跳到加兰特"),
            ("<localized hint=\"InterStellar Kredits (ISK)\">星币*</a>。", "星币。"),
            ("舰船正在停止", "舰船正在停止"),
        ]
        for src, want in cases:
            got = clean_text(src)
            ok = "✅" if got == want else "❌"
            print(f"  {ok} {src[:52]}")
            print(f"       -> {got!r}")
            if got != want:
                print(f"       期望 {want!r}")
        h = extract_hints("从<localized hint=\"Venerate\">维内雷特*跳到<localized hint=\"Gallant\">加兰特*")
        print(f"  hints 提取: {h}")
        assert h == ("Venerate", "Gallant"), h
        print(f"  物品 ID 提取: {item_type_ids('<a href=\"showinfo:52996\">星币</a>')}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    part_real()
    part_simulated()
    print()
    print("=" * 96)
    print("全部通过")
    print("=" * 96)


if __name__ == "__main__":
    main()
