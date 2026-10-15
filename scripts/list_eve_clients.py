"""列出正在运行的 EVE **游戏客户端**及其窗口。

为什么需要这个脚本
------------------
EVE 的进程结构很容易看错：

    eve-online.exe   <- 启动器，是个 **Electron 应用**（C:\\Users\\<用户>\\AppData\\Local\\eve-online\\app-x.y.z\\）
      ├── --type=renderer                  Electron 渲染进程
      ├── --type=gpu-process               Electron GPU 进程
      ├── --type=utility (audio/network)   Electron 服务进程
      └── --type=crashpad-handler          崩溃处理
    exefile.exe      <- **真正的游戏本体**（E:\\EVE\\<服务器>\\bin64\\）
      └── eve_crashmon.exe                 崩溃监视器

所以"7 个 eve-online 进程"其实是 **1 个启动器 + 6 个 Electron 子进程**，
其中只有启动器主进程有窗口（"EVE启动器"，Chromium 的 Chrome_WidgetWin_1）。

**真正的游戏客户端是 ``exefile.exe``，它的窗口类名是 ``trinityWindow``。**
多开时会有 N 个 ``exefile.exe``，每个一个 ``trinityWindow``。

识别客户端一定要**按窗口类名**，不能按进程名 —— 按进程名会把启动器抓进来。

窗口标题形如 ``EVE - <角色名>``，可以用来区分哪个客户端登录了谁。
"""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

user32.EnumWindows.argtypes = [
    ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM
]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]

CLIENT_EXE = "exefile.exe"
LAUNCHER_EXE = "eve-online.exe"
CRASHMON_EXE = "eve_crashmon.exe"
TRINITY_CLASS = "trinityWindow"


def run_ps(script: str, timeout: int = 120) -> str:
    """跑 PowerShell。PS 5.1 默认按 GBK 读脚本，故显式设 UTF-8 输出。"""
    full = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8\n" + script
    p = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", full],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    return p.stdout or ""


def ps_json(script: str) -> list[dict]:
    out = run_ps(script).strip()
    if not out:
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return []
    return [data] if isinstance(data, dict) else data


PS_PROCESSES = r"""
Get-CimInstance Win32_Process |
    Where-Object { $_.Name -match 'eve|exefile|crashmon|trinity' } |
    Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,ThreadCount,WorkingSetSize |
    ConvertTo-Json -Depth 3 -Compress
"""


def classify(p: dict) -> tuple[str, str]:
    """按可执行文件 + Electron 的 ``--type`` 标记判定进程角色。"""
    name = (p.get("Name") or "").lower()
    cmd = p.get("CommandLine") or ""

    if name == CLIENT_EXE:
        return "游戏本体", "★ 真正的客户端，窗口类是 trinityWindow"
    if name == CRASHMON_EXE:
        return "崩溃监视", "游戏本体的子进程，无窗口，忽略"
    if name == LAUNCHER_EXE:
        m = re.search(r"--type=([\w-]+)", cmd)
        if not m:
            return "启动器主进程", "Electron 主进程，持有\"EVE启动器\"窗口"
        kind = m.group(1)
        sub = re.search(r"--utility-sub-type=([\w.]+)", cmd)
        if kind == "utility" and sub:
            kind = f"utility/{sub.group(1).split('.')[0]}"
        return "启动器辅助", f"Electron {kind}"
    return "其他", ""


def enum_windows() -> list[dict]:
    """枚举当前桌面所有顶层窗口（包含隐藏窗口）。"""
    out: list[dict] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd: int, _lp: int) -> bool:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title, 512)
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        out.append({
            "hwnd": int(hwnd), "pid": pid.value,
            "class": cls.value, "title": title.value,
            "visible": bool(user32.IsWindowVisible(hwnd)),
            "iconic": bool(user32.IsIconic(hwnd)),
            "rect": (r.left, r.top, r.right - r.left, r.bottom - r.top),
        })
        return True

    user32.EnumWindows(cb, 0)
    return out


def main() -> None:
    procs = ps_json(PS_PROCESSES)
    if not procs:
        print("没有 Eve 相关进程在运行。")
        return
    procs.sort(key=lambda p: p.get("ProcessId") or 0)
    by_pid = {p["ProcessId"]: p for p in procs}
    wins = enum_windows()
    wins_by_pid: dict[int, list[dict]] = {}
    for w in wins:
        wins_by_pid.setdefault(w["pid"], []).append(w)

    print("=" * 104)
    print("进程角色")
    print("=" * 104)
    print(f"\n{'PID':>7} {'PPID':>7}  {'名称':<20} {'角色':<14} {'窗口':>5} {'内存MB':>8}  说明")
    print("-" * 104)
    for p in procs:
        pid = p["ProcessId"]
        role, note = classify(p)
        n = len(wins_by_pid.get(pid, []))
        ws = (p.get("WorkingSetSize") or 0) / 1048576
        print(f"{pid:>7} {p.get('ParentProcessId') or 0:>7}  {(p.get('Name') or '?')[:20]:<20} "
              f"{role:<14} {n:>5} {ws:>8.1f}  {note}")

    # ---- 游戏客户端 ----
    clients = [p for p in procs if (p.get("Name") or "").lower() == CLIENT_EXE]
    print(f"\n{'=' * 104}")
    print(f"游戏客户端（exefile.exe）: {len(clients)} 个")
    print("=" * 104)
    if not clients:
        print("\n  当前没有游戏客户端在运行（只有启动器开着）。")
        print("  启动器进程数看起来很多，但那只是 Electron 的多进程架构。")
        return

    print(f"\n{'HWND':>12} {'PID':>7}  {'状态':<10} {'尺寸':<16} {'角色名':<20} 备注")
    print("-" * 104)
    for p in clients:
        pid = p["ProcessId"]
        mine = wins_by_pid.get(pid, [])
        trin = [w for w in mine if w["class"] == TRINITY_CLASS]
        if not trin:
            others = ", ".join(sorted({w["class"] for w in mine})) or "无顶层窗口"
            print(f"{'-':>12} {pid:>7}  {'无游戏窗口':<10} {'':<16} {'':<20} 该进程的窗口: {others}")
            continue
        for w in trin:
            x, y, cw, ch = w["rect"]
            state = "最小化" if w["iconic"] else ("可见" if w["visible"] else "隐藏")
            m = re.match(r"EVE\s*-\s*(.+?)\s*$", w["title"])
            char = m.group(1) if m else ""
            note = "" if state == "可见" else "← 抓不到画面"
            print(f"  0x{w['hwnd']:08X} {pid:>7}  {state:<10} {f'{cw}x{ch}@{x},{y}':<16} "
                  f"{char[:20]:<20} {note}")

    # ---- 遮挡来源 ----
    launcher_wins = [
        w for w in wins
        if w["visible"] and (by_pid.get(w["pid"], {}).get("Name") or "").lower() == LAUNCHER_EXE
    ]
    if launcher_wins:
        print(f"\n{'=' * 104}")
        print("可能遮挡游戏窗口的启动器窗口")
        print("=" * 104)
        for w in launcher_wins:
            x, y, cw, ch = w["rect"]
            print(f"  0x{w['hwnd']:08X}  {w['class']}  {cw}x{ch}@{x},{y}  \"{w['title']}\"")
        print("\n  启动器盖在游戏上时，DXGI/桌面复制只能拿到启动器 —— 这正是要用 WGC 的原因。")

    print(f"\n{'=' * 104}")
    print("要点")
    print("=" * 104)
    print("  * 按进程名过滤会把启动器当成客户端；必须按窗口类名 trinityWindow 识别。")
    print("  * 多开时会有 N 个 exefile.exe，每个一个 trinityWindow，标题里的角色名可区分。")
    print("  * Electron 辅助进程没有游戏窗口是正常的，不是僵尸进程。")


if __name__ == "__main__":
    main()
