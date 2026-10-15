"""列出正在运行的 EVE **游戏客户端**及其窗口。

窗口相关的逻辑全部来自 ``autobot.window``，本脚本只负责把进程信息和窗口信息
拼成一张便于核对的表。进程部分需要 PowerShell（拿命令行），窗口部分用 ctypes。

为什么需要这个脚本
------------------
EVE 的进程结构很容易看错：

    eve-online.exe   <- 启动器，是个 **Electron 应用**
      ├── --type=renderer                  Electron 渲染进程
      ├── --type=gpu-process               Electron GPU 进程
      ├── --type=utility (audio/network)   Electron 服务进程
      └── --type=crashpad-handler          崩溃处理
    exefile.exe      <- **真正的游戏本体**，窗口类 trinityWindow
      └── eve_crashmon.exe                 崩溃监视器

所以"7 个 eve-online 进程"其实是 **1 个启动器 + 6 个 Electron 子进程**。
**识别客户端必须用窗口类名 ``trinityWindow``，不能用进程名** ——
按进程名过滤会把启动器当成客户端。

窗口标题形如 ``EVE - <角色名>``，可用来区分哪个客户端登录了谁。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys

sys.path.insert(0, ".")

from autobot.window import (  # noqa: E402
    TRINITY_CLASS,
    dpi_awareness,
    ensure_dpi_awareness,
    find_eve_clients,
    find_occluders,
)

CLIENT_EXE = "exefile.exe"
LAUNCHER_EXE = "eve-online.exe"
CRASHMON_EXE = "eve_crashmon.exe"

PS_PROCESSES = r"""
Get-CimInstance Win32_Process |
    Where-Object { $_.Name -match 'eve|exefile|crashmon|trinity' } |
    Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,
                  ThreadCount,WorkingSetSize |
    ConvertTo-Json -Depth 3 -Compress
"""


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


def classify(p: dict) -> tuple[str, str]:
    """按可执行文件 + Electron 的 ``--type`` 标记判定进程角色。"""
    name = (p.get("Name") or "").lower()
    cmd = p.get("CommandLine") or ""

    if name == CLIENT_EXE:
        return "游戏本体", "* 真正的客户端，窗口类 trinityWindow"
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


def main() -> None:
    print("=" * 104)
    print("进程角色")
    print("=" * 104)

    procs = ps_json(PS_PROCESSES)
    if not procs:
        print("\n没有 Eve 相关进程在运行。")
        return
    procs.sort(key=lambda p: p.get("ProcessId") or 0)

    print(f"\n{'PID':>7} {'PPID':>7}  {'名称':<20} {'角色':<14} {'内存MB':>8}  说明")
    print("-" * 104)
    for p in procs:
        role, note = classify(p)
        ws = (p.get("WorkingSetSize") or 0) / 1048576
        print(f"{p['ProcessId']:>7} {p.get('ParentProcessId') or 0:>7}  "
              f"{(p.get('Name') or '?')[:20]:<20} {role:<14} {ws:>8.1f}  {note}")

    # ---- 游戏客户端（窗口逻辑来自 autobot.window）----
    ensure_dpi_awareness()
    clients = find_eve_clients()

    print(f"\n{'=' * 104}")
    print(f"游戏客户端（窗口类 {TRINITY_CLASS}）: {len(clients)} 个")
    print(f"DPI 感知: {dpi_awareness()}")
    print("=" * 104)

    if not clients:
        print("\n  当前没有游戏客户端在运行（只有启动器开着）。")
        print("  启动器进程数看起来很多，但那只是 Electron 的多进程架构。")
        return

    print(f"\n{'HWND':>12} {'PIC':>4} {'状态':<8} {'画面矩形':<22} {'角色名':<18} 说明")
    print("-" * 104)
    for c in clients:
        g = c.geometry
        state = "最小化" if c.minimized else ("可见" if c.visible else "隐藏")
        pic = "[图]" if c.capturable else "<X>"
        note = "" if c.capturable else "<- 最小化，抓不到画面"
        if not g.frame_from_dwm:
            note = "<- 警告：DWM 查询失败，坐标可能对不齐"
        print(f"  0x{c.hwnd:08X} {pic:>4} {state:<8} "
              f"{f'({g.x},{g.y}) {g.width}x{g.height}':<22} "
              f"{c.character[:18]:<18} {note}")

    # ---- 坐标换算示例：这是最容易出错的地方 ----
    c0 = clients[0]
    print(f"\n  坐标换算（以 0x{c0.hwnd:08X} 为例）：")
    print(f"    画面原点           = ({c0.geometry.x}, {c0.geometry.y})   "
          f"（来自 DWM 扩展边框，与抓屏画面逐像素对齐）")
    print(f"    画面 (0,0)      -> 屏幕 {c0.to_screen(0, 0)}")
    print(f"    画面 (960,520)  -> 屏幕 {c0.to_screen(960, 520)}")

    # ---- 遮挡来源 ----
    occ = find_occluders(c0.hwnd)
    print(f"\n{'=' * 104}")
    print(f"盖在 0x{c0.hwnd:08X} 上面的可见窗口: {len(occ)} 个")
    print("=" * 104)
    if not occ:
        print("  没有（游戏在最前面）。")
    else:
        print(f"\n  {'类名':<28} {'重叠':>7}  {'尺寸':<18} 标题")
        print("  " + "-" * 96)
        for o in occ[:10]:
            g = o["geometry"]
            print(f"  {o['class'][:28]:<28} {o['overlap_ratio']*100:>6.1f}%  "
                  f"{f'{g.width}x{g.height}':<18} {o['title'][:30]}")
        print("\n  注：本项目用 WGC 抓窗口自身，**被遮挡照样抓得到**（已实测）。")
        print("      这里只是为了知道\"谁在最前面\"，以及排查意外的全屏窗口。")


if __name__ == "__main__":
    main()
