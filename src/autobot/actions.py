"""扫描器上的操作：多选、以及点右键菜单里的项。

为什么这些操作都要**先置顶**
============================
硬件鼠标的报文由 Windows 按 z 序投递，只会送到**光标下最顶层的窗口**。
被别的窗口盖住时点击完全送不到游戏，**而且不报任何错**
（实测：拖窗口拖了 8 轮纹丝不动，一查才发现点击全被别的窗口收走了）。

所以调用方要先 :func:`autobot.window.raise_window`，
或者用 :func:`autobot.window.input_focus` 上下文管理器（用完自动撤销）。

Ctrl+单击怎么实现
=================
``KEYS`` 里没有 Ctrl —— 它是**修饰位**（``Modifier.LCTRL``），不是按键。
做法是发一条只带修饰位、不带任何按键的 ``Mode.MANUAL`` 报文并**保持住**，
之后正常点鼠标就变成 Ctrl+单击，最后再发一条 ``modifiers=0`` 松开。

.. warning::
   **必须用 ``Mode.MANUAL``。** 实测 ``AUTO_10MS`` 发同样的报文，
   点下去只算普通左键（那个模式会**自动弹起**）。

菜单项为什么用模板匹配而不是硬编码坐标
======================================
菜单会**翻边** —— 点靠近屏幕边缘时它翻到另一侧，硬编码坐标遇到翻边就点错。
而菜单项的文字是固定的，当模板匹配最稳（模板见 ``ui_profiles/menu_*.png``）。
"""

from __future__ import annotations

import time

import numpy as np

from .jdkey import JDKeyDevice, Modifier, MouseButton
from .scanner import ScanRow, find_scan_rows, read_scrollbar
from .screengrab import WindowGrabber
from .sites import SiteLibrary
from .ui import UiWindow, WindowFinder
from .vision import FrameView, Matcher
from .window import EveClient

__all__ = [
    "grab_frame",
    "ctrl_click_rows",
    "right_click_row",
    "find_menu_item",
    "click_menu_item",
    "clear_others",
    "warp_to_row",
    "scroll_list",
    "select_across_pages",
    "MENU_CLEAR_OTHERS",
    "MENU_WARP_0M",
]

MENU_CLEAR_OTHERS = "menu_clear_others.png"
"""右键菜单里的「清除其他结果」。"""

MENU_WARP_0M = "menu_warp_0m.png"
"""右键菜单里的「跃迁至 0 m 内」。"""


def grab_frame(client: EveClient, *, settle: float = 0.45) -> FrameView:
    """抓一帧。"""
    with WindowGrabber(client.hwnd, fps=10.0) as g:
        if not g.wait_ready(8.0):
            raise RuntimeError("抓不到画面（窗口最小化了？）")
        time.sleep(settle)
        return FrameView(np.array(g.latest(), copy=True))


def ctrl_click_rows(
    client: EveClient,
    km: JDKeyDevice,
    rows: list[ScanRow],
    *,
    settle: float = 0.14,
) -> None:
    """**Ctrl+单击**多选若干行。

    依次把鼠标移到每一行的中心点并点左键 —— 全程按住 Ctrl，
    所以是"加到选区"而不是"替换选区"。

    .. note::
       调用方需先确保窗口是**最顶层**的，否则点击送不到游戏。
    """
    if not rows:
        return
    km.modifier_down(Modifier.LCTRL)
    try:
        for row in rows:
            fx, fy = row.center
            km.move_to(*client.to_screen(fx, fy))
            time.sleep(0.08)
            km.click()
            time.sleep(settle)
    finally:
        km.modifier_up()


def right_click_row(
    client: EveClient,
    km: JDKeyDevice,
    row: ScanRow,
    *,
    settle: float = 0.9,
) -> None:
    """右键某一行（弹菜单）。

    :param settle: 点完等多久让菜单画出来。太短会抓不到菜单。
    """
    km.move_to(*client.to_screen(*row.center))
    time.sleep(0.2)
    km.click(MouseButton.RIGHT)
    time.sleep(settle)


def find_menu_item(
    matcher: Matcher,
    view: FrameView,
    template: str,
    *,
    threshold: float = 0.6,
) -> tuple[int, int] | None:
    """在画面里找菜单项，返回它的中心（**画面坐标**）；找不到返回 ``None``。

    阈值默认 0.6 比常规的 0.72 低一些 —— 菜单是半透明画在窗口上的，
    背后有什么会影响它的像素值。宁可松一点，反正画面里通常只有一个菜单。
    """
    hit = matcher.find_best(view, template, threshold=threshold, coarse=2)
    return None if hit is None else hit.center


def click_menu_item(
    client: EveClient,
    km: JDKeyDevice,
    matcher: Matcher,
    template: str,
    *,
    timeout: float = 2.5,
    threshold: float = 0.6,
) -> bool:
    """菜单已经弹出时，找到并点掉某一项。返回是否成功。

    会重试到 ``timeout`` —— 菜单从右键到画出来有几十毫秒延迟，
    抓早了就是空的。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = grab_frame(client, settle=0.25)
        spot = find_menu_item(matcher, view, template, threshold=threshold)
        if spot is not None:
            km.move_to(*client.to_screen(*spot))
            time.sleep(0.12)
            km.click()
            time.sleep(0.5)
            return True
    return False


def clear_others(
    client: EveClient,
    km: JDKeyDevice,
    matcher: Matcher,
    row: ScanRow,
    *,
    timeout: float = 2.5,
) -> bool:
    """右键某一行 -> 点「清除其他结果」。返回是否成功。

    .. important::
       要**先在游戏里 Ctrl+单击选好**要保留的行（:func:`ctrl_click_rows`），
       否则这个操作会把列表清空。
    """
    right_click_row(client, km, row)
    return click_menu_item(client, km, matcher, MENU_CLEAR_OTHERS, timeout=timeout)


def warp_to_row(
    client: EveClient,
    km: JDKeyDevice,
    matcher: Matcher,
    row: ScanRow,
    *,
    timeout: float = 2.5,
) -> bool:
    """右键某一行 -> 点「跃迁至 0 m 内」。返回是否成功。"""
    right_click_row(client, km, row)
    return click_menu_item(client, km, matcher, MENU_WARP_0M, timeout=timeout)


def scroll_list(
    client: EveClient,
    km: JDKeyDevice,
    window: UiWindow,
    notches: int,
) -> None:
    """把鼠标移到列表上再滚轮。**正 = 向上，负 = 向下。**

    .. note::
       滚轮事件送给**光标下**的窗口，所以必须先把鼠标移到列表区域内，
       否则滚的是别的地方（或者什么都不滚）。
    """
    cx = window.x + window.w // 2
    cy = window.y + window.h // 2
    km.move_to(*client.to_screen(cx, cy))
    time.sleep(0.12)
    km.scroll(notches)
    time.sleep(0.45)


def select_across_pages(
    client: EveClient,
    km: JDKeyDevice,
    finder: WindowFinder,
    lib: SiteLibrary,
    want,
    *,
    max_pages: int = 8,
    notches_per_page: int = -14,
    dry_run: bool = False,
    on_page=None,
) -> list[str]:
    """**翻遍所有页**，把 ``want(label)`` 为真的行全部 Ctrl+单击选中。

    :param want: 接收站点类型名，返回是否要保留。
    :param notches_per_page: 每翻一页滚几格（负 = 向下）。默认 -14 约一屏。
    :param dry_run: 只看不动 —— 照常翻页和识别，但**不点任何东西**。
    :param on_page: 每扫完一页回调一次 ``on_page(页号, [(行号, 类型名, 是否选中)])``，
        给调用方打印用。

    :return: 被选中的类型名列表（按出现顺序）。

    为什么必须翻页：实测列表约 36 行而一屏只显示 14 行。
    只选当前这屏就执行"清除其他结果"的话，**没看到的那些也会被清掉** ——
    如果里面正好有想刷的，就白丢了。
    """
    frame = grab_frame(client)
    win = finder.find_best(frame, "scanner")
    if win is None:
        raise RuntimeError("没找到扫描器窗口")

    # 先滚到顶，保证从第一页开始
    scroll_list(client, km, win, 200)
    scroll_list(client, km, win, 200)

    picked: list[str] = []
    seen: set[tuple[str, ...]] = set()
    for _page in range(max_pages):
        frame = grab_frame(client)
        w = finder.find_best(frame, "scanner") or win
        rows = find_scan_rows(frame, w)
        if not rows:
            break

        # 用"这一屏认出来的类型序列"去重：滚不动的时候会反复读到同一屏。
        # **先去重再记账** —— 顺序反了的话最后一页会被重复算一次
        # （实测「废弃老巢」明明只有 3 行却报了 6 个）。
        labels: list[str] = []
        spots: list[ScanRow] = []
        for row in rows:
            got = lib.identify(frame, w, row)
            label = got[0] if got else "?"
            labels.append(label)
            if want(label):
                spots.append(row)
        key = tuple(labels)
        if key in seen:
            break                      # 内容没变 = 已经滚到底或滚不动了
        seen.add(key)

        picked.extend(lab for lab, r in zip(labels, rows) if r in spots)

        if on_page is not None:
            on_page(_page, [(r.index, lab, bool(want(lab)))
                            for r, lab in zip(rows, labels)])

        if spots and not dry_run:
            ctrl_click_rows(client, km, spots)

        st = read_scrollbar(frame, w, rows)
        if st is not None and st.at_bottom:
            break
        scroll_list(client, km, w, notches_per_page)

    return picked