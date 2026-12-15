"""Windows UI Automation reader/actor, tested on any host.

The COM calls themselves need a desktop session; what is pinned here is the
table conversion (screen rectangles -> frame pixels, indices preserved), the
stale-target comparison and the pattern dispatch, with `read_nodes` and the
pattern helpers replaced by fakes.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from freefall.act import uia
from freefall.config import Config
from freefall.elements import parse_table
from freefall.server.session import Session
from freefall.types import Frame


@pytest.fixture(autouse=True)
def windows(monkeypatch):
    monkeypatch.setattr(uia, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(uia, "_release", lambda ptr: None)  # fake handles in the tests


@pytest.fixture
def frame():
    return SimpleNamespace(width=100, height=50, seq=7)


def node(role="Button", name="Save", value="", rect=(110, 60, 50, 20), ptr=123):
    return uia.Node(role=role, name=name, value=value, enabled=True, rect=rect, ptr=ptr)


def test_table_payload_maps_screen_rects_to_frame_pixels(monkeypatch, frame):
    monkeypatch.setattr(uia, "region_for_app", lambda app: {"left": 100, "top": 50, "width": 200, "height": 100})
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node(value="On")])

    payload = uia.table_payload("Code", frame)

    assert payload is not None
    assert payload["table"] == "uia" and payload["frame_seq"] == 7 and payload["frame"] == [100, 50]
    el = payload["elements"][0]
    assert el["n"] == 1 and el["uia"] == 1 and el["uia_app"] == "Code"
    assert (el["x"], el["y"], el["w"], el["h"]) == (5, 5, 25, 10)
    assert el["uia_origin"] == [100, 50] and el["uia_scale"] == [0.5, 0.5]
    assert (el["role"], el["name"], el["value"]) == ("Button", "Save", "On")


def test_table_payload_keeps_indices_when_an_element_is_skipped(monkeypatch, frame):
    monkeypatch.setattr(uia, "region_for_app", lambda app: {"left": 0, "top": 0, "width": 100, "height": 50})
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [
        node(rect=(0, 0, 0, 0)),
        node(name="Search", rect=(10, 10, 20, 20)),
    ])

    payload = uia.table_payload("Code", frame)

    assert [e["n"] for e in payload["elements"]] == [2]
    assert payload["elements"][0]["name"] == "Search"


def test_table_payload_is_none_without_a_window(monkeypatch, frame):
    monkeypatch.setattr(uia, "region_for_app", lambda app: None)
    assert uia.table_payload("Missing", frame) is None


def test_table_payload_is_none_without_nodes(monkeypatch, frame):
    monkeypatch.setattr(uia, "region_for_app", lambda app: {"left": 0, "top": 0, "width": 10, "height": 10})
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [])
    assert uia.table_payload("Code", frame) is None


def test_act_refuses_a_changed_name(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node(name="Cancel")])
    expected = {"role": "Button", "name": "Save", "uia_origin": [100, 50], "uia_scale": [0.5, 0.5],
                "x": 5, "y": 5, "w": 25, "h": 10}

    assert uia.act("Code", 1, "el_press", expected=expected)[:2] == (False, "stale")


def test_act_refuses_an_element_that_moved(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node(rect=(310, 60, 50, 20))])
    expected = {"role": "Button", "name": "Save", "uia_origin": [100, 50], "uia_scale": [0.5, 0.5],
                "x": 5, "y": 5, "w": 25, "h": 10}

    assert uia.act("Code", 1, "el_press", expected=expected)[:2] == (False, "stale")


def test_act_reports_a_gone_element(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [])
    assert uia.act("Code", 1, "press")[:2] == (False, "gone")


def test_act_invokes_and_reports_the_pattern(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node()])
    monkeypatch.setattr(uia, "_invoke", lambda el: True)

    assert uia.act("Code", 1, "press") == (True, None, {"via": "invoke"})


def test_act_toggles_a_checkbox(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node(role="CheckBox")])
    monkeypatch.setattr(uia, "_invoke", lambda el: False)
    monkeypatch.setattr(uia, "_toggle", lambda el: True)

    assert uia.act("Code", 1, "press") == (True, None, {"via": "toggle"})


def test_act_falls_back_to_focus_then_reports_no_action(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node()])
    monkeypatch.setattr(uia, "_invoke", lambda el: False)
    monkeypatch.setattr(uia, "_toggle", lambda el: False)
    monkeypatch.setattr(uia, "_set_focus", lambda el: True)

    assert uia.act("Code", 1, "press") == (True, None, {"via": "focus"})

    monkeypatch.setattr(uia, "_set_focus", lambda el: False)
    assert uia.act("Code", 1, "press")[:2] == (False, "no_action")


def test_act_sets_the_value_with_the_value_pattern(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node(role="Text")])
    seen = []
    monkeypatch.setattr(uia, "_set_value", lambda el, text: seen.append(text) or True)

    assert uia.act("Code", 1, "type", "hello") == (True, None, {"via": "value"})
    assert seen == ["hello"]


def test_act_without_a_value_pattern_reports_it(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node(role="Text")])
    monkeypatch.setattr(uia, "_set_value", lambda el, text: False)

    assert uia.act("Code", 1, "type", "hello")[:2] == (False, "no_value")


def test_act_focus_uses_set_focus(monkeypatch):
    monkeypatch.setattr(uia, "read_nodes", lambda app, keep=False: [node()])
    monkeypatch.setattr(uia, "_set_focus", lambda el: True)
    assert uia.act("Code", 1, "focus") == (True, None, {"via": "focus"})


def test_session_reads_the_uia_table_for_app_capture(monkeypatch):
    payload = {
        "table": "uia",
        "frame_seq": 1,
        "frame": [100, 50],
        "elements": [{"n": 1, "role": "Button", "name": "Save", "x": 5, "y": 5, "w": 25, "h": 10,
                      "uia": 1, "uia_app": "Code", "uia_origin": [0, 0], "uia_scale": [1.0, 1.0]}],
    }
    monkeypatch.setattr(uia, "table_payload", lambda app, frame, region=None: payload)
    session = Session(Config(), None, target_app="Code", capture_mode="app")
    frame = session.ring.push(Frame(b"", 100, 50, 0.0))

    table = session._refresh_uia_table(frame)

    assert table is not None and table.source == "uia"
    assert session.elements.latest is table
    assert table.get(1)["uia_app"] == "Code"


def test_a_client_table_wins_over_the_uia_one(monkeypatch):
    monkeypatch.setattr(uia, "table_payload", lambda app, frame, region=None: pytest.fail("client table should win"))
    session = Session(Config(), None, target_app="Code", capture_mode="app")
    frame = session.ring.push(Frame(b"", 100, 50, 0.0))
    client = parse_table({"table": "c", "frame_seq": 1, "frame": [100, 50],
                          "elements": [{"n": 1, "role": "Button", "name": "Save", "x": 5, "y": 5,
                                        "w": 25, "h": 10}]})
    session.elements.put(client)

    assert session._refresh_uia_table(frame) is client
    assert session.elements.latest is client


def test_no_target_app_means_no_uia_table(monkeypatch):
    monkeypatch.setattr(uia, "table_payload", lambda app, frame, region=None: pytest.fail("must not enumerate"))
    session = Session(Config(), None)
    frame = session.ring.push(Frame(b"", 100, 50, 0.0))
    assert session._refresh_uia_table(frame) is None


def test_control_type_fallback_uses_the_ui_automation_ids():
    assert uia._CONTROL_TYPES[50004] == "Edit"
    assert uia._CONTROL_TYPES[50013] == "RadioButton"
    assert uia._CONTROL_TYPES[50020] == "Text"
    assert uia._CONTROL_TYPES[50029] == "DataItem"
    assert uia._CONTROL_TYPES[50038] == "Separator"


def test_property_lookup_uses_numeric_ids_and_decodes_variant_bool(monkeypatch):
    seen = []

    def fake_call(_el, slot, _restype, _argtypes, args):
        assert slot == 10
        seen.append(args[0])
        value = uia.ctypes.cast(args[1], uia.ctypes.POINTER(uia._VARIANT)).contents
        value.vt = 11
        value.value.boolVal = -1
        return 0

    monkeypatch.setattr(uia, "_call", fake_call)

    assert uia._get_property(123, uia.UIA_IS_PASSWORD_PROPERTY_ID) is True
    assert seen == [30019]


def test_process_id_property_decodes_the_uia_integer_variant(monkeypatch):
    def fake_call(_el, _slot, _restype, _argtypes, args):
        value = uia.ctypes.cast(args[1], uia.ctypes.POINTER(uia._VARIANT)).contents
        value.vt = 3
        value.value.lVal = 42
        return 0

    monkeypatch.setattr(uia, "_call", fake_call)

    assert uia._get_property(123, uia.UIA_PROCESS_ID_PROPERTY_ID) == 42


def test_password_or_unreadable_password_state_prunes_the_subtree(monkeypatch):
    children_called = []
    released = []
    monkeypatch.setattr(uia, "_is_password", lambda _el: None)
    monkeypatch.setattr(uia, "_children", lambda *_args: children_called.append(True) or [])
    monkeypatch.setattr(uia, "_release", released.append)

    monkeypatch.setattr(uia, "_get_property", lambda _el, property_id: 7 if property_id == uia.UIA_PROCESS_ID_PROPERTY_ID else None)
    assert uia._walk(123, 456, keep=False, target_pid=7) == []
    assert children_called == []
    assert released == [123]


def test_uia_walk_never_reads_foreign_process_children(monkeypatch):
    released = []
    monkeypatch.setattr(
        uia,
        "_get_property",
        lambda el, property_id: ({123: 7, 456: 8}.get(el) if property_id == uia.UIA_PROCESS_ID_PROPERTY_ID else None),
    )
    monkeypatch.setattr(uia, "_is_password", lambda _el: False)
    monkeypatch.setattr(uia, "_children", lambda _walker, el, _depth: [456] if el == 123 else [])
    monkeypatch.setattr(
        uia,
        "_describe",
        lambda el, keep, is_password=None: uia.Node("Button", str(el), "", True, (0, 0, 10, 10)),
    )
    monkeypatch.setattr(uia, "_release", released.append)

    nodes = uia._walk(123, 789, keep=False, target_pid=7)

    assert [node.name for node in nodes] == ["123"]
    assert released == [123, 456]


@pytest.mark.skipif(sys.platform != "win32", reason="requires real Windows UI Automation COM")
def test_real_windows_uia_com_automation_initializes():
    assert uia.available()
