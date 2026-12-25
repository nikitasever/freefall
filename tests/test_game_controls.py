"""Tests for 3D game controls (relative look, validation, prompt, anti-cheat safety)."""
from __future__ import annotations

import pytest

from freefall.act.events import HeldState, plan_events
from freefall.brain.prompt import system_prompt
from freefall.commands import Command, Rejected, parse_line
from freefall.safety.gate import SafetyGate


@pytest.mark.parametrize(
    "line,dx,dy",
    [
        ("look 120 -45", 120, -45),
        ("look_rel -60 0", -60, 0),
        ("camera 0 90", 0, 90),
    ],
)
def test_look_parses_and_plans_relative_delta(line: str, dx: int, dy: int):
    cmd = parse_line(line)
    assert isinstance(cmd, Command)
    assert cmd.verb == "look"
    assert cmd.args == {"dx": dx, "dy": dy}
    evs = plan_events(cmd, None, HeldState())
    assert len(evs) == 1
    assert evs[0].kind == "mouse_delta"
    assert (evs[0].dx, evs[0].dy) == (dx, dy)
    assert "mouse_delta" in evs[0].describe()


@pytest.mark.parametrize("line", ["look 0 0", "look 1500 0", "look 0 -1201", "look 10"])
def test_look_rejects_zero_or_excessive_deltas(line: str):
    cmd = parse_line(line)
    assert isinstance(cmd, Rejected)


@pytest.mark.parametrize(
    "line",
    ['open "Cheat Engine"', 'open "ArtMoney"', 'open "x64dbg"', 'open "Process Hacker"'],
)
def test_cheat_and_memory_tools_require_confirmation(line: str):
    gate = SafetyGate(decider=None, live=False, confirmations=True)
    verdict = gate.rule_check(parse_line(line))
    assert verdict is not None and verdict.action == "confirm"


@pytest.mark.parametrize(
    "line",
    ['open "Minecraft"', 'open "Grand Theft Auto V"', 'open "Cyberpunk 2077"', 'open "DCS World"'],
)
def test_legitimate_games_allowed(line: str):
    gate = SafetyGate(decider=None, live=False, confirmations=True)
    assert gate.rule_check(parse_line(line)) is None


def test_windows_prompt_documents_game_controls():
    p = system_prompt()
    assert "look DX DY" in p
    assert "scan codes" in p
