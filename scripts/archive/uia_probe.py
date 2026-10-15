"""UIA（UI Automation）探针 —— 读出窗口的控件树。

用法：
    uv run python scripts/uia_probe.py                # 列出顶层窗口
    uv run python scripts/uia_probe.py 记事本          # 按标题子串找到窗口并打印控件树
    uv run python scripts/uia_probe.py 记事本 --depth 6

输出写到 %TEMP%/uia_tree.txt（UTF-8），避免控制台编码问题。
"""

from __future__ import annotations

import sys
from pathlib import Path

import uiautomation as auto

OUT = Path(__import__("os").environ.get("TEMP", ".")) / "uia_tree.txt"

# 这些类型的控件通常是"可操作"的，也是自动化最关心的
ACTIONABLE = {
    "ButtonControl",
    "EditControl",
    "ListItemControl",
    "MenuItemControl",
    "HyperlinkControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "TabItemControl",
    "TreeItemControl",
    "SplitButtonControl",
    "TextControl",
}


def center(rect) -> tuple[int, int] | None:
    if rect is None:
        return None
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    return rect.left + w // 2, rect.top + h // 2


def dump(control, depth: int, max_depth: int, lines: list[str], counter: list[int]) -> None:
    if depth > max_depth or counter[0] > 400:
        return
    try:
        ct = control.ControlTypeName
        name = (control.Name or "").strip()
        c = center(control.BoundingRectangle)
    except Exception:  # noqa: BLE001
        return
    counter[0] += 1

    marker = "*" if ct in ACTIONABLE else " "
    coord = f"({c[0]:>5},{c[1]:>5})" if c else "(  ---,  ---)"
    label = name if len(name) <= 60 else name[:57] + "..."
    lines.append(f"{'  ' * depth}{marker}{ct:<22} {coord}  {label}")

    try:
        children = control.GetChildren()
    except Exception:  # noqa: BLE001
        return
    for ch in children:
        dump(ch, depth + 1, max_depth, lines, counter)


def list_windows() -> list[str]:
    lines = [f"{'句柄':<12} {'类名':<28} {'标题'}", "-" * 90]
    root = auto.GetRootControl()
    for w in root.GetChildren():
        try:
            if not w.Name and not w.ClassName:
                continue
            lines.append(f"0x{w.NativeWindowHandle:<10X} {w.ClassName[:27]:<28} {w.Name[:60]}")
        except Exception:  # noqa: BLE001
            continue
    return lines


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    max_depth = 5
    if "--depth" in sys.argv:
        max_depth = int(sys.argv[sys.argv.index("--depth") + 1])

    if not args:
        lines = ["=== 当前所有顶层窗口 ===", ""] + list_windows()
        OUT.write_text("\n".join(lines), encoding="utf-8")
        print(f"已写入 {OUT}")
        print(f"共 {len(lines) - 3} 个窗口")
        return 0

    key = args[0]
    win = auto.WindowControl(searchDepth=1, SubName=key)
    if not win.Exists(1.0):
        win = auto.PaneControl(searchDepth=1, SubName=key)
    if not win.Exists(1.0):
        print(f"没找到标题包含 {key!r} 的窗口")
        return 1

    lines = [
        f"=== 窗口: {win.Name} ===",
        f"    类名: {win.ClassName}   句柄: 0x{win.NativeWindowHandle:X}",
        f"    位置: {win.BoundingRectangle}",
        "",
        "  (* = 通常可操作的控件，坐标是该控件中心点)",
        "",
    ]
    counter = [0]
    dump(win, 0, max_depth, lines, counter)
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"已写入 {OUT}")
    print(f"共 {counter[0]} 个控件（深度上限 {max_depth}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
