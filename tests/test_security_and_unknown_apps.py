"""Regression tests for P0 high-risk open guard, vague clarification, and new app aliases."""
from __future__ import annotations

import pytest

from freefall.act.window_grid import clarify_if_vague
from freefall.commands import parse_line
from freefall.live import intent36
from freefall.safety.gate import SafetyGate


@pytest.mark.parametrize(
    "line",
    [
        'open "AnyDesk"',
        'open "RustDesk"',
        'open "TeamViewer"',
        'open "RuDesktop"',
        'open "AOMEI Partition Assistant"',
        'open "MiniTool Partition Wizard"',
        'open "regedit"',
        'open "diskpart"',
        'open "Анидеск"',
    ],
)
def test_high_risk_apps_always_require_confirmation(line: str):
    gate = SafetyGate(decider=None, live=False, confirmations=True)
    cmd = parse_line(line)
    verdict = gate.rule_check(cmd)
    assert verdict is not None, f"expected confirm rule for {line}"
    assert verdict.action == "confirm"


@pytest.mark.parametrize(
    "line",
    [
        'open "Blender"',
        'open "7-Zip"',
        'open "WinRAR"',
        'open "VLC"',
        'open "OBS Studio"',
        'open "Wireshark"',
    ],
)
def test_ordinary_apps_are_not_blocked_by_high_risk_open(line: str):
    gate = SafetyGate(decider=None, live=False, confirmations=True)
    cmd = parse_line(line)
    assert gate.rule_check(cmd) is None


def test_vague_kill_extra_asks_to_clarify():
    q = clarify_if_vague("убей лишнее")
    assert q is not None
    assert "Уточните" in q


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("открой блендер плз", ("open", "Blender")),
        ("открой влс", ("open", "VLC")),
        ("открой обс пожалуйста", ("open", "OBS Studio")),
        ("открой 7-зип", ("open", "7-Zip")),
        ("открой винрар", ("open", "WinRAR")),
        ("открой вайршарк", ("open", "Wireshark")),
        ("открой яндекс браузер", ("open", "Yandex")),
        ("открой обсидиан", ("open", "Obsidian")),
        ("не открывай блендер", None),
    ],
)
def test_new_app_aliases_and_polite_filler(phrase: str, expected):
    assert intent36.route(phrase) == expected
