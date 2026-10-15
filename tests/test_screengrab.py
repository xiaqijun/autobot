"""``autobot.screengrab`` 的单元测试。

这些用例**不依赖真实窗口** —— 直接绕过 ``__init__`` 造裸对象来测内部逻辑。
真正的抓屏能力由 ``scripts/test_screengrab.py`` 对着实际 EVE 窗口验证。
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from autobot.screengrab import WindowGrabber


def make_bare_grabber() -> WindowGrabber:
    """造一个不走 ``__init__`` 的裸实例。

    ``__init__`` 会建立 WGC 会话（需要真实窗口句柄），而这里只想测锁的逻辑，
    所以手工把内部状态摆好。
    """
    g = WindowGrabber.__new__(WindowGrabber)
    g.hwnd = 0x1234
    g.region = None
    g.fps = 2.0
    g._lock = threading.Lock()
    g._frame = None
    g._stamp = 0.0
    g._count = 0
    g._shape = None
    g._closed = threading.Event()
    g._ready = threading.Event()
    return g


def call_with_deadline(fn, timeout: float = 5.0) -> bool:
    """在子线程里调用 fn，返回是否在超时前完成。

    用子线程而不是直接调用，是为了让死锁**变成一次断言失败**
    而不是把整个测试套件挂住 —— 死锁最麻烦的地方就是它什么都不说。
    """
    done = threading.Event()

    def run() -> None:
        try:
            fn()
        finally:
            done.set()

    threading.Thread(target=run, daemon=True).start()
    return done.wait(timeout)


# ------------------------------------------------------------------ 死锁回归


def test_stats_does_not_deadlock() -> None:
    """回归：``stats`` 曾在持有锁的情况下调用 ``age``。

    ``age`` 也要拿同一把锁，而 ``threading.Lock`` 不可重入
    → 二次加锁 → 进程无声无息地停住。
    这个 bug 已经真实发生过一次，所以专门钉住。
    """
    g = make_bare_grabber()
    box: dict = {}

    def use() -> None:
        box["stats"] = g.stats
        box["age"] = g.age

    assert call_with_deadline(use), "stats/age 死锁了：同一把不可重入锁被二次加锁"
    assert box["stats"]["age"] == float("inf")
    assert box["age"] == float("inf")


def test_stats_and_age_agree() -> None:
    """``stats['age']`` 必须和 ``age`` 属性同源同值。"""
    g = make_bare_grabber()
    g._stamp = time.monotonic() - 0.25
    assert g.stats["age"] == pytest.approx(g.age, abs=0.05)


def test_all_public_accessors_are_lock_safe() -> None:
    """把公开接口全调一遍，确认没有第二个死锁点。"""
    g = make_bare_grabber()
    g._frame = np.zeros((4, 4, 3), dtype=np.uint8)
    g._shape = (4, 4, 3)

    def use() -> None:
        g.stats
        g.age
        g.latest()
        g.is_alive
        g.wait_ready(0.01)

    assert call_with_deadline(use), "有公开接口发生死锁"


# ------------------------------------------------------------------ 行为


def test_age_is_inf_before_first_frame() -> None:
    g = make_bare_grabber()
    assert g.age == float("inf")
    assert g.stats["frames"] == 0
    assert g.stats["shape"] is None


def test_latest_returns_none_before_first_frame() -> None:
    g = make_bare_grabber()
    assert g.latest() is None


def test_latest_returns_frame_after_set() -> None:
    g = make_bare_grabber()
    img = np.full((3, 5, 3), 7, dtype=np.uint8)
    g._frame = img
    g._shape = img.shape
    g._count = 1
    g._stamp = time.monotonic()
    got = g.latest()
    assert got is img
    assert g.stats["shape"] == (3, 5, 3)
    assert g.stats["frames"] == 1
    assert g.age < 1.0


def test_is_alive_reflects_closed_event() -> None:
    g = make_bare_grabber()
    assert g.is_alive
    g._closed.set()
    assert not g.is_alive
    assert g.stats["closed"] is True


def test_stats_carries_identity_fields() -> None:
    g = make_bare_grabber()
    g.region = (1, 2, 3, 4)
    st = g.stats
    assert st["hwnd"] == 0x1234
    assert st["region"] == (1, 2, 3, 4)
    assert st["fps"] == 2.0


def test_wait_ready_times_out_without_frame() -> None:
    g = make_bare_grabber()
    assert g.wait_ready(0.05) is False


def test_wait_ready_true_when_frame_present() -> None:
    g = make_bare_grabber()
    g._frame = np.zeros((2, 2, 3), dtype=np.uint8)
    g._ready.set()
    assert g.wait_ready(0.5) is True


# ------------------------------------------------------------------ 池


def test_pool_add_duplicate_raises() -> None:
    from autobot.screengrab import GrabberPool

    pool = GrabberPool()
    # 直接塞进去，避开真实抓取器的构造
    pool._grabbers[0x99] = make_bare_grabber()
    with pytest.raises(Exception):  # noqa: B017 - GrabError
        pool.add(0x99)


def test_pool_report_reads_stats() -> None:
    from autobot.screengrab import GrabberPool

    pool = GrabberPool()
    pool._grabbers[0x99] = make_bare_grabber()
    rep = pool.report()
    assert len(rep) == 1
    assert rep[0]["hwnd"] == 0x1234
