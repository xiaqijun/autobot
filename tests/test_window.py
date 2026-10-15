"""``autobot.window`` 的单元测试。

这些用例**不需要真实的 EVE 客户端** —— 坐标换算和几何逻辑都是纯计算，
构造好数据就能测。真机行为由 ``scripts/list_eve_clients.py`` 和
``scripts/measure_frame_origin.py`` 验证。
"""

from __future__ import annotations

import pytest

from autobot.window import EveClient, WindowGeometry, find_client, find_eve_clients

# 实测自本机（EVE 无边框窗口 1936x1048）：
#   GetWindowRect                (-8, -8)  1936x1048
#   DWMWA_EXTENDED_FRAME_BOUNDS  (-1, -8)  1922x1041   <- WGC 画面
DWM_FRAME = WindowGeometry(x=-1, y=-8, width=1922, height=1041, frame_from_dwm=True)
GET_WINDOW_RECT = WindowGeometry(x=-8, y=-8, width=1936, height=1048, frame_from_dwm=False)


def make_client(geometry: WindowGeometry = DWM_FRAME) -> EveClient:
    return EveClient(
        hwnd=0x3C0882,
        character="danzifeidudu1",
        title="EVE - danzifeidudu1",
        geometry=geometry,
        minimized=False,
        visible=True,
    )


# ------------------------------------------------------------- 坐标换算（核心）


def test_to_screen_uses_dwm_frame_origin() -> None:
    """**最关键的一条**：换算必须用 DWM 扩展边框的原点。

    这是个静默失败的坑：用 ``GetWindowRect`` 的原点 (-8,-8) 而不是 (-1,-8)
    会让所有点击**横向偏移 7 像素**，而且不会报任何错。
    """
    c = make_client()
    sx, sy = c.to_screen(500, 400)
    assert (sx, sy) == (-1 + 500, -8 + 400) == (499, 392)
    # 反例：如果用 GetWindowRect 的原点，x 会是 492 —— 差 7 像素
    assert sx != GET_WINDOW_RECT.x + 500


def test_to_screen_zero_maps_to_frame_origin() -> None:
    """画面左上角 (0,0) 必须映射到画面原点本身。"""
    c = make_client()
    assert c.to_screen(0, 0) == (DWM_FRAME.x, DWM_FRAME.y) == (-1, -8)


def test_to_local_is_inverse_of_to_screen() -> None:
    c = make_client()
    for pt in [(0, 0), (1, 1), (500, 400), (1921, 1040), (960, 520)]:
        assert c.to_local(*c.to_screen(*pt)) == pt


def test_to_screen_and_back_from_screen_side() -> None:
    """从屏幕坐标出发也要能往返。注意画面起点 (-1,-8) 在屏幕外。"""
    c = make_client()
    for sx, sy in [(0, 0), (100, 200), (1919, 1079)]:
        lx, ly = c.to_local(sx, sy)
        assert c.to_screen(lx, ly) == (sx, sy)


def test_to_screen_handles_negative_intermediate() -> None:
    """画面原点在屏幕外（负数）是 EVE 无边框窗口的常态，必须能正确处理。"""
    c = make_client()
    assert c.to_local(0, 0) == (1, 8)
    # 画面里 (0,0) 落在屏幕 (-1,-8) —— 屏幕外，但换算本身必须正确
    assert c.to_screen(0, 0) == (-1, -8)


def test_region_to_screen() -> None:
    c = make_client()
    # 画面区域 (100,200)-(300,400)
    assert c.region_to_screen((100, 200, 300, 400)) == (99, 192, 299, 392)


def test_region_to_screen_preserves_size() -> None:
    c = make_client()
    x1, y1, x2, y2 = c.region_to_screen((100, 200, 300, 400))
    assert (x2 - x1, y2 - y1) == (200, 200)


# ------------------------------------------------------------- 几何


def test_geometry_size_matches_capture_shape() -> None:
    """``size`` 必须等于抓到的数组的 ``shape[:2][::-1]``（实测 1922x1041）。"""
    c = make_client()
    assert c.size == (1922, 1041)
    assert c.size == (DWM_FRAME.width, DWM_FRAME.height)


def test_geometry_right_bottom() -> None:
    assert DWM_FRAME.right == -1 + 1922
    assert DWM_FRAME.bottom == -8 + 1041
    assert DWM_FRAME.rect == (-1, -8, 1922, 1041)


def test_geometry_overlaps() -> None:
    a = WindowGeometry(0, 0, 100, 100)
    b = WindowGeometry(50, 50, 100, 100)
    c = WindowGeometry(200, 200, 10, 10)
    assert a.overlaps(b)
    assert not a.overlaps(c)
    assert a.overlaps(a)


def test_geometry_touching_edges_do_not_overlap() -> None:
    """边贴边不算重叠 —— 否则相邻窗口会被误报为相互遮挡。"""
    a = WindowGeometry(0, 0, 100, 100)
    b = WindowGeometry(100, 0, 100, 100)
    assert not a.overlaps(b)
    assert a.intersection_area(b) == 0


def test_intersection_area() -> None:
    a = WindowGeometry(0, 0, 100, 100)
    b = WindowGeometry(50, 50, 100, 100)
    assert a.intersection_area(b) == 50 * 50
    assert a.intersection_area(a) == 100 * 100
    assert a.intersection_area(WindowGeometry(500, 500, 10, 10)) == 0


def test_intersection_area_symmetric() -> None:
    a = WindowGeometry(0, 0, 100, 100)
    b = WindowGeometry(30, 10, 200, 50)
    assert a.intersection_area(b) == b.intersection_area(a)


# ------------------------------------------------------------- 客户端语义


def test_capturable_when_not_minimized() -> None:
    assert make_client().capturable is True


def test_not_capturable_when_minimized() -> None:
    """最小化的窗口抓不到 —— 这是 DWM 的硬边界，所以要在 API 上暴露出来。"""
    c = EveClient(
        hwnd=1, character="x", title="EVE - x",
        geometry=DWM_FRAME, minimized=True, visible=True,
    )
    assert c.capturable is False


def test_geometry_marks_when_dwm_failed() -> None:
    """DWM 查询失败时会退化为 GetWindowRect，必须能被调用方识别出来。"""
    degraded = WindowGeometry(0, 0, 10, 10, frame_from_dwm=False)
    assert degraded.frame_from_dwm is False
    assert DWM_FRAME.frame_from_dwm is True


# ------------------------------------------------------------- 查找


def test_find_client_returns_none_on_empty() -> None:
    """没有客户端时不应抛异常，应返回 None。"""
    if find_eve_clients():
        pytest.skip("本机正在运行 EVE 客户端，跳过空场景")
    assert find_client() is None
    assert find_client("anyone") is None


def test_find_eve_clients_positions_are_consistent() -> None:
    """真机上：找到的每个客户端，其 geometry 都应来自 DWM 且尺寸为正。"""
    clients = find_eve_clients()
    for c in clients:
        assert c.geometry.width > 0 and c.geometry.height > 0
        assert c.hwnd > 0
        assert isinstance(c.character, str)


def test_find_client_by_character_prefix() -> None:
    clients = find_eve_clients()
    if not clients:
        pytest.skip("本机没有运行中的 EVE 客户端")
    c = clients[0]
    if not c.character:
        pytest.skip("窗口标题里没有角色名")
    found = find_client(c.character[:3].lower())
    assert found is not None
    assert found.hwnd == c.hwnd
