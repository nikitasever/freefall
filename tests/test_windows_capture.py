"""Windows per-app capture: window geometry and the mss crop, tested on any host.

The Win32 enumeration itself needs a desktop session; what is pinned here is the
rectangle handed to mss, the window matching order, the backend selection and
the fail-closed rule in `Session._capture_region`.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from freefall import cli
from freefall.capture import backends
from freefall.capture import windows as win_capture
from freefall.config import Config
from freefall.types import DisplayGeometry
from freefall.cli import _app_capture_region, _capture_region_from_args, build_parser
from freefall.server import session as session_mod


class FakeMSS:
    calls: list[dict] = []

    def __init__(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def grab(self, region):
        FakeMSS.calls.append(dict(region))
        width, height = region["width"], region["height"]
        # A flat mid-grey frame, so a masked rectangle is visible as black.
        return SimpleNamespace(size=(width, height), bgra=bytes([0x7F]) * (width * height * 4))


@pytest.fixture
def fake_mss(monkeypatch):
    FakeMSS.calls = []
    monkeypatch.setitem(sys.modules, "mss", SimpleNamespace(MSS=FakeMSS))
    return FakeMSS


DISPLAY = DisplayGeometry(1, 0, 0, 256, 192, 1.0)


def test_region_matches_the_window_edges():
    window = win_capture.Window(pid=7, title="Editor", left=10, top=20, right=110, bottom=70)
    assert win_capture.region_for(window) == {"left": 10, "top": 20, "width": 100, "height": 50}


def test_window_for_app_prefers_the_process_name(monkeypatch):
    monkeypatch.setattr(win_capture, "_exe_name", lambda pid: "chrome.exe" if pid == 11 else "other.exe")
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(11, "A page", 0, 0, 800, 600),
        win_capture.Window(12, "chrome - shopping", 0, 0, 400, 300),
    ])
    assert win_capture.window_for_app("chrome").pid == 11


def test_window_for_app_accepts_a_full_exe_name(monkeypatch):
    monkeypatch.setattr(win_capture, "_exe_name", lambda pid: "chrome.exe" if pid == 11 else "other.exe")
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(11, "A page", 0, 0, 800, 600),
    ])
    assert win_capture.window_for_app("chrome.exe").pid == 11


def test_window_for_app_falls_back_to_the_title(monkeypatch):
    monkeypatch.setattr(win_capture, "_exe_name", lambda pid: "other.exe")
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(12, "chrome - shopping", 0, 0, 400, 300),
    ])
    assert win_capture.window_for_app("chrome").pid == 12


def test_window_for_app_can_match_a_pid(monkeypatch):
    monkeypatch.setattr(win_capture, "_exe_name", lambda pid: "other.exe")
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(12, "first", 0, 0, 400, 300),
        win_capture.Window(12, "second", 0, 0, 900, 700),
    ])
    assert win_capture.window_for_app("anything", pid=12).title == "second"


def test_region_for_app_is_none_without_a_window(monkeypatch):
    monkeypatch.setattr(win_capture, "list_windows", lambda: [])
    assert win_capture.region_for_app("missing") is None


def test_mss_backend_crops_to_the_given_region(fake_mss):
    backend = backends.MSSBackend({"left": 5, "top": 6, "width": 40, "height": 30})
    image = backend.grab(DISPLAY, max_edge=1280)
    assert image.size == (40, 30)
    assert fake_mss.calls == [{"left": 5, "top": 6, "width": 40, "height": 30}]


def test_mss_backend_re_resolves_a_callable_region(fake_mss):
    windows = [{"left": 1, "top": 1, "width": 10, "height": 10},
               {"left": 9, "top": 9, "width": 20, "height": 20}]
    backend = backends.MSSBackend(lambda: windows.pop(0))
    assert backend.grab(DISPLAY, max_edge=1280).size == (10, 10)
    assert backend.grab(DISPLAY, max_edge=1280).size == (20, 20)
    assert fake_mss.calls == [
        {"left": 1, "top": 1, "width": 10, "height": 10},
        {"left": 9, "top": 9, "width": 20, "height": 20},
    ]


def test_mss_backend_without_a_region_grabs_the_display(fake_mss):
    backend = backends.MSSBackend()
    image = backend.grab(DISPLAY, max_edge=1280)
    assert image.size == (256, 192)


def test_empty_region_is_an_error(fake_mss):
    backend = backends.MSSBackend({"left": 0, "top": 0, "width": 0, "height": 10})
    with pytest.raises(backends.CaptureError, match="empty capture region"):
        backend.grab(DISPLAY, max_edge=1280)


def test_make_backend_crops_on_windows(fake_mss, monkeypatch):
    monkeypatch.setattr(backends, "sys", SimpleNamespace(platform="win32"))
    region = {"left": 1, "top": 2, "width": 30, "height": 20}
    backend = backends.make_backend("auto", None, region=region)
    assert isinstance(backend, backends.MSSBackend)
    assert backend._region == region


def test_exclude_app_is_still_refused_with_a_crop(fake_mss, monkeypatch):
    monkeypatch.setattr(backends, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(backends.CaptureError, match="requires macOS"):
        backends.make_backend("auto", ["com.example.app"], region={"left": 0, "top": 0, "width": 10, "height": 10})


def test_capture_region_follows_the_capture_mode(monkeypatch):
    monkeypatch.setattr(session_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(win_capture, "region_for_app", lambda app, pid=None: {"left": 1, "top": 2, "width": 3, "height": 4})
    session = session_mod.Session(Config(), None)
    session.target_app = "FixtureApp"

    session.capture_mode = "app"
    assert session._capture_region() == {"left": 1, "top": 2, "width": 3, "height": 4}
    assert session._capture_window_region() == session._capture_region

    session.capture_mode = "screen"
    assert session._capture_region() is None
    assert session._capture_window_region() is None

    session.capture_mode = "app"
    session.target_app = None
    assert session._capture_region() is None
    assert session._capture_window_region() is None


def test_app_capture_fails_closed_when_the_window_is_gone(monkeypatch):
    monkeypatch.setattr(session_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(win_capture, "region_for_app", lambda app, pid=None: None)
    session = session_mod.Session(Config(), None)
    session.target_app = "Gone"
    session.capture_mode = "app"

    with pytest.raises(backends.CaptureError, match="refusing full-screen capture"):
        session._capture_region()


def test_no_crop_without_a_target_on_other_platforms(monkeypatch):
    monkeypatch.setattr(session_mod, "sys", SimpleNamespace(platform="darwin"))
    session = session_mod.Session(Config(), None)
    session.target_app = "FixtureApp"
    session.capture_mode = "app"
    assert session._capture_region() is None


def test_capture_app_flag_is_parsed():
    assert build_parser().parse_args(["run", "--capture-app", "Code"]).capture_app == "Code"
    assert not build_parser().parse_args(["run"]).capture_app
    assert build_parser().parse_args(["bench", "capture", "--capture-app", "Code"]).capture_app == "Code"
    assert build_parser().parse_args(["serve", "--capture-app", "Code"]).capture_app == "Code"


def test_python_capture_ignores_minimized_and_cloaked_windows(monkeypatch):
    monkeypatch.setattr(win_capture, "_exe_name", lambda _pid: "code.exe")
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(10, "Code", 0, 0, 1000, 800, minimized=True),
        win_capture.Window(11, "Code", 0, 0, 500, 400, cloaked=True),
        win_capture.Window(12, "Code", 0, 0, 300, 200),
    ])

    assert win_capture.window_for_app("code").pid == 12


def test_explicit_capture_pid_never_falls_back_to_another_window(monkeypatch):
    monkeypatch.setattr(win_capture, "_exe_name", lambda _pid: "code.exe")
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(11, "Code", 0, 0, 500, 400),
    ])

    assert win_capture.window_for_app("code", pid=99) is None


def test_windows_doctor_probes_default_microphone_without_opening_it(monkeypatch):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    sd = SimpleNamespace(
        query_devices=lambda **kwargs: {"name": "Mic", "max_input_channels": 1, "default_samplerate": 48000},
        RawInputStream=lambda **kwargs: pytest.fail("doctor must not open the microphone by default"),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", sd)

    row = next(row for row in cli._perm_checks_windows() if row[0] == "Microphone")

    assert row == ("Microphone", "ok", "default input found at 48000 Hz; use --check-microphone to test access")


def test_windows_doctor_can_explicitly_test_microphone_access(monkeypatch):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    seen = {}

    class FakeStream:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    sd = SimpleNamespace(
        query_devices=lambda **kwargs: {"max_input_channels": 1, "default_samplerate": 44100},
        RawInputStream=FakeStream,
        sleep=lambda ms: seen.update({"sleep": ms}),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", sd)

    row = next(row for row in cli._perm_checks_windows(check_microphone=True) if row[0] == "Microphone")

    assert row == ("Microphone", "ok", "opened default input at 44100 Hz for 100 ms; audio discarded")
    assert seen["samplerate"] == 44100 and seen["sleep"] == 100


def test_capture_app_region_comes_from_the_window_lookup(monkeypatch):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(win_capture, "region_for_app", lambda app, pid=None: {"left": 1, "top": 2, "width": 3, "height": 4})
    assert _app_capture_region("Code") == (True, {"left": 1, "top": 2, "width": 3, "height": 4})


def test_capture_app_region_is_none_when_the_window_is_gone(monkeypatch):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(win_capture, "region_for_app", lambda app, pid=None: None)
    assert _app_capture_region("Code") == (True, None)


def test_capture_app_region_provider_tracks_window_and_fails_closed(monkeypatch):
    regions = [
        {"left": 1, "top": 2, "width": 3, "height": 4},
        {"left": 5, "top": 6, "width": 7, "height": 8},
        None,
    ]
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(win_capture, "region_for_app", lambda app, pid=None: regions.pop(0))
    provider = cli._app_capture_region_provider("Code")

    assert provider() == {"left": 1, "top": 2, "width": 3, "height": 4}
    assert provider() == {"left": 5, "top": 6, "width": 7, "height": 8}
    with pytest.raises(backends.CaptureError, match="refusing full-screen capture"):
        provider()


def test_capture_app_is_unsupported_off_windows(monkeypatch):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="darwin"))
    assert _app_capture_region("Code") == (False, None)


def test_capture_region_from_args_is_a_no_op_without_the_flag():
    assert _capture_region_from_args(SimpleNamespace(capture_app="")) == (True, None)


# ---------------------------------------------------------------- occlusion


def test_occluders_are_the_foreign_windows_layered_over_the_target(monkeypatch):
    target = win_capture.Window(20, "Editor", 100, 100, 300, 300)
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(1, "Popup", 150, 150, 250, 250),          # on top, overlaps
        win_capture.Window(2, "Elsewhere", 400, 400, 500, 500),      # on top, no overlap
        win_capture.Window(20, "Editor palette", 120, 120, 140, 140),  # same process
        target,
        win_capture.Window(3, "Behind", 0, 0, 1000, 1000),          # below: hidden by target
    ])
    assert win_capture.occluders_for(target) == [(150, 150, 100, 100)]


def test_occluders_are_clipped_to_the_targets_rectangle(monkeypatch):
    target = win_capture.Window(20, "Editor", 100, 100, 300, 300)
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(1, "Fullscreen", 0, 0, 1000, 1000),
        target,
    ])
    assert win_capture.occluders_for(target) == [(100, 100, 200, 200)]


def test_occluders_over_mask_rather_than_leak_when_z_order_is_unknown(monkeypatch):
    target = win_capture.Window(20, "Editor", 100, 100, 300, 300)
    # The target has vanished from the enumeration, so nothing tells us which
    # of these is on top. Masking too much is fine; leaking is not.
    monkeypatch.setattr(win_capture, "list_windows", lambda: [
        win_capture.Window(1, "Unknown layer", 120, 120, 140, 140),
    ])
    assert win_capture.occluders_for(target) == [(120, 120, 20, 20)]


def test_the_capture_mask_blacks_out_occluders_inside_the_crop(fake_mss, monkeypatch):
    monkeypatch.setattr(backends, "sys", SimpleNamespace(platform="win32"))
    backend = backends.make_backend(
        "mss",
        [],
        region={"left": 10, "top": 10, "width": 100, "height": 100},
        # Screen rect x 30..50, y 30..40 becomes image rect x 20..40, y 20..30.
        mask=lambda: [(30, 30, 20, 10)],
    )
    img = backend.grab(DISPLAY, 1000)
    assert img.size == (100, 100)
    grey, black = (127, 127, 127), (0, 0, 0)
    assert img.getpixel((0, 0)) == grey
    assert img.getpixel((20, 20)) == black
    assert img.getpixel((39, 29)) == black
    assert img.getpixel((40, 20)) == grey
    assert img.getpixel((20, 30)) == grey


def test_the_capture_mask_is_clipped_to_the_captured_rectangle(fake_mss, monkeypatch):
    monkeypatch.setattr(backends, "sys", SimpleNamespace(platform="win32"))
    backend = backends.make_backend(
        "mss",
        [],
        region={"left": 10, "top": 10, "width": 100, "height": 100},
        mask=lambda: [(0, 0, 30, 30)],
    )
    img = backend.grab(DISPLAY, 1000)
    # Overlaps the crop at image x 0..20, y 0..20 and must not touch the rest.
    assert img.getpixel((0, 0)) == (0, 0, 0)
    assert img.getpixel((19, 19)) == (0, 0, 0)
    assert img.getpixel((20, 0)) == (127, 127, 127)
    assert img.getpixel((0, 20)) == (127, 127, 127)


def test_a_crop_without_a_mask_stays_untouched(fake_mss, monkeypatch):
    monkeypatch.setattr(backends, "sys", SimpleNamespace(platform="win32"))
    backend = backends.make_backend(
        "mss", [], region={"left": 10, "top": 10, "width": 40, "height": 40}
    )
    img = backend.grab(DISPLAY, 1000)
    assert img.getpixel((20, 20)) == (127, 127, 127)
