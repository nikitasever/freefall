"""Unit tests for native Windows grid tiling parser and geometry."""
from __future__ import annotations

import pytest

from freefall.act.window_grid import GridSpec, grid_rects, parse_grid, tile_windows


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
        ("раздели на 2 окна", GridSpec(2, 1)),
        ("раздели на 4 окна", GridSpec(2, 2)),
        ("раздели на 6 окон", GridSpec(3, 2)),
        ("раздели всё на 6 окон", GridSpec(3, 2)),
        ("сетка 3х2", GridSpec(3, 2)),
        ("сетка 2×2", GridSpec(2, 2)),
    ],
)
def test_parse_grid_matches(text, expected):
    assert parse_grid(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "open Paint",
        "что на экране?",
        "раздели яблоко",
        "tile 1x1",
        "нарисуй домик 2x2",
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
