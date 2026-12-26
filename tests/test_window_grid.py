"""Unit tests for native Windows grid tiling parser and geometry."""
from __future__ import annotations

import pytest

from freefall.act.window_grid import GridSpec, clarify_if_vague, fix_en_to_ru_layout, grid_rects, parse_grid, parse_grid_command, tile_windows


@pytest.mark.parametrize(
    "text, expected",
    [
        ("tile 2x1", GridSpec(2, 1)),
        ("tile 2x2", GridSpec(2, 2)),
        ("tile 3x2", GridSpec(3, 2)),
        ("grid 2x2", GridSpec(2, 2)),
        ("split screen", GridSpec(2, 1)),
        ("tile 4 windows", GridSpec(2, 2)),
        ("tile 6 windows", GridSpec(3, 2)),
        ("раздели экран", GridSpec(2, 1)),
        ("экран то раздели мне", GridSpec(2, 1)),
        ("'rhfy nj hfpltkb vyt", GridSpec(2, 1)),
        ("раздели на 2 окна", GridSpec(2, 1)),
        ("раздели на 3 окна, убери paint", GridSpec(3, 1)),
        ("три окна сделай мне, но без paint", GridSpec(3, 1)),
        ("раздели на 4 окна", GridSpec(2, 2)),
        ("раздели на 6 окон", GridSpec(3, 2)),
        ("раздели всё на 6 окон", GridSpec(3, 2)),
        ("сетка 3х2", GridSpec(3, 2)),
        ("сетка 2×2", GridSpec(2, 2)),
        ("делай на три части", GridSpec(3, 1)),
        ("Раздели экран мой дисплея на две части.", GridSpec(2, 1)),
        ("Раздели экран на четыре части.", GridSpec(2, 2)),
    ],
)
def test_parse_grid_matches(text, expected):
    assert parse_grid(text) == expected


def test_parse_grid_exclusions_and_layout():
    c1 = parse_grid_command("раздели на 3 окна, убери paint")
    assert c1 is not None
    assert c1.spec == GridSpec(3, 1)
    assert c1.exclude_apps == ("paint", "mspaint")
    assert c1.minimize_excluded is True

    c2 = parse_grid_command("три окна сделай мне, но без paint")
    assert c2 is not None
    assert c2.spec == GridSpec(3, 1)
    assert c2.exclude_apps == ("paint", "mspaint")
    assert c2.minimize_excluded is False

    assert fix_en_to_ru_layout("ljltkfq") == "доделай"
    assert fix_en_to_ru_layout("'rhfy nj hfpltkb vyt") == "экран то раздели мне"
    assert fix_en_to_ru_layout("раздели экран") == "раздели экран"


@pytest.mark.parametrize(
    "text, expected_spec, expected_exclude, expected_min",
    [
        ("раздили на 3 окна без пейнта", GridSpec(3, 1), ("paint", "mspaint"), False),
        ("сделай 3 без паинта", GridSpec(3, 1), ("paint", "mspaint"), False),
        ("раскидай на три окна кроме рисовалки", GridSpec(3, 1), ("paint", "mspaint"), False),
        ("роздели на 2 окна, убери ексель", GridSpec(2, 1), ("excel",), True),
        ("сделай три окна, скрой рисовашку", GridSpec(3, 1), ("paint", "mspaint"), True),
    ],
)
def test_parse_grid_fuzzy_typos_and_aliases(text, expected_spec, expected_exclude, expected_min):
    cmd = parse_grid_command(text)
    assert cmd is not None, f"Failed to parse: {text!r}"
    assert cmd.spec == expected_spec
    assert cmd.exclude_apps == expected_exclude
    assert cmd.minimize_excluded is expected_min


@pytest.mark.parametrize(
    "vague",
    [
        "ljltkfq",
        "доделай",
        "сделай красиво",
        "убери",
        "открой",
        "покажи",
        "исправь",
    ],
)
def test_clarify_if_vague_catches_incomplete_requests(vague):
    q = clarify_if_vague(vague)
    assert isinstance(q, str) and q.endswith("?")


@pytest.mark.parametrize(
    "specific",
    [
        "открой браузер",
        "раздели на 3 окна, убери paint",
        "нарисуй трамвай",
        "что на экране?",
        "убери paint",
    ],
)
def test_clarify_if_vague_ignores_specific_requests(specific):
    assert clarify_if_vague(specific) is None


@pytest.mark.parametrize(
    "text",
    [
        "open Paint",
        "что на экране?",
        "раздели яблоко",
        "tile 1x1",
        "нарисуй домик 2x2",
        "Ты можешь разделить на четыре части?",
        "Можно ли разделить экран?",
        "Can you split the screen into 4 windows?",
    ],
)
def test_parse_grid_rejects_unrelated(text):
    assert parse_grid(text) is None


def test_grid_rects_cover_work_area_without_overlap():
    area = (0, 0, 1920, 1032)
    for spec in (GridSpec(2, 1), GridSpec(2, 2), GridSpec(3, 2)):
        rects = grid_rects(area, spec)
        assert len(rects) == spec.count
        assert sum(w * h for _, _, w, h in rects) == 1920 * 1032
        for i, (x1, y1, w1, h1) in enumerate(rects):
            for x2, y2, w2, h2 in rects[i + 1 :]:
                overlap_x = min(x1 + w1, x2 + w2) - max(x1, x2)
                overlap_y = min(y1 + h1, y2 + h2) - max(y1, y2)
                assert overlap_x <= 0 or overlap_y <= 0


def test_tile_windows_dry_run_reports_timing():
    res = tile_windows(GridSpec(2, 2), dry_run=True)
    assert res["grid"] == "2x2"
    assert res["requested"] == 4
    assert res["dry_run"] is True
    assert isinstance(res["elapsed_ms"], float)


@pytest.mark.parametrize("count,offset,placed", [(1, 0, 0), (2, 80, 1), (2, 0, 2)])
def test_grid_checks_final_geometry(monkeypatch, count, offset, placed):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    if sys.platform != "win32":
        pytest.skip("Windows placement")
    positions = {}
    def move(hwnd, z, x, y, w, h, flags):
        positions[hwnd] = (x, y, x + w + (offset if hwnd == 2 else 0), y + h)

    gui = Mock()
    gui.GetWindowText.return_value = "window"
    gui.GetWindowPlacement.return_value = (0, 1)
    gui.IsIconic.return_value = False
    gui.SetWindowPos.side_effect = move
    gui.GetWindowRect.side_effect = positions.__getitem__
    api = Mock()
    api.GetMonitorInfo.return_value = {"Work": (0, 0, 1920, 1080)}
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32api", api)
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(
        SWP_NOZORDER=1, SWP_NOACTIVATE=2, SW_SHOWMAXIMIZED=3, SW_SHOWMINIMIZED=4))
    res = tile_windows(GridSpec(2, 1), hwnds=list(range(1, count + 1)))
    assert res["placed"] == placed
    assert res["ok"] is (placed == 2)


def test_snap_3_rects_cover_work_area_without_overlap():
    from freefall.act.window_grid import snap_3_rects

    rects = snap_3_rects((0, 0, 1920, 1032))
    assert rects == [(0, 0, 960, 1032), (960, 0, 960, 516), (960, 516, 960, 516)]
    assert sum(w * h for _, _, w, h in rects) == 1920 * 1032


def test_tile_3x1_falls_back_to_1plus2_on_min_width_clamp(monkeypatch):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    if sys.platform != "win32":
        pytest.skip("Windows placement")
    positions = {}

    def move(hwnd, z, x, y, w, h, flags):
        # Simulate Windows 11 browser/Paint refusing widths narrower than 700px.
        actual_w = max(w, 700)
        positions[hwnd] = (x, y, x + actual_w, y + h)

    gui = Mock()
    gui.GetWindowText.return_value = "window"
    gui.GetWindowPlacement.return_value = (0, 1)
    gui.IsIconic.return_value = False
    gui.IsWindow.return_value = True
    gui.SetWindowPos.side_effect = move
    gui.GetWindowRect.side_effect = positions.__getitem__
    api = Mock()
    api.GetMonitorInfo.return_value = {"Work": (0, 0, 1920, 1032)}
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32api", api)
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(
        SWP_NOZORDER=1, SWP_NOACTIVATE=2, SW_SHOWMAXIMIZED=3, SW_SHOWMINIMIZED=4))
    res = tile_windows(GridSpec(3, 1), hwnds=[1, 2, 3])
    assert res["ok"] is True
    assert res["grid"] == "1+2"
    assert res["placed"] == 3
