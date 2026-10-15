"""量一下每个动作实际要多久 —— 好回答"清理一次要多久"。

拟人化之后每个动作都是：起手反应 + 弧线移动（可能多次微调）+ 到位停顿 +
按住时长 + 收尾停顿，全是随机区间，所以单次可能到 2 秒以上。
把每一项都掐表，才知道时间花在哪。
"""

from __future__ import annotations

import random
import statistics
import sys
import time

sys.path.insert(0, ".")

from autobot.actions import grab_frame, scroll_list  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import (  # noqa: E402
    click_row,
    copy_selection,
    ctrl_click_row,
    page_entries,
    reset_selection,
)
from autobot.scanner import find_scan_rows  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.window import find_eve_clients, input_focus  # noqa: E402

PROFILE_DIR = "ui_profiles"


def bench(label: str, fn, times: int) -> float:
    samples = []
    for _ in range(times):
        t0 = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - t0)
    avg = statistics.mean(samples)
    detail = " ".join(f"{s:.2f}" for s in samples)
    print(f"  {label:<26} {avg:>5.2f} 秒/次   [{detail}]")
    return avg


def main() -> int:
    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        print("客户端最小化了，先还原")
        return 1

    finder = WindowFinder.load(PROFILE_DIR)
    km = JDKeyDevice()
    rng = random.Random()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        win = finder.find_best(grab_frame(client), "scanner")
        if win is None:
            print("没找到扫描器窗口")
            return 1
        rows = find_scan_rows(grab_frame(client), win)
        print(f"可见 {len(rows)} 行")
        if len(rows) < 3:
            print("行太少")
            return 1
        print()
        print("=" * 66)
        print("单项耗时（实测，各试 3 次）")
        print("=" * 66)

        t_click = bench("单击一行", lambda: click_row(client, km, rows[1], rng=rng), 3)
        t_ctrl = bench("Ctrl+单击一行", lambda: ctrl_click_row(client, km, rows[2], rng=rng), 3)
        t_reset = bench("清选区(点一下+Ctrl点一下)",
                        lambda: reset_selection(client, km, rows[0], rng=rng), 2)
        t_copy = bench("复制读剪贴板", lambda: copy_selection(km, rng=rng), 3)
        t_scroll = bench("滚一页", lambda: scroll_list(client, km, win, -2, rng=rng), 2)
        t_page = bench("问一页(page_entries)",
                       lambda: page_entries(client, km, rows, rng=rng), 2)

        print()
        print("=" * 66)
        print("推算：清一次要多久")
        print("=" * 66)
        pages = 3          # 35 条 / 14 行一屏 ≈ 3 页
        hits = 3
        total = (
            8.0                        # 启动 + 找窗口 + 切行
            + t_reset                  # 清残留选区
            + 2 * 1.5                  # 滚到顶
            + (t_click + t_copy)       # 探最上面那半行
            + pages * (t_page + t_scroll)      # 第一趟：逐页读
            + t_click + (hits - 1) * t_ctrl    # 第二趟：逐行点
            + t_copy                   # 复制核对
            + 4.0                      # 右键 + 找菜单项 + 点掉
            + t_copy + t_reset         # 收尾：看剩几条 + 清选区
        )
        print(f"  假设：列表 35 条 / 14 行一屏 -> {pages} 页，命中 {hits} 条")
        print()
        print(f"    启动 + 找窗口 + 切行            8.0 秒")
        print(f"    清残留选区                      {t_reset:>5.2f}")
        print(f"    滚到顶                         {2 * 1.5:>5.2f}")
        print(f"    探最上面那半行                  {t_click + t_copy:>5.2f}")
        print(f"    第一趟 逐页读 {pages} 页            {pages * (t_page + t_scroll):>5.2f}")
        print(f"    第二趟 点 {hits} 行                {t_click + (hits - 1) * t_ctrl:>5.2f}")
        print(f"    复制核对                        {t_copy:>5.2f}")
        print(f"    右键 -> 清除其他结果            4.0 秒")
        print(f"    收尾                            {t_copy + t_reset:>5.2f}")
        print(f"    {'-' * 40}")
        print(f"    合计约                          {total:>5.1f} 秒")
        print()
        print(f"  列表短一些（1 页、命中 1~2 条）：约 "
              f"{total - (pages - 1) * (t_page + t_scroll) - (hits - 1) * t_ctrl:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
