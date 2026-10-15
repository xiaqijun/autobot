"""``autobot.vision`` 的单元测试。

用**合成画面**测试：在有结构的背景上贴一块随机图案，位置是已知的，
于是"正确答案"精确可验，不依赖真实游戏画面。
真机行为由 ``scripts/bench_vision.py`` 验证。
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from autobot.vision import (
    FrameView,
    Match,
    Matcher,
    Template,
    count_color_ratio,
    find_blobs_by_bgr,
    find_blobs_by_hsv,
    non_max_suppress,
)

# ---------------------------------------------------------------- 合成画面


SCENE_W, SCENE_H = 900, 600
PATTERN_W, PATTERN_H = 80, 50
PATTERN_AT = (300, 200)


def synth_scene(seed: int = 0) -> np.ndarray:
    """有结构的背景 —— 不用纯噪声，免得到处都像模板。"""
    scene = np.full((SCENE_H, SCENE_W, 3), (35, 42, 50), np.uint8)
    for y in range(0, SCENE_H, 40):
        cv2.line(scene, (0, y), (SCENE_W, y), (95, 95, 95), 1)
    for x in range(0, SCENE_W, 40):
        cv2.line(scene, (x, 0), (x, SCENE_H), (85, 85, 85), 1)
    return scene


def make_pattern(seed: int = 7, w: int = PATTERN_W, h: int = PATTERN_H) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (h, w, 3), dtype=np.uint8)


def scene_with_pattern(
    at: tuple[int, int] = PATTERN_AT, seed: int = 7
) -> tuple[np.ndarray, np.ndarray]:
    """返回 ``(场景, 图案)``，图案被贴在 ``at`` 处。"""
    scene = synth_scene()
    patch = make_pattern(seed)
    x, y = at
    scene[y:y + patch.shape[0], x:x + patch.shape[1]] = patch
    return scene, patch


def matcher() -> Matcher:
    return Matcher(scales=(1.0,))


# ---------------------------------------------------------------- Match


def test_match_center_is_middle_not_corner() -> None:
    """点击要用中心 —— 用左上角点会让落点整体偏到目标外。"""
    m = Match("t", 100, 200, 40, 20, 0.9)
    assert m.center == (120, 210)
    assert m.rect == (100, 200, 40, 20)


def test_match_shifted() -> None:
    m = Match("t", 10, 20, 5, 5, 0.9).shifted(100, 200)
    assert (m.x, m.y) == (110, 220)
    assert m.center == (112, 222)


def test_match_sorts_by_score_descending() -> None:
    hits = [Match("t", 0, 0, 1, 1, 0.5), Match("t", 9, 9, 1, 1, 0.9)]
    assert [h.score for h in sorted(hits)] == [0.9, 0.5]


# ---------------------------------------------------------------- NMS


def test_nms_merges_close_hits() -> None:
    """同一个目标会在周围连成一片高分，不合并就会报成十几个。"""
    raw = [
        Match("t", 100, 100, 40, 20, 0.95),
        Match("t", 102, 101, 40, 20, 0.93),
        Match("t", 104, 99, 40, 20, 0.91),
        Match("t", 300, 100, 40, 20, 0.88),
    ]
    kept = non_max_suppress(raw)
    assert len(kept) == 2
    assert kept[0].score == 0.95  # 保留分数最高的那个
    assert kept[1].x == 300


def test_nms_keeps_all_when_far_apart() -> None:
    raw = [Match("t", 0, 0, 10, 10, 0.9), Match("t", 500, 500, 10, 10, 0.8)]
    assert len(non_max_suppress(raw)) == 2


def test_nms_empty() -> None:
    assert non_max_suppress([]) == []


# ---------------------------------------------------------------- FrameView


def test_frameview_accepts_bgr() -> None:
    v = FrameView(np.zeros((10, 20, 3), np.uint8))
    assert v.size == (20, 10)
    assert v.gray.shape == (10, 20)


def test_frameview_accepts_bgra_by_dropping_alpha() -> None:
    v = FrameView(np.zeros((10, 20, 4), np.uint8))
    assert v.image.shape == (10, 20, 3)


def test_frameview_accepts_single_channel() -> None:
    v = FrameView(np.zeros((10, 20), np.uint8))
    assert v.image.shape == (10, 20, 3)


def test_frameview_rejects_weird_channels() -> None:
    with pytest.raises(ValueError):
        FrameView(np.zeros((10, 20, 7), np.uint8))


def test_frameview_caches_gray_and_edges() -> None:
    """缓存是性能的关键 —— 同一帧要拿好几个模板去比。"""
    v = FrameView(synth_scene())
    assert v.gray is v.gray
    assert v.edges is v.edges
    assert v.level("gray", 1) is v.gray
    assert v.level("edge", 1) is v.edges


def test_frameview_level_scales_down() -> None:
    v = FrameView(synth_scene())
    small = v.level("gray", 4)
    assert small.shape == (SCENE_H // 4, SCENE_W // 4)


def test_frameview_level_rejects_bad_mode() -> None:
    with pytest.raises(ValueError):
        FrameView(synth_scene()).level("nope")


def test_frameview_crop_returns_subview() -> None:
    v = FrameView(synth_scene())
    sub = v.crop((100, 50, 300, 150))
    assert sub.size == (200, 100)


def test_frameview_crop_none_is_identity() -> None:
    v = FrameView(synth_scene())
    assert v.crop(None) is v


def test_frameview_crop_out_of_range_raises() -> None:
    with pytest.raises(ValueError):
        FrameView(synth_scene()).crop((0, 0, 99999, 99999))


# ---------------------------------------------------------------- Template


def test_template_size_is_original_scale() -> None:
    t = Template("p", make_pattern())
    assert t.size == (PATTERN_W, PATTERN_H)


def test_template_variants_count_matches_scales() -> None:
    t = Template("p", make_pattern(), scales=(0.98, 1.0, 1.02))
    assert len(t.variants("gray", 1)) == 3


def test_template_variants_are_cached_for_coarse() -> None:
    t = Template("p", make_pattern())
    assert t.variants("gray", 4) is t.variants("gray", 4)


def test_template_too_small_raises() -> None:
    with pytest.raises(ValueError):
        Template("tiny", np.zeros((1, 1, 3), np.uint8))


def test_template_accepts_grayscale() -> None:
    t = Template("g", np.zeros((20, 20), np.uint8))
    assert t.original.shape == (20, 20, 3)


# ---------------------------------------------------------------- 匹配


def test_match_returns_exact_location() -> None:
    scene, patch = scene_with_pattern()
    m = matcher()
    hit = m.find_best(FrameView(scene), m.add("p", patch))
    assert hit is not None
    assert (hit.x, hit.y) == PATTERN_AT, f"位置不对: {hit}"


@pytest.mark.parametrize("coarse", [1, 2, 4])
def test_match_accuracy_independent_of_coarse(coarse: int) -> None:
    """**最关键的一条**：粗到细检索只该缩小搜索范围，不该改变坐标。

    降采样会把位置量化到 coarse 像素的栅格上，必须靠精修找回来。
    """
    scene, patch = scene_with_pattern()
    m = matcher()
    tmpl = m.add("p", patch)
    hit = m.find_best(FrameView(scene), tmpl, coarse=coarse)
    assert hit is not None, f"coarse={coarse} 没找到"
    assert (hit.x, hit.y) == PATTERN_AT, f"coarse={coarse} 精度丢失: {hit}"


def test_match_not_found_returns_none() -> None:
    scene = synth_scene()
    m = matcher()
    hit = m.find_best(FrameView(scene), m.add("p", make_pattern()), threshold=0.9)
    assert hit is None


def test_match_region_restricts_search() -> None:
    """目标在区域外时必须找不到 —— 否则区域限定就形同虚设。"""
    scene, patch = scene_with_pattern()
    m = matcher()
    tmpl = m.add("p", patch)
    # 目标在 (300,200)，把搜索区放在右半边
    hit = m.find_best(FrameView(scene), tmpl, region=(600, 0, SCENE_W, SCENE_H))
    assert hit is None


def test_match_region_hit_is_in_full_frame_coordinates() -> None:
    """区域里的命中必须换算回**整幅画面**的坐标 —— 这是个易错点。"""
    scene, patch = scene_with_pattern()
    m = matcher()
    tmpl = m.add("p", patch)
    region = (250, 150, 500, 350)  # 包住 (300,200)
    hit = m.find_best(FrameView(scene), tmpl, region=region)
    assert hit is not None
    assert (hit.x, hit.y) == PATTERN_AT, "命中坐标没有加回区域偏移"


def test_match_finds_all_instances() -> None:
    scene = synth_scene()
    patch = make_pattern()
    spots = [(100, 100), (500, 100), (200, 400)]
    for x, y in spots:
        scene[y:y + PATTERN_H, x:x + PATTERN_W] = patch
    m = matcher()
    hits = m.find(FrameView(scene), m.add("p", patch), max_results=8)
    found = sorted((h.x, h.y) for h in hits)
    assert found == sorted(spots), found


def test_match_respects_threshold() -> None:
    """把目标用噪声严重污染，分数掉下来，高阈值就该拒绝它。

    注意不能用"图案 × 0.9"这种整体缩放来造退化 —— ``TM_CCOEFF_NORMED``
    是**相关系数**，整体缩放几乎不改变它。必须掺入不相关的噪声。
    """
    scene = synth_scene()
    patch = make_pattern()
    rng = np.random.default_rng(123)
    noise = rng.integers(0, 256, patch.shape, dtype=np.uint8)
    blended = (patch.astype(np.float32) * 0.4 + noise.astype(np.float32) * 0.6)
    x, y = PATTERN_AT
    scene[y:y + PATTERN_H, x:x + PATTERN_W] = blended.astype(np.uint8)

    m = matcher()
    tmpl = m.add("p", patch)
    high = m.find_best(FrameView(scene), tmpl, threshold=0.9)
    low = m.find_best(FrameView(scene), tmpl, threshold=0.15)
    assert high is None, f"阈值 0.9 不该命中这个被污染的目标，却拿到 {high}"
    assert low is not None, "阈值 0.15 应该能找到它"


def test_template_bigger_than_search_area_is_skipped() -> None:
    """模板比搜索区还大时不该抛异常，应当直接跳过。"""
    scene, patch = scene_with_pattern()
    m = matcher()
    tmpl = m.add("p", patch)
    tiny = (0, 0, 10, 10)
    assert m.find(FrameView(scene), tmpl, region=tiny) == []


def test_find_any_returns_first_matching_name() -> None:
    scene, patch = scene_with_pattern()
    m = matcher()
    m.add("wrong", make_pattern(seed=999))
    m.add("right", patch)
    got = m.find_any(FrameView(scene), ["wrong", "right"])
    assert got is not None
    assert got[0] == "right"


def test_find_any_returns_none_when_nothing_matches() -> None:
    m = matcher()
    m.add("a", make_pattern(seed=1))
    assert m.find_any(FrameView(synth_scene()), ["a"], threshold=0.95) is None


def test_default_mode_is_gray_not_edge() -> None:
    """实测推翻直觉：gray 比 edge 稳，所以默认必须是 gray。"""
    from autobot.vision import DEFAULT_MODE

    assert DEFAULT_MODE == "gray"
    assert Matcher().mode == "gray"


@pytest.mark.parametrize("mode", ["gray", "edge", "color"])
def test_all_modes_locate_exactly(mode: str) -> None:
    scene, patch = scene_with_pattern()
    m = matcher()
    hit = m.find_best(FrameView(scene), m.add("p", patch), mode=mode)
    assert hit is not None, mode
    assert (hit.x, hit.y) == PATTERN_AT, mode


# ---------------------------------------------------------------- 模板存取


def test_save_and_load_template_roundtrip(tmp_path) -> None:
    scene, patch = scene_with_pattern()
    m = Matcher(template_dir=str(tmp_path))
    path = m.save_template(FrameView(scene), (300, 200, 380, 250), "saved.png")
    assert (tmp_path / "saved.png").is_file()
    reloaded = m.load("saved.png")
    assert reloaded.size == (80, 50)
    hit = m.find_best(FrameView(scene), "saved.png")
    assert hit is not None and (hit.x, hit.y) == PATTERN_AT
    assert path.endswith("saved.png")


def test_load_missing_template_raises(tmp_path) -> None:
    m = Matcher(template_dir=str(tmp_path))
    with pytest.raises(FileNotFoundError):
        m.load("nope.png")


def test_load_without_template_dir_raises() -> None:
    with pytest.raises(FileNotFoundError):
        Matcher().load("nope.png")


def test_save_template_out_of_range_raises(tmp_path) -> None:
    m = Matcher(template_dir=str(tmp_path))
    with pytest.raises(ValueError):
        m.save_template(FrameView(synth_scene()), (0, 0, 99999, 99999), "x.png")


# ---------------------------------------------------------------- 颜色


def test_blobs_by_bgr_finds_solid_block() -> None:
    img = np.zeros((100, 100, 3), np.uint8)
    img[40:60, 30:50] = (0, 0, 255)  # BGR 纯红
    blobs = find_blobs_by_bgr(img, (0, 0, 255), tolerance=10, min_area=50)
    assert len(blobs) == 1
    cx, cy, area = blobs[0]
    assert (cx, cy) == (40, 50)   # 方块的质心
    assert area == 20 * 20


def test_blobs_by_bgr_respects_min_area() -> None:
    img = np.zeros((100, 100, 3), np.uint8)
    img[40:42, 30:32] = (0, 0, 255)
    assert find_blobs_by_bgr(img, (0, 0, 255), tolerance=10, min_area=50) == []


def test_blobs_by_bgr_region_offset_is_applied() -> None:
    img = np.zeros((200, 200, 3), np.uint8)
    img[100:110, 100:110] = (0, 255, 0)
    blobs = find_blobs_by_bgr(img, (0, 255, 0), tolerance=10, min_area=10,
                              region=(80, 80, 130, 130))
    assert len(blobs) == 1 and blobs[0][:2] == (105, 105)


def test_blobs_by_hsv_finds_pure_colour() -> None:
    img = np.zeros((100, 100, 3), np.uint8)
    img[20:40, 20:40] = (0, 0, 255)  # BGR 红 -> HSV 色相 0
    blobs = find_blobs_by_hsv(img, (0, 200, 200), (10, 255, 255), min_area=20)
    assert len(blobs) == 1
    assert blobs[0][2] == 20 * 20


def test_count_color_ratio_whole_and_region() -> None:
    img = np.zeros((100, 100, 3), np.uint8)
    img[:50, :] = (255, 255, 255)
    assert count_color_ratio(img, (255, 255, 255), tolerance=10) == pytest.approx(0.5)
    assert count_color_ratio(img, (255, 255, 255), tolerance=10,
                             region=(0, 0, 100, 50)) == pytest.approx(1.0)
    assert count_color_ratio(img, (255, 255, 255), tolerance=10,
                             region=(0, 50, 100, 100)) == pytest.approx(0.0)


def test_color_helpers_accept_frameview() -> None:
    v = FrameView(np.zeros((50, 50, 3), np.uint8))
    assert count_color_ratio(v, (0, 0, 0), tolerance=5) == pytest.approx(1.0)
    assert find_blobs_by_bgr(v, (0, 0, 0), tolerance=5, min_area=1)
