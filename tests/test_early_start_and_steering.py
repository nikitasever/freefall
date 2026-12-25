"""Tests for early-start false-trigger safety, mid-task steering, and voice<->text switching."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace as NS

import pytest

from freefall.brain.loop import Brain
from freefall.live import intent36
from freefall.live.agent import LiveAgent
from freefall.live.base import LiveEvent


@pytest.mark.parametrize(
    "partial_or_negated",
    [
        "",
        "открой",
        "закрой",
        "поставь",
        "удали",
        "подожди",
        "не открывай youtube",
        "не запускай браузер",
        "не ставь на паузу",
        "не закрывай окно",
        "открой пожалуйста",
        "можешь",
        "стоп нет подожди",
    ],
)
def test_early_start_blocks_incomplete_and_negated_utterances(partial_or_negated: str):
    assert intent36.route(partial_or_negated) is None, f"False early trigger for: {partial_or_negated!r}"


def test_brain_steer_redirects_without_losing_context():
    logged = []
    loop = object.__new__(Brain)
    loop.transcript = ["нарисуй домик"]
    loop.feedback = []
    loop.task = "нарисуй домик"
    loop.interrupted = asyncio.Event()
    loop._log = lambda kind, **kw: logged.append((kind, kw))

    assert loop.steer("") is False
    assert loop.steer("крышу сделай синей") is True
    assert loop.interrupted.is_set()
    assert "нарисуй домик" in loop.task
    assert "крышу сделай синей" in loop.task
    assert any("keep completed progress" in f for f in loop.feedback)
    assert logged == [("steer", {"length": len("крышу сделай синей")})]


def test_live_agent_interleaved_voice_and_text_events():
    events_emitted = []

    async def _emit(kind, **kw):
        events_emitted.append((kind, kw))

    async def _noop(*a, **k):
        return None

    sess = NS(
        clock=NS(now=lambda: 10.0),
        emit=_emit,
        emit_media=_noop,
    )
    backend = NS(
        name="fake:live",
        model="fake-live",
        max_fps=1.0,
        audio_rate=16000,
        prefers_crops=False,
    )
    agent = LiveAgent(sess, backend, None, None)

    async def _run():
        await agent._on_event(LiveEvent(kind="activity", active=True))
        await agent._on_event(LiveEvent(kind="interrupted"))
        await agent._on_event(LiveEvent(kind="activity", active=False))
        agent.agent_text = "Готово."
        await agent._on_event(LiveEvent(kind="turn_complete"))

    asyncio.run(_run())
    assert agent.metrics.interrupts == 1
    assert any(k == "live.activity" and kw.get("interrupted") is True for k, kw in events_emitted)
    assert any(k == "live.transcript" and kw.get("role") == "agent" and kw.get("final") is True for k, kw in events_emitted)
