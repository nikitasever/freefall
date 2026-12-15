"""Windows element lines: the centre-click fallback, tested on any host.

The brain has no UIA handle on Windows, so `press #N` / `focus #N` take the
same fallback the macOS client uses when an element has no AX action: click its
centre. `type #N "text"` clicks first, then types. These tests pin that
mapping, the frame bounds check and the unchanged macOS/Linux behaviour.
"""
from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from freefall.act import executor as executor_mod
from freefall.act import uia as uia_mod
from freefall.act.executor import Executor
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.types import DisplayGeometry, Frame

FRAME = Frame(b"", 128, 96, 0.0, display=DisplayGeometry(1, 0, 0, 256, 192, 1.0))


def table_for(element: dict):
    return SimpleNamespace(get=lambda n: element if n == 1 else None, table="t1")


def element(x=10, y=10, w=20, h=20, **kw):
    data = {"n": 1, "role": "AXButton", "title": "Save", "x": x, "y": y, "w": w, "h": h}
    data.update(kw)
    return data


class RecordingBackend:
    name = "recording"

    def __init__(self):
        self.posted = []

    def post(self, event):
        self.posted.append(event)


def test_press_clicks_the_element_centre(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)
    cmd = parse_line("press #1", elements=table_for(element()))

    res = asyncio.run(ex.execute(cmd, FRAME))

    assert res.error is None and res.injected
    assert [(e.kind, e.x, e.y) for e in backend.posted] == [
        ("mouse_move", 41.0, 41.0), ("mouse_down", 41.0, 41.0), ("mouse_up", 41.0, 41.0),
    ]


def test_focus_clicks_the_element_centre(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line("focus #1", elements=table_for(element())), FRAME))

    assert res.error is None and [e.kind for e in backend.posted] == ["mouse_move", "mouse_down", "mouse_up"]


def test_type_clicks_first_and_then_types(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)
    cmd = parse_line('type #1 "hello"', elements=table_for(element(role="AXTextField", title="Search")))

    res = asyncio.run(ex.execute(cmd, FRAME))

    assert res.error is None and res.injected
    assert [e.kind for e in backend.posted] == ["mouse_move", "mouse_down", "mouse_up", "unicode"]
    assert backend.posted[-1].text == "hello"


def test_dry_run_plans_the_click_without_posting_it(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=False)

    res = asyncio.run(ex.execute(parse_line("press #1", elements=table_for(element())), FRAME))

    assert res.error is None and not res.injected
    assert [e.kind for e in backend.posted] == ["mouse_move", "mouse_down", "mouse_up"]


def test_element_outside_the_frame_is_refused(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line("press #1", elements=table_for(element(x=200))), FRAME))

    assert res.error == "element is outside the frame" and backend.posted == []


def test_element_without_a_frame_is_refused(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    ex = Executor(RecordingBackend(), SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line("press #1", elements=table_for(element())), None))

    assert res.error == "no frame to locate the element"


def test_element_lines_still_need_a_client_outside_windows():
    if sys.platform == "win32":
        pytest.skip("this is the macOS/Linux behaviour")
    for live in (True, False):
        ex = Executor(RecordingBackend(), SessionClock(), live=live)
        res = asyncio.run(ex.execute(parse_line("press #1", elements=table_for(element())), FRAME))
        assert res.error == "element commands need a client with an element table"


def _uia_element(**kw):
    data = element(uia=1, uia_app="Code", uia_origin=[0, 0], uia_scale=[1.0, 1.0])
    data.update(kw)
    return data


def test_uia_invoke_replaces_the_centre_click(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    calls = []

    def fake_act(app, index, verb, text, expected):
        calls.append((app, index, verb, text))
        return True, None, {"via": "invoke"}

    monkeypatch.setattr(uia_mod, "act", fake_act)
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)
    cmd = parse_line("press #1", elements=table_for(_uia_element()))

    res = asyncio.run(ex.execute(cmd, FRAME))

    assert res.error is None and res.observed == {"via": "invoke"} and res.injected
    assert backend.posted == []
    assert calls == [("Code", 1, "press", "")]


def test_uia_value_pattern_sets_the_text_without_clicking(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    calls = []

    def fake_act(app, index, verb, text, expected):
        calls.append((app, index, verb, text))
        return True, None, {"via": "value"}

    monkeypatch.setattr(uia_mod, "act", fake_act)
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)
    cmd = parse_line('type #1 "hello"', elements=table_for(_uia_element(role="AXTextField")))

    res = asyncio.run(ex.execute(cmd, FRAME))

    assert res.error is None and res.observed == {"via": "value"}
    assert backend.posted == []
    assert calls == [("Code", 1, "type", "hello")]


def test_uia_stale_element_is_refused(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(uia_mod, "act", lambda *args: (False, "stale", None))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line("press #1", elements=table_for(_uia_element())), FRAME))

    assert res.error == "stale_target" and backend.posted == []


def test_uia_gone_element_is_refused(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(uia_mod, "act", lambda *args: (False, "gone", None))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line("press #1", elements=table_for(_uia_element())), FRAME))

    assert res.error == "element is gone" and backend.posted == []


def test_no_uia_pattern_falls_back_to_the_centre_click(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(uia_mod, "act", lambda *args: (False, "no_action", None))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line("press #1", elements=table_for(_uia_element())), FRAME))

    assert res.error is None and [e.kind for e in backend.posted] == ["mouse_move", "mouse_down", "mouse_up"]


def test_focus_without_a_uia_focus_action_is_an_error(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(uia_mod, "act", lambda *args: (False, "no_focus", None))
    backend = RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line("focus #1", elements=table_for(_uia_element())), FRAME))

    assert res.error == "element has no focus action" and backend.posted == []
