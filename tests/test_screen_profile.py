"""界面档案（通用格式）单元测试 ✓。"""

from pathlib import Path

from autobot.screen_profile import PROFILE_VERSION, ScreenProfile, profile_path


def test_path_sanitized(tmp_path: Path):
    p = profile_path(tmp_path, "danzifeidudu/1 号")
    assert p.parent.name == "profiles"
    assert p.suffix == ".json"
    assert "/" not in p.name and " " not in p.name


def test_normalized_roundtrip(tmp_path: Path):
    prof = ScreenProfile(tmp_path / "a.json", character="x", viewport=(1920, 1032))
    prof.set_rect("windows", "scanner", (226, 21, 705, 504))
    prof.set_rect("regions", "hud_speed", (930, 970, 1000, 1000))
    prof.save()

    prof2 = ScreenProfile.load(tmp_path / "a.json", viewport=(1920, 1032))
    assert prof2.rect("windows", "scanner") == (226, 21, 705, 504)
    assert prof2.rect("regions", "hud_speed") == (930, 970, 1000, 1000)


def test_scales_with_viewport(tmp_path: Path):
    prof = ScreenProfile(tmp_path / "b.json", viewport=(1920, 1032))
    prof.set_rect("windows", "scanner", (192, 103, 960, 516))
    prof.save()

    prof2 = ScreenProfile.load(tmp_path / "b.json", viewport=(960, 516))
    prof2.set_viewport(960, 516)        # 换分辨率后由调用方更新当前画面尺寸 ✓
    assert prof2.rect("windows", "scanner") == (96, 52, 480, 258)   # 正好一半 ✓


def test_missing_file_is_empty(tmp_path: Path):
    prof = ScreenProfile.load(tmp_path / "nope.json", character="abc",
                              viewport=(1280, 720))
    assert prof.character == "abc"
    assert prof.viewport == (1280, 720)
    assert prof.rect("windows", "scanner") is None


def test_broken_file_is_empty(tmp_path: Path):
    p = tmp_path / "bad.json"
    p.write_text("{ not json", encoding="utf-8")
    prof = ScreenProfile.load(p, viewport=(800, 600))
    assert prof.rect("regions", "hud_state") is None


def test_saved_format_has_version_and_normalized(tmp_path: Path):
    import json
    prof = ScreenProfile(tmp_path / "c.json", character="char1", viewport=(100, 50))
    prof.set_rect("windows", "spawn", (10, 5, 50, 25))
    prof.save()
    data = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert data["version"] == PROFILE_VERSION
    assert data["coords"] == "normalized"
    assert data["windows"]["spawn"] == [0.1, 0.1, 0.5, 0.5]
