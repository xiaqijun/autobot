"""跃迁到刷怪点（废弃老巢），顺便把列表清干净。

    uv run python scripts/warp_to_den.py                       # 演练
    uv run python scripts/warp_to_den.py --yes                 # 真做
    uv run python scripts/warp_to_den.py --yes --no-clear      # 只跃迁，不动列表
    uv run python scripts/warp_to_den.py --yes --rank 2        # 不去最近的，去第 2 近的

流程::

    1  找扫描器窗口，读全量名单（复用 keep_and_clear 的那套键盘流程）
    2  按名字匹配出所有废弃老巢，**按距离从近到远**排序
    3  列表里还有别的异常？ -> 先把它们清掉（保留废弃老巢）
    4  把要去的那个滚到可见区第 0 行 -> 右键 -> 跃迁到 0 m 内
    5  核对 warp_to_row 的返回值

为什么复用 keep_and_clear
-------------------------
"找窗口 / 读全量名单 / 把某一行滚到落点"这些原语在
:mod:`keep_and_clear` 里已经**实测跑通**了（包括一路上踩掉的坑：
``Ctrl+A`` 会带走键盘焦点、扫到底之后列表停在底部、探针基准必须取自
剪贴板……）。这里直接 ``import`` 它们，**不复制一份** —— 否则以后修一个漏一个。

取舍
----
* 默认**演练**，要真做必须加 ``--yes``（跟其它脚本一致）
* 默认**会把别的异常清掉**（用户要的就是"只留废弃老巢"这种列表）；
  不想动列表就加 ``--no-clear``
* 一个都没命中 -> 中止，绝不乱跳
* 跃迁是不可逆的（飞船会飞过去）—— 所以**名字匹配错就一定不去**，
  演练输出里会把要去的那一条的 ident / 完整名字 / 距离都打出来
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import keep_and_clear as kac  # noqa: E402

from autobot.actions import clear_others, warp_to_row  # noqa: E402
from autobot.human import human_pause  # noqa: E402
from autobot.jdkey import JDKeyDevice  # noqa: E402
from autobot.roster import Anomaly, copy_selection  # noqa: E402
from autobot.ui import WindowFinder  # noqa: E402
from autobot.vision import Matcher  # noqa: E402
from autobot.window import find_eve_clients, input_focus, is_clickable  # noqa: E402

DEFAULT_TARGET = "废弃的古斯塔斯老巢（难度8）"
"""默认要去的地方。用 ``--warp`` 换。"""


def distance_au(entry: Anomaly) -> float:
    """把 ``Anomaly.distance`` 解析成 AU 数值（排序用）。

    .. important::
       它是**字符串**（游戏原文，形如 ``'.30'`` / ``'1.21'`` / ``'12.4'``），
       不是数字。直接拿去排序会按**字典序**排 —— ``'12.4'`` 会跑到 ``'2.0'``
       前面，"最近的"就成了错的；拿去 ``f'{x:.2f}'`` 还会直接抛
       ``ValueError``。实测就是这么撞上的。

    解析不出来（空、单位不对）就返回 ``inf``，让它排到最后。
    """
    raw = (entry.distance or "").strip().lower().replace(",", "")
    if raw.endswith("au"):
        raw = raw[:-2].strip()
    try:
        return float(raw)
    except ValueError:
        return float("inf")


def read_full_list(client, km, win, *, rng) -> list[Anomaly] | None:
    """读全量名单（有序）—— 和 :mod:`keep_and_clear` 的流程同一套动作。

    .. note::
       ``keep_and_clear`` 里这段是写在 ``main()`` 里的，没抽成函数，所以这里
       照抄了一遍动作序列。**要改就读两边**（好在每一步都调的是
       :mod:`keep_and_clear` 里的函数，常量也是共用的，不会各改各的）。
    """
    anchor = kac.row_at(win, 0)
    print("滚到列表顶部…")
    kac.scroll_list(client, km, win, kac.TOP_NOTCHES, rng=rng)
    human_pause(rng, (0.4, 0.8))

    print("单击可见区第 0 行（建立基准）…")
    kac.click_row(client, km, anchor, rng=rng)
    human_pause(rng, (0.3, 0.6))
    first = copy_selection(km, attempts=2, rng=rng)
    if not first:
        print("  ❌ 单击第 0 行后复制不到内容 —— 点击多半没送到游戏")
        return None
    if len(first) != 1:
        print(f"  ⚠️ 单击第 0 行后选区是 {len(first)} 条 —— 这一下多半被"
              f"「窗口刚获得焦点」吃掉了，重点一次")
        kac.click_row(client, km, anchor, rng=rng)
        human_pause(rng, (0.3, 0.6))

    print("按住 Shift 连按 Down 扫到底 + 复制（一次拿全量名单）…")
    kac.shift_sweep(client, km, kac.FULL_SWEEP, rng=rng)
    full = copy_selection(km, attempts=3, rng=rng)
    if not full:
        print("  ❌ 扫到底 + 复制没拿到内容")
        return None
    print(f"  全量名单 {len(full)} 条")
    return full


def keep_only(client, km, win, full, keep_idx, *, rng, matcher) -> bool:
    """把列表里**除了 ``keep_idx`` 之外的**都清掉（右键 -> 清除其他结果）。

    返回是否成功。这一段和 :mod:`keep_and_clear` 的选中流程同构：
    按**连续段**处理，每段只有一次鼠标（段首），段内其余用 ``Ctrl+Down`` 补。
    """
    runs = kac.runs_of(keep_idx)
    cur = kac.ListCursor(client, km, win, full, rng=rng)
    for n, (a, b) in enumerate(runs, 1):
        span = f"第 {a + 1}~{b + 1} 条" if b > a else f"第 {a + 1} 条"
        print(f"  保留 {span}   {full[a].ident} … {full[b].ident}   {full[a].name}")
        # 第一段用普通单击（顺手把扫出来的"全选"打散），后面的段用 Ctrl+单击
        if not cur.select(a, collapse=(n == 1)):
            print("  ❌ 定位不到这一条 —— 列表原样未动")
            return False
        if b > a:
            cur.extend_down(b - a)

    got = sorted(e.ident for e in (copy_selection(km, attempts=3, rng=rng) or []))
    want = sorted(full[i].ident for i in keep_idx)
    if got != want:
        print(f"  ❌ 复制核对对不上：选中的是 {got}，期望 {want}")
        return False
    print(f"  ✅ 核对通过（正好选着那 {len(got)} 条）")

    kac.park_cursor(km, win, rng=rng)          # 别让鼠标停在「发射」那种按钮上
    human_pause(rng, (0.2, 0.4))
    if not clear_others(client, km, matcher, cur.row0, rng=rng):
        print("  ❌ 没点到「清除其他结果」")
        return False
    print("  ✅ 清除完成")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="跃迁到刷怪点（废弃老巢）")
    ap.add_argument("--warp", default=DEFAULT_TARGET,
                    help=f"要去的地方（完整名称，默认 {DEFAULT_TARGET!r}）")
    ap.add_argument("--fuzzy", action="store_true", help="退回「按顺序包含」匹配")
    ap.add_argument("--rank", type=int, default=1,
                    help="去第几近的（1 = 最近的，默认 1）")
    ap.add_argument("--no-clear", action="store_true",
                    help="**不动列表**，只跃迁（默认会把别的异常清掉）")
    ap.add_argument("--yes", action="store_true", help="真做（不加就是演练）")
    args = ap.parse_args()

    patterns = [s.strip() for s in args.warp.split(",") if s.strip()]
    if not patterns:
        print("--warp 给了空名字")
        return 1

    clients = find_eve_clients()
    if not clients:
        print("没找到 EVE 客户端")
        return 1
    client = clients[0]
    if not client.capturable:
        from autobot.window import restore_window
        print("客户端最小化了 —— 自动还原…")
        restore_window(client.hwnd, activate=True)
        time.sleep(1.2)
        clients = find_eve_clients()
        client = clients[0]
        if not client.capturable:
            print("  ❌ 还原后还是抓不到画面 —— 手动把游戏窗口点出来再重跑")
            return 1

    finder = WindowFinder.load(kac.PROFILE_DIR)
    matcher = Matcher(str(kac.PROFILE_DIR), scales=(1.0,))
    km = JDKeyDevice()
    rng = random.Random()
    t0 = time.perf_counter()

    with input_focus(client.hwnd):
        time.sleep(0.9)
        win = kac.locate_scanner(client, km, finder, rng=rng)
        if win is None:
            return 1
        print(f"扫描器窗口 ({win.x},{win.y}) {win.w}x{win.h}   锚点分 {win.score:.3f}")

        anchor = kac.row_at(win, 0)
        if not is_clickable(client, *anchor.center):
            print("  ❌ 置顶之后该点仍不属于游戏窗口 —— 点击会静默失效，中止")
            return 1

        full = read_full_list(client, km, win, rng=rng)
        if not full:
            print("  ❌ 读名单失败 —— 中止")
            kac.collapse(client, km, anchor, rng=rng)
            return 1
        print(f"        （读名单用了 {time.perf_counter() - t0:.1f}s）")

        # ---- 匹配 + 排序 ----
        hit = [i for i, e in enumerate(full) if kac.matches(e, patterns, fuzzy=args.fuzzy)]
        if not hit:
            print()
            print(f"  ❌ 列表里没有「{args.warp}」—— 中止，不乱跳")
            print("     用 --list 看看有哪些名字："
                  "uv run python scripts/keep_and_clear.py --list")
            kac.collapse(client, km, anchor, rng=rng)
            return 1

        # **按距离从近到远** —— 近的先跳，省时间
        hit.sort(key=lambda i: distance_au(full[i]))
        if args.rank < 1 or args.rank > len(hit):
            print(f"  ❌ --rank {args.rank} 超了（命中 {len(hit)} 个，可选 1~{len(hit)}）")
            kac.collapse(client, km, anchor, rng=rng)
            return 1
        target = hit[args.rank - 1]

        print()
        print(f"  命中 {len(hit)} 个「{args.warp}」（按距离排）：")
        for n, i in enumerate(hit, 1):
            mark = "  ← 去这个" if i == target else ""
            print(f"    {n}. {distance_au(full[i]):>6.2f} AU  {full[i].ident:<10}"
                  f"{full[i].name}{mark}")

        others = [i for i in range(len(full)) if i not in set(hit)]
        do_clear = not args.no_clear and bool(others)

        if not args.yes:
            print()
            print("=" * 78)
            print("演练结束（没动游戏）")
            print("=" * 78)
            if do_clear:
                print(f"  真做时会先把这 {len(others)} 条别的异常清掉：")
                for i in others[:6]:
                    print(f"    {distance_au(full[i]):>6.2f} AU  {full[i].ident:<10}{full[i].name}")
                if len(others) > 6:
                    print(f"    …… 还有 {len(others) - 6} 条")
            else:
                print("  真做时**不清理列表**（没有别的异常，或者给了 --no-clear）")
            print()
            print(f"  然后跃迁到：{distance_au(full[target]):.2f} AU  "
                  f"{full[target].ident}  {full[target].name}")
            print("  确认无误后加 --yes 真做。")
            print()
            kac.collapse(client, km, anchor, rng=rng)
            return 0

        # ---- 清理（可选） ----
        if do_clear:
            print()
            print(f"先清掉 {len(others)} 条别的异常（保留 {len(hit)} 个老巢）…")
            if not keep_only(client, km, win, full, hit, rng=rng, matcher=matcher):
                print("  ❌ 清理失败 —— 中止（不去跃迁）")
                kac.collapse(client, km, anchor, rng=rng)
                return 1
            human_pause(rng, (0.5, 1.0))

        # ---- 跃迁 ----
        print()
        print(f"跃迁到 {distance_au(full[target]):.2f} AU  {full[target].ident}  "
              f"{full[target].name} …")
        cur = kac.ListCursor(client, km, win, full, rng=rng)
        # collapse=True：这一下是**普通单击**，会把选区整个换成它 ——
        # 后面不需要选区了，只要有**落点**在那一行上
        if not cur.select(target, collapse=True):
            print("  ❌ 定位不到要去的那个 —— 中止，不跳")
            kac.collapse(client, km, anchor, rng=rng)
            return 1
        kac.park_cursor(km, win, rng=rng)
        human_pause(rng, (0.3, 0.6))
        if not warp_to_row(client, km, matcher, cur.row0):
            print("  ❌ 没点到「跃迁至 0 m 内」")
            kac.collapse(client, km, anchor, rng=rng)
            return 1

        print()
        print("=" * 78)
        print(f"已在跃迁途中（总耗时 {time.perf_counter() - t0:.1f}s）")
        print("=" * 78)
        print(f"  目标：{distance_au(full[target]):.2f} AU  {full[target].ident}  "
              f"{full[target].name}")
        print()
        kac.collapse(client, km, anchor, rng=rng)
        print("  收尾：选区已收成一条（无害，下次跑的第一下会替换掉）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
