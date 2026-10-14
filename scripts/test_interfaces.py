"""逐个接口尝试写「全 0 报文」，判断哪个通道才是真正的控制通道。

全 0 报文不会按键、不会移动鼠标，完全无害。
"""

from __future__ import annotations

import hid

VID, PID = 0x16C0, 0x0900
REPORT_ID = 0x00

# 键盘：mode=0x03(100ms 自动弹起) + 无修饰键 + 无按键 = 什么都不做
KB_IDLE = bytes([REPORT_ID, 0x03, 0x00, 0x00, 0, 0, 0, 0, 0, 0] + [0] * 55)
# 鼠标：type=0x02 + 无按键 + 不动 + 无滚轮 = 什么都不做
MS_IDLE = bytes([REPORT_ID, 0x02, 0x00, 0x00, 0x00, 0x00] + [0] * 59)

assert len(KB_IDLE) == 65 and len(MS_IDLE) == 65


def try_write(path: bytes, payload: bytes) -> str:
    dev = hid.device()
    try:
        dev.open_path(path)
        n = dev.write(payload)
        return f"OK（写入 {n} 字节）"
    except Exception as exc:  # noqa: BLE001
        return f"失败：{exc}"
    finally:
        dev.close()


def main() -> None:
    for i, d in enumerate(hid.enumerate(VID, PID)):
        up, u = d["usage_page"], d["usage"]
        tag = f"[{i}] if={d['interface_number']} usage_page=0x{up:04X} usage=0x{u:04X}"
        print(f"{tag}\n    path = {d['path']!r}")
        print(f"    键盘空闲报文 -> {try_write(d['path'], KB_IDLE)}")
        print(f"    鼠标空闲报文 -> {try_write(d['path'], MS_IDLE)}")
        print()


if __name__ == "__main__":
    main()
