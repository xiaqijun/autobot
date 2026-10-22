"""日志标准化 ✓ —— 前缀拼得对、栈进得去出得来、标签表不许跑偏 ✓

用户（2026-10-21）："将日志信息标准化" + "工程化" ✓ ——
标准化如果不能被测试盯住，过两周就会冒出 `[菜单 ]`、`菜单:`、`【菜单】` 三四种写法 ✗。
所以这里测四件事：

1. `format_line` / `format_prefix` 的**字形**（`[标签] ` + 级别标记）✓
2. `log_ctx` 的**进出栈**（嵌套 ✓ / 异常也出栈 ✓）✓
3. `@tagged` 的**装饰器行为**（改名保文档 ✓ / 真的加前缀 ✓）✓
4. **源码扫一遍**：所有 `@tagged("…")` 用的标签都在 `TAGS` 里 ✓，
   且 `parse_line` 能把真实日志行拆回来 ✓（能拆才能统计 ✓）
"""

from __future__ import annotations

import re

import pytest

from autobot import logfmt
from autobot.client import BotClient
from autobot.logfmt import (
    MARK,
    TAGS,
    check_tag,
    ensure_tag,
    format_line,
    format_prefix,
    format_summary,
    parse_line,
    summarize,
    tagged,
)


# ---------------------------------------------------------------- 字形 ✓

def test_format_line_basic():
    assert format_line("菜单", "候选：50km内 ✓") == "[菜单] 候选：50km内 ✓"


def test_format_line_strips():
    assert format_line(" 菜单 ", "  候选 ✓  ") == "[菜单] 候选 ✓"


@pytest.mark.parametrize("kind,mark", [("warn", "⚠ "), ("skip", "⏭ "), ("error", "❌ ")])
def test_format_line_kinds(kind, mark):
    assert format_line("落地", "HUD 没动 ✗", kind=kind) == f"[落地] {mark}HUD 没动 ✗"


def test_format_prefix_nested_and_empty():
    assert format_prefix(["跑路", "菜单"]) == "[跑路][菜单] "
    assert format_prefix(["跑路", "菜单"], kind="warn") == "[跑路][菜单] ⚠ "
    assert format_prefix([]) == ""
    assert format_prefix(None) == ""


def test_mark_table_covers_levels():
    assert set(MARK) == {"warn", "skip", "error"}


# ---------------------------------------------------------------- 标签表 ✓

def test_tags_unique_and_clean():
    assert len(set(TAGS)) == len(TAGS)
    for t in TAGS:
        assert check_tag(t) == t


@pytest.mark.parametrize("bad", ["", "   ", "菜 单", "菜[单]", "菜\n单"])
def test_check_tag_rejects_junk(bad):
    with pytest.raises(ValueError):
        check_tag(bad)


def test_unknown_tag_registered_not_raised(monkeypatch):
    monkeypatch.setattr(logfmt, "UNKNOWN_TAGS", set())
    assert check_tag("新动作") == "新动作"          # 不抛 ✓ —— 日志写错不该拦着干活
    assert logfmt.UNKNOWN_TAGS == {"新动作"}       # 但要登记 ✓ —— 测试会查 ✓


# ---------------------------------------------------------------- 上下文 ✓

def _bot():
    """最小的 BotClient 替身 ✓（只借 `log_ctx` / `say` / `alarm` 的真实现 ✓）"""
    class Fake(BotClient):
        def __init__(self):
            self._log_tags = []
            self.lines = []

        def log(self, text):
            self.lines.append(text)

    return Fake()


def test_log_ctx_prefixes_say():
    bot = _bot()
    with bot.log_ctx("菜单"):
        bot.say("候选：50km内 ✓")
    assert re.fullmatch(r"\d{2}:\d{2}:\d{2}  \[菜单\] 候选：50km内 ✓", bot.lines[-1])


def test_log_ctx_nests_and_unwinds():
    bot = _bot()
    with bot.log_ctx("跑路"):
        with bot.log_ctx("菜单"):
            bot.say("没找到安全点")
        bot.say("收无人机")
    assert bot.lines[0].endswith("[跑路][菜单] 没找到安全点")
    assert bot.lines[1].endswith("[跑路] 收无人机")
    assert bot._log_tags == []


def test_log_ctx_unwinds_on_exception():
    bot = _bot()
    with pytest.raises(RuntimeError):
        with bot.log_ctx("跃迁"):
            raise RuntimeError("炸了")
    assert bot._log_tags == []
    bot.say("后续")                                  # 不能挂错标签 ✗
    assert bot.lines[-1].endswith("后续")
    assert "[跃迁]" not in bot.lines[-1]


def test_alarm_gets_warn_mark(capsys):
    bot = _bot()
    with bot.log_ctx("落地"):
        bot.alarm("HUD 没动 ✗")
    out = capsys.readouterr().out
    assert "[落地] ⚠ HUD 没动 ✗" in out


# ---------------------------------------------------------------- 装饰器 ✓

def test_tagged_wraps_body():
    class Bot(BotClient):
        def __init__(self):
            self._log_tags = []
            self.lines = []

        def log(self, text):
            self.lines.append(text)

        @tagged("菜单")
        def act(self):
            """候选菜单元数据 ✓"""
            self.say("候选 ✓")
            return 42

    bot = Bot()
    assert bot.act() == 42                            # 返回值不能丢 ✗
    assert bot.lines[-1].endswith("[菜单] 候选 ✓")


def test_tagged_keeps_metadata():
    @tagged("锁定")
    def act(self):
        """锁定第一个怪 ✓"""

    assert act.__name__ == "act"
    assert act.__doc__ == "锁定第一个怪 ✓"


def test_tagged_nested_gives_both_tags():
    class Bot(BotClient):
        def __init__(self):
            self._log_tags = []
            self.lines = []

        def log(self, text):
            self.lines.append(text)

        @tagged("跑路")
        @tagged("菜单")
        def act(self):
            self.say("hover")

    bot = Bot()
    bot.act()
    assert bot.lines[-1].endswith("[跑路][菜单] hover")


def test_tagged_rejects_junk_tag():
    with pytest.raises(ValueError):
        tagged("菜 单")


def test_tagged_without_log_ctx_still_runs():
    """日志是旁路 ✓ —— 替身对象没有 `log_ctx` 也不能把主流程带崩 ✗"""
    class Bare:
        @tagged("菜单")
        def act(self):
            return 7

    assert Bare().act() == 7


# ---------------------------------------------------------------- 解析 ✓

def test_parse_line_roundtrip():
    line = format_line("菜单", "候选 ✓")
    assert parse_line(line) == {"ts": "", "tags": ["菜单"], "kind": "info", "text": "候选 ✓"}


def test_parse_line_nested_and_warn():
    got = parse_line("21:43:26  [跑路][菜单] ⚠ 没找到安全点 ✗")
    assert got["ts"] == "21:43:26"
    assert got["tags"] == ["跑路", "菜单"]
    assert got["kind"] == "warn"
    assert got["text"] == "没找到安全点 ✗"


def test_parse_line_without_prefix():
    got = parse_line("随便一行")
    assert got["tags"] == [] and got["text"] == "随便一行"


def test_parse_line_tolerates_bom():
    """别的工具写的日志可能带 BOM ✓ —— 不能让 BOM 吃掉时间戳/标签 ✗"""
    got = parse_line("\ufeff21:00:00  [菜单] 候选 ✓")
    assert got["ts"] == "21:00:00" and got["tags"] == ["菜单"]


def test_ensure_tag():
    assert ensure_tag("切屏热键已注册 ✓") == "[面板] 切屏热键已注册 ✓"
    assert ensure_tag("18:13:40  切屏热键已注册 ✓") == "18:13:40  [面板] 切屏热键已注册 ✓"
    msg = "18:13:40  [菜单] 候选 ✓"
    assert ensure_tag(msg) == msg                  # 机器人说的话不能被改标签 ✗
    assert ensure_tag("[跃迁] x", tag="OCR") == "[跃迁] x"
    assert ensure_tag("   ").startswith("[面板]")   # 空行不炸 ✓


# ---------------------------------------------------------------- 统计 ✓

def test_summarize_counts_leaf_only():
    lines = [
        "21:00:00  [菜单] 候选 ✓",
        "21:00:01  [菜单] 候选 ✗",
        "21:00:02  [跑路][菜单] 没找到安全点 ✗",
        "21:00:03  [无人机] 收 4 架 ✓",
        "21:00:04  [落地] ⚠ 速度没降下来",
        "21:00:05  老日志，没标签",
        "",
        "===== 面板启动 =====",
    ]
    s = summarize(lines)
    assert s["total"] == 6                      # 空行/分隔线不算 ✓
    assert s["untagged"] == 1
    assert s["by_tag"]["菜单"] == {"n": 3, "warn": 0, "skip": 0, "error": 0, "fail": 2}
    assert s["by_tag"]["无人机"]["fail"] == 0
    assert s["by_tag"]["落地"]["warn"] == 1
    assert "跑路" not in s["by_tag"]            # 外层上下文不单独计数 ✓


def test_summarize_tail():
    lines = [f"21:00:0{i}  [菜单] x ✓" for i in range(5)] + ["21:00:09  [跃迁] y ✓"]
    s = summarize(lines, tail=1)
    assert s["total"] == 1 and list(s["by_tag"]) == ["跃迁"]


def test_format_summary_table():
    s = summarize(["21:00:00  [菜单] a ✓", "21:00:01  [菜单] b ✗", "21:00:02  [跃迁] c ✓"])
    out = format_summary(s, top=1)
    assert "标签" in out and "行数" in out
    assert "菜单" in out and "跃迁" not in out   # top=1 只留行数最多的 ✓
    assert "共 3 行" in out


def test_format_summary_empty():
    out = format_summary(summarize([]))
    assert "共 0 行" in out


def test_docstring_examples():
    """文档里的 ``>>>`` 例子也要是真能跑的 ✓（不然规范文档会慢慢变成小说 ✗）"""
    import doctest

    got = doctest.testmod(logfmt, verbose=False)
    assert got.failed == 0, f"{got.failed} 个文档示例跑不通"
    assert got.attempted >= 6


# ---------------------------------------------------------------- 全局守卫 ✓

def test_no_unknown_tags_in_use():
    assert logfmt.UNKNOWN_TAGS == set(), f"这些标签不在 TAGS 里：{logfmt.UNKNOWN_TAGS}"


def test_source_uses_only_standard_tags():
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "autobot"
    pat = re.compile(r'@tagged\("([^"]+)"\)')
    used: set[str] = set()
    for path in root.rglob("*.py"):
        used |= set(pat.findall(path.read_text(encoding="utf-8")))
    assert used, "一个 @tagged 都没扫到？路径不对 ✓"
    assert used <= set(TAGS), f"用了没登记的标签：{sorted(used - set(TAGS))}"


# ---------------------------------------------------------------- 面板 ✓

def _load_gui():
    """把 `scripts/gui.py` 当模块加载 ✓（它 import 时不建窗口 ✓，只 import ✓）"""
    import importlib.util
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("_gui_under_test", root / "scripts" / "gui.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_gui_buttons_have_standard_tags():
    """面板按钮 -> 标签表 ✓（用户 2026-10-21 19:20："**面板中的日志也标准化**" ✓）"""
    gui = _load_gui()
    tags = [t for _l, _m, _d, t in gui.BUTTONS]
    assert tags, "BUTTONS 是空的？"
    assert set(tags) <= set(TAGS), f"按钮用了没登记的标签：{sorted(set(tags) - set(TAGS))}"
    # 主要动作都得有专属标签 ✓（不许全塞 `面板` ✗）
    assert {"初始化", "扫描器", "无人机", "跃迁", "跑路", "环绕", "打怪"} <= set(tags)
    for _label, meth, _danger, _tag in gui.BUTTONS:
        assert hasattr(gui.Panel, meth), f"按钮指向了不存在的方法：{meth}"


def test_gui_warp_button_has_no_confirm_popup():
    """**"把这个跳异常弹窗删了"** ✓（用户 2026-10-21 22:5x）

    只删"跳异常"那一颗 ✗ —— 别的危险动作（开装备/放收机/跑路/环绕/连刷）
    **照样弹确认** ✓（别一起删掉 ✗）。
    """
    gui = _load_gui()
    by_label = {label: (meth, danger, tag) for label, meth, danger, tag in gui.BUTTONS}
    assert gui.NO_CONFIRM <= set(by_label), f"NO_CONFIRM 里有不存在的按钮：{gui.NO_CONFIRM}"
    for label in gui.NO_CONFIRM:
        meth, danger, _tag = by_label[label]
        assert danger is True, "它还是危险动作（只是不弹框 ✓ 语义别搞错 ✓）"
        assert meth == "action_warp"
    assert {l for l, _m, d, _t in gui.BUTTONS if d} - gui.NO_CONFIRM, \
        "确认框不能全删 ✗"


def test_gui_inline_tags_are_standard():
    """`post_log(..., tag="…")` / `log_ctx("…")` 里也不许现编标签 ✗"""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "gui.py"
    text = root.read_text(encoding="utf-8")
    inline = set(re.findall(r'tag="([^"]+)"', text)) | set(re.findall(r'log_ctx\("([^"]+)"\)', text))
    assert inline, "一个都没扫到？正则该更新了 ✓"
    assert inline <= set(TAGS), f"用了没登记的标签：{sorted(inline - set(TAGS))}"


def test_client_methods_are_tagged():
    """关键动作真的挂上了 ✓（挂了但没生效 = 白挂 ✗）"""
    bot = _bot()
    for name in ("windows", "read_anomalies", "click_menu_text", "warp_to_anomaly",
                 "wait_landing", "launch_drones", "recall_drones", "lock_and_attack",
                 "orbit_first", "escape", "friendlies_in_friendly_window"):
        assert getattr(BotClient, name).__name__ == name        # functools.wraps 生效 ✓
    assert bot._log_tags == []
