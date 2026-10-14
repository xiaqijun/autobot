"""探测 JDKEY 自动键鼠设备的 HID 接口结构（开发用脚本）。"""

from __future__ import annotations

import hid

VID, PID = 0x16C0, 0x0900

USAGE_PAGE_NAMES = {
    0x01: "Generic Desktop",
    0x06: "Generic Device Controls",
    0x07: "Keyboard/Keypad",
    0x08: "LED",
    0x09: "Button",
    0x0C: "Consumer",
    0xFF00: "Vendor-Defined (0xFF00)",
    0xFF01: "Vendor-Defined (0xFF01)",
    0xFF02: "Vendor-Defined (0xFF02)",
    0xFFFF: "Vendor-Defined (0xFFFF)",
}
USAGE_NAMES = {
    0x01: "Pointer",
    0x02: "Mouse",
    0x06: "Keyboard",
    0x80: "System Control",
}


def describe_reports(desc: bytes) -> None:
    """粗略解析 HID 报文描述符，列出 Input/Output/Feature 报文大小。"""
    i = 0
    bit_size = 0
    report_count = 0
    report_id = 0
    stack: list[tuple[int, int]] = []
    usage_page = 0
    usage = 0
    collection = []
    while i < len(desc):
        item = desc[i]
        b_tag = item & 0xF0
        b_type = item & 0x0C
        b_size = item & 0x03
        i += 1
        data = desc[i : i + b_size]
        i += b_size
        val = int.from_bytes(data, "little") if data else 0
        signed = int.from_bytes(data, "little", signed=True) if data else 0

        if b_type == 0x00:  # Main
            if b_tag == 0x80:  # Input
                print(
                    f"      Input   : report_id={report_id} "
                    f"bits={report_count * bit_size} ({report_count}x{bit_size}bit)"
                )
            elif b_tag == 0x90:  # Output
                print(
                    f"      Output  : report_id={report_id} "
                    f"bits={report_count * bit_size} ({report_count}x{bit_size}bit)"
                )
            elif b_tag == 0xB0:  # Feature
                print(
                    f"      Feature : report_id={report_id} "
                    f"bits={report_count * bit_size} ({report_count}x{bit_size}bit)"
                )
            elif b_tag == 0xA0:  # Collection
                collection.append(val)
                print("    Collection 0x%02X (%s)" % (val, USAGE_PAGE_NAMES.get(val, "?")))
            elif b_tag == 0xC0:  # End Collection
                if collection:
                    collection.pop()
        elif b_type == 0x04:  # Global
            if b_tag == 0x00:  # Usage Page
                usage_page = val
            elif b_tag == 0x20:  # Logical Minimum
                pass
            elif b_tag == 0x74:  # Report Size
                bit_size = val
            elif b_tag == 0x94:  # Report Count
                report_count = val
            elif b_tag == 0x84:  # Report ID
                report_id = val
        elif b_type == 0x08:  # Local
            if b_tag == 0x00:  # Usage
                usage = val
                print(
                    f"      Usage: page=0x{usage_page:04X} "
                    f"({USAGE_PAGE_NAMES.get(usage_page, '?')}) "
                    f"usage=0x{usage:04X} ({USAGE_NAMES.get(usage, '')})"
                )


def main() -> None:
    devs = hid.enumerate(VID, PID)
    print(f"找到 {len(devs)} 个接口 (VID=0x{VID:04X} PID=0x{PID:04X})\n")
    for n, d in enumerate(devs):
        print(f"[{n}] " + "-" * 70)
        for k in (
            "path",
            "vendor_id",
            "product_id",
            "release_number",
            "manufacturer_string",
            "product_string",
            "serial_number",
            "usage_page",
            "usage",
            "interface_number",
            "bus_type",
        ):
            print(f"    {k:22} = {d.get(k)!r}")
        dev = hid.device()
        try:
            dev.open_path(d["path"])
            desc = dev.get_report_descriptor()
            print(f"    报文描述符长度 = {len(desc)} 字节（hex: {bytes(desc).hex()}）")
            describe_reports(bytes(desc))
        except Exception as exc:  # noqa: BLE001
            print(f"    !! 打开失败: {exc}")
        finally:
            dev.close()
        print()


if __name__ == "__main__":
    main()
