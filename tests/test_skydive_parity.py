"""Unit tests for EchoGuard (#3), DPAPI SessionStore & TLS prewarm (#5)."""
from __future__ import annotations

import array
import asyncio
import math
import sys
from pathlib import Path

import pytest

from freefall.audio.cleanup import EchoGuard, _pcm_rms
from freefall.session_store import SessionStore, dpapi_protect, dpapi_unprotect, prewarm_tls


def _tone(amp: int, n: int = 480) -> bytes:
    samples = array.array("h", [int(amp * math.sin(2 * math.pi * 440 * i / 24000)) for i in range(n)])
    return samples.tobytes()


def test_echo_guard_suppresses_echo_and_passes_barge_in():
    eg = EchoGuard(24000, hangover_s=0.25, suppression_floor=0.06, double_talk_frames=2)
    speaker = _tone(12000)
    echo = _tone(2400)
    barge = _tone(14000)

    # Without playback, near-end speech passes untouched.
    assert _pcm_rms(eg.process(echo, now=0.0)) == pytest.approx(_pcm_rms(echo), rel=0.01)

    # During playback, weak echo is strongly attenuated so the assistant doesn't interrupt itself.
    eg.feed_farend(speaker, now=1.0)
    out_echo = eg.process(echo, now=1.02)
    assert _pcm_rms(out_echo) < _pcm_rms(echo) * 0.25
    assert eg.suppressed >= 1
    assert not eg.last_double_talk

    # Sustained loud user barge-in opens full gain cleanly.
    eg.process(barge, now=1.04)
    out_barge = eg.process(barge, now=1.06)
    assert eg.last_double_talk
    assert _pcm_rms(out_barge) > _pcm_rms(barge) * 0.75
    snap = eg.snapshot()
    assert snap["double_talk"] >= 1 and snap["frames"] >= 4


def test_dpapi_and_session_store_round_trip(tmp_path: Path):
    secret = b"sk-test-token-123456"
    sealed = dpapi_protect(secret)
    assert secret not in sealed
    assert dpapi_unprotect(sealed) == secret
    if sys.platform == "win32":
        assert sealed.startswith(b"DPAPI1")
        with pytest.raises(ValueError):
            dpapi_unprotect(b"RAW001plaintext")
    with pytest.raises(ValueError):
        dpapi_unprotect(b"BADHDR123")

    db_path = tmp_path / "freefall_state.sqlite3"
    store = SessionStore(db_path)
    try:
        store.start_session("s1", mode="drive", provider="gemini-live:test", ts=100.0)
        store.append_history("s1", "user", "Открой YouTube", ts=101.0)
        store.append_history("s1", "agent", "Открываю YouTube", ts=102.0)
        store.save_checkpoint("s1", seq=42, steering_rev=3, last_app="msedge.exe", note="ok", ts=103.0)
        store.put_secret("reservation_tok", secret, ts=104.0)
        store.end_session("s1", summary={"turns": 1}, ts=105.0)
    finally:
        store.close()

    reopened = SessionStore(db_path)
    try:
        hist = reopened.recent_history("s1")
        assert [h["role"] for h in hist] == ["user", "agent"]
        assert hist[0]["text"] == "Открой YouTube"
        ckpt = reopened.last_checkpoint("s1")
        assert ckpt["seq"] == 42 and ckpt["steering_rev"] == 3 and ckpt["last_app"] == "msedge.exe"
        assert reopened.get_secret("reservation_tok") == secret
        assert reopened.get_secret("missing") is None
    finally:
        reopened.close()


def test_prewarm_tls_handles_unreachable_host_cleanly():
    res = asyncio.run(prewarm_tls(("nonexistent.invalid",), timeout_s=0.5))
    assert len(res) == 1
    assert res[0]["host"] == "nonexistent.invalid"
    assert res[0]["ok"] is False
    assert "ms" in res[0]


def test_reserved_launcher_shortcut_and_release_before_type():
    from unittest.mock import AsyncMock
    from freefall.commands import parse_line
    from freefall.config import Config
    from freefall.safety.gate import SafetyGate
    from freefall.server.dispatch import WireSink
    from freefall.server.session import Session
    from freefall.types import Frame

    gate = SafetyGate()
    v = gate.rule_check(parse_line("press ctrl+shift+space"))
    assert v is not None and v.action == "deny" and "reserved" in v.reason
    # Normal combos are unaffected.
    assert gate.rule_check(parse_line("press ctrl+l")) is None

    async def case():
        s = Session(Config(decider="local", provider="fake:fixture"))
        s.mode, s.modes, s.consent, s.local = "drive", {"drive"}, True, False
        s.request = AsyncMock(return_value={"ok": True})
        sink = WireSink(s)
        sink.held.keys = ["control"]
        f = Frame(b"", 200, 200, s.clock.now(), meta={"display": 1})
        res = await sink.execute(parse_line('type "hello"'), f)
        assert res.error is not None and res.error.startswith("release_required:")
        s.request.assert_not_awaited()
        await s.close()

    asyncio.run(case())


def test_auto_perform_deduplicates_normalized_reply(monkeypatch):
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock
    from freefall.live import intent36
    from freefall.live.agent import LiveAgent

    async def case():
        s = NS(mode="drive", target_app=None, clock=NS(now=lambda: 10.0), emit=AsyncMock())
        a = LiveAgent(s, NS(name="gemini-live:test"), None, None)
        monkeypatch.setattr(intent36, "perform", AsyncMock(return_value={"ok": True, "note": "Прокручиваю страницу вниз."}))
        await a._auto_perform36(("scroll", -3), "Пролистай вниз")
        await a._auto_perform36(("scroll", -3), "Пролистай вниз")
        assert s.emit.await_count == 1
        assert a.last_reply == "прокручиваюстраницувниз"

    asyncio.run(case())
