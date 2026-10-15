"""确定 zbl 的 window_handle 参数格式（每种格式独立子进程，避免崩溃连锁）。"""

from __future__ import annotations

import subprocess
import sys
import textwrap

HWND = 0x3C0882

TEMPLATE = textwrap.dedent(
    """
    import sys
    from zbl import Capture
    h = int(sys.argv[1], 0)
    try:
        cap = Capture(window_handle=h, use_staging_texture=True)
        img = cap.try_grab()
        if img is None:
            print("OK-但暂无帧")
        else:
            print(f"OK shape={img.shape} mean={img[:,:,:3].mean():.1f}")
    except Exception as e:
        print("ERROR", repr(e)[:160])
    """
)

CANDIDATES = [
    ("int（十进制）", str(HWND)),
    ("int（0x十六进制）", hex(HWND)),
    ("str（十进制）", str(HWND), False),
    ("str（0x十六进制）", hex(HWND), False),
]


def main() -> None:
    print(f"目标句柄 = 0x{HWND:X} = {HWND}\n")
    print(f"{'格式说明':<20} {'传入值':<22} 结果")
    print("-" * 96)
    for item in CANDIDATES:
        label, val = item[0], item[1]
        arg = val if len(item) < 3 else val
        # 对 str 的用例，包一层让子进程按字符串传
        code = TEMPLATE if len(item) < 3 else TEMPLATE.replace(
            "h = int(sys.argv[1], 0)", "h = sys.argv[1]"
        )
        try:
            p = subprocess.run(
                [sys.executable, "-c", code, arg],
                capture_output=True,
                text=True,
                timeout=25,
            )
            out = (p.stdout or "").strip()
            err = (p.stderr or "").strip()
            res = out if out else f"进程异常 rc={p.returncode}  {err[:80]}"
        except subprocess.TimeoutExpired:
            res = "超时（阻塞了）"
        print(f"{label:<20} {val:<22} {res}")


if __name__ == "__main__":
    main()
