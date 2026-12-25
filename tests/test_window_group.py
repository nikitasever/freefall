import asyncio
import sys
import threading
from unittest.mock import AsyncMock

import pytest

from freefall.act import window_group as group, window_grid as grid
from freefall.config import Config
from freefall.live.intent36 import route
from freefall.server.session import Session


@pytest.mark.parametrize("count", (2, 4, 6, 8, 9, 12))
def test_grid_language_and_nonoverlap(count):
    command = f"Разложи {count} окон и прокрути все окна вниз"
    kind, (spec, direction, steps, _) = route(command)
    assert (kind, spec.count, direction, steps) == ("window_scroll", count, 1, 1)
    rects = grid.grid_rects((-1577, 0, 0, 951), spec, gap=3)
    for i, (x, y, w, h) in enumerate(rects):
        assert -1577 <= x < x+w <= 0 and 0 <= y < y+h <= 951
        for a, b, c, d in rects[i+1:]:
            assert x+w <= a or a+c <= x or y+h <= b or b+d <= y


def test_no_guessing_or_negated_actions():
    for text in ("Не прокрути все окна", "Прокрути все окна 99 раз", "Пролистай окно", "Почему останови окно 3"):
        assert group.group_request(text) is None
    assert route("Останови окно 2") == ("window_stop", 2)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop commands")
def test_independent_tasks_and_stop(monkeypatch):
    async def case():
        session = Session(Config(provider="fake", decider="fake"))
        session.local = False
        session.consent = True
        session.modes = {"drive"}
        session.mode = "drive"
        session.emit = AsyncMock()
        handles = [901, 902, 903, 904]
        entered = set()
        release = threading.Event()

        def run(window, direction, steps, stop):
            entered.add(window)
            while not release.wait(.01):
                if stop.is_set():
                    return False, "cancel"
            return window != 903, "checked"

        monkeypatch.setattr(grid, "tile_windows", lambda spec: dict(ok=True, requested=4, hwnds=handles))
        monkeypatch.setattr(group.Window, "pin", staticmethod(int))
        monkeypatch.setattr(group, "scroll_window", run)
        try:
            result = await session.start("Разложи 4 окна и прокрути все окна")
            assert result["ok"]
            async with asyncio.timeout(3):
                while len(entered) < 4:
                    await asyncio.sleep(.01)
            keys = list(session.window_group.jobs)
            assert all(session.describe(session.tasks.get(k))["state"] == "active" for k in keys)
            assert (await session.start("Останови окно 2"))["ok"]
            assert set(session.window_group.jobs) == set(keys) - {keys[1]}
            assert session.stopped == {keys[1]}
            release.set()
            await asyncio.gather(*(job for _, _, job in session.window_group.jobs.values()))
            assert session.stopped == {keys[1], keys[2]}
            assert not session.window_group.jobs
            release.clear()
            assert (await session.start("Прокрути все окна параллельно"))["ok"]
            again = list(session.window_group.jobs)
            await session.stop()
            assert not session.window_group.jobs and set(again) <= session.stopped
        finally:
            release.set()
            await session.window_group.cancel()
            session.tasks.close()
    asyncio.run(case())


def test_named_slots_reject_ambiguity_and_do_not_launch():
    items = [(40, "YouTube - Microsoft Edge", "msedge.exe"), (30, "Домой", "explorer.exe")]
    action, (left, right, scroll) = route("Размести Проводник слева, YouTube справа и прокрути оба")
    assert action == "window_pair" and scroll
    assert group.named_handles((left, right), items) == [30, 40]
    assert group.named_handles((left, right), items + [(50, "YouTube", "chrome.exe")]) == []
    assert group.named_handles(("YouTube", "Edge"), items) == []
    assert group.named_handles(("Paint", "YouTube"), items) == []
    assert group.group_request("Не ставь Проводник слева, YouTube справа") is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows browser launcher")
def test_cancel_during_launch_never_tiles_unrelated_windows(monkeypatch):
    import subprocess
    import shutil
    stop = threading.Event()
    launches = []

    def launch(*args, **kwargs):
        launches.append(args)
        stop.set()

    monkeypatch.setattr(shutil, "which", lambda exe: "msedge.exe")
    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(grid, "_list_candidate_windows", lambda **kw: [(101, "Other")])
    monkeypatch.setattr(grid, "tile_windows", lambda *a, **kw: pytest.fail("unexpected move"))
    res = grid.launch_and_tile("https://example.org", grid.GridSpec(2, 2), cancelled=stop)
    assert not res["ok"] and res["error"] == "cancelled" and len(launches) == 1


def test_repeated_handle_is_not_a_valid_group():
    g = group.Group(None)
    g.bind(dict(ok=True, requested=2, hwnds=[1, 1]))
    assert not g.windows


def test_language_for_two_and_four():
    assert grid.parse_grid("Расположи два окна рядом") == grid.GridSpec(2, 1)
    assert grid.parse_grid("Размести четыре окна сеткой") == grid.GridSpec(2, 2)


def test_pick_scroll_candidate_prefers_document_and_largest_area():
    items = [
        (50033, 900_000, "outer_pane"),
        (50030, 600_000, "doc_content"),
        (50008, 100_000, "small_list"),
    ]
    assert group.pick_scroll_candidate(items) == "doc_content"
    assert group.pick_scroll_candidate([(50033, 100, "a"), (50033, 500, "b")]) == "b"
    assert group.pick_scroll_candidate([]) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows WM_MOUSEWHEEL fallback")
def test_wheel_scroll_fallback_verifies_pixels_and_rejects_noop_or_blank(monkeypatch):
    import sys as _sys
    from types import SimpleNamespace
    from PIL import Image, ImageDraw

    class _Win:
        hwnd = 42
        def ready(self):
            return True

    def _make_img(offset):
        im = Image.new("L", (96, 72), 20)
        d = ImageDraw.Draw(im)
        for y in range(offset, 72, 12):
            d.rectangle((6, y, 90, y + 4), fill=220)
        return im

    gui = SimpleNamespace(
        IsWindowVisible=lambda ch: True,
        GetClassName=lambda ch: "Chrome_RenderWidgetHostHWND",
        GetWindowRect=lambda ch: (0, 0, 800, 600),
        EnumChildWindows=lambda h, cb, _: cb(999, None),
    )
    monkeypatch.setitem(_sys.modules, "win32gui", gui)

    # 1. Moving pixels -> verified OK
    frames = iter([_make_img(0), _make_img(6), _make_img(6), _make_img(12)])
    ok, note = group._wheel_scroll_fallback(
        _Win(), 1, 2, threading.Event(),
        capture_fn=lambda h: next(frames),
        post_fn=lambda *a: 1,
        timeout_s=0.3,
    )
    assert ok and "проверено" in note and "2" in note

    # 2. Identical non-blank frames -> honest failure ("Нет движения")
    still = _make_img(0)
    ok2, note2 = group._wheel_scroll_fallback(
        _Win(), 1, 1, threading.Event(),
        capture_fn=lambda h: still,
        post_fn=lambda *a: 1,
        timeout_s=0.12,
    )
    assert not ok2 and "Нет движения" in note2

    # 3. Blank GPU-stalled frame -> honest failure ("не обновляет изображение")
    blank = Image.new("L", (96, 72), 255)
    ok3, note3 = group._wheel_scroll_fallback(
        _Win(), 1, 1, threading.Event(),
        capture_fn=lambda h: blank,
        post_fn=lambda *a: 1,
        timeout_s=0.12,
    )
    assert not ok3 and "не обновляет" in note3


@pytest.mark.skipif(sys.platform != "win32", reason="Windows foreground wheel fallback")
def test_fg_wheel_scroll_restores_focus_and_cursor(monkeypatch):
    import sys as _sys
    from types import SimpleNamespace
    from PIL import Image, ImageDraw

    class _Win:
        hwnd = 77
        cls = "Chrome_WidgetWin_1"
        def ready(self):
            return True

    def _img(offset):
        im = Image.new("L", (96, 72), 20)
        d = ImageDraw.Draw(im)
        for y in range(offset, 72, 12):
            d.rectangle((6, y, 90, y + 4), fill=220)
        return im

    events = []
    monkeypatch.setitem(_sys.modules, "win32gui", SimpleNamespace(IsWindow=lambda h: True))
    frames = iter([_img(0), _img(8)])
    ok, note = group._fg_wheel_scroll_fallback(
        _Win(), 1, 1, threading.Event(),
        capture_fn=lambda h: next(frames),
        wheel_fn=lambda x, y, d: (events.append(("wheel", x, y, d)), True)[1],
        get_fg=lambda: 11,
        set_fg=lambda h: events.append(("fg", h)),
        get_cursor=lambda: (50, 60),
        set_cursor=lambda x, y: events.append(("cur", x, y)),
        get_rect=lambda h: (100, 100, 900, 700),
        timeout_s=0.25,
    )
    assert ok and "браузер, проверено" in note
    assert events[0] == ("fg", 77)
    assert events[1][0] == "wheel" and events[1][3] < 0
    assert ("cur", 50, 60) in events
    assert events[-1] == ("fg", 11)
