"""抢焦点**不许再按 Alt** ✓（2026-10-20 用户："跃迁的时候又按了 alt 键" ✗）

老代码最后一步是"亮一下 ALT"（``keybd_event(VK_MENU)`` 按下再弹起 ✓）——
两个毛病：
    * ALT 会弹游戏/系统的菜单 ✗（用户直接看见了 ✗）
    * 它是 **OS 层**按键（不走 HID ✗）—— 万一在"按下"和"弹起"之间出事 ✗，
      ``release_all()``（只发 HID ✓）**松不掉它** ✗（"alt 卡住"就是这么来的 ✓）
现在换 ``SwitchToThisWindow`` ✓（任务栏那种切换 ✓ 一个键都不碰 ✓）。
"""

from __future__ import annotations

import ast
from pathlib import Path

from autobot.window import release_os_modifiers

SRC = Path(__file__).resolve().parents[1] / "src" / "autobot" / "window.py"


def _code_only(text: str) -> str:
    """去掉所有 docstring ✓（注释里会提到"以前按过 ALT" ✓ 别把注释当代码 ✗）"""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef,
                             ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc:
                text = text.replace(doc, "")
    return text


def test_focus_never_presses_alt():
    """回归闸：抢焦点那段**不许出现 keybd_event 按下 ALT** ✓"""
    code = _code_only(SRC.read_text(encoding="utf-8"))
    assert "keybd_event(0x12" not in code
    assert "SwitchToThisWindow" in code          # 换的那个方法在 ✓


def test_release_os_modifiers_does_not_raise():
    """只发 KEYUP ✓ —— 按错了也没有副作用 ✓，但绝不许抛 ✗"""
    release_os_modifiers()
    release_os_modifiers()                       # 幂等 ✓
