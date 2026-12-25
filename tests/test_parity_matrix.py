"""Unit tests covering Skydive parity-matrix additions: TTFA telemetry, multi-endpoint probe, and adaptive FPS."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import health66  # noqa: E402
from freefall.clock import ActionTiming  # noqa: E402
from freefall.live.agent import LiveAgent  # noqa: E402
from freefall.server.session import summarize_timings  # noqa: E402


def test_summarize_timings_privacy_safe_ttfa_and_verify():
    timings = [
        ActionTiming(
            turn=1,
            index=0,
            command='type "SECRET_PASSWORD_DO_NOT_LOG"',
            frame_t=10.0,
            request_t=10.05,
            dispatched_t=10.45,
            feedback_t=10.65,
        ),
        ActionTiming(
            turn=1,
            index=1,
            command="click 10 20",
            request_t=11.0,
            dispatched_t=11.2,
            feedback_t=11.5,
            extra={"error": "not_found"},
        ),
    ]
    stats = summarize_timings(timings)
    assert stats == {"first_action_ms": 450.0, "verify_ms": 500.0, "errors_count": 1}
    assert "SECRET_PASSWORD" not in repr(stats)
    assert summarize_timings([]) == {"first_action_ms": None, "verify_ms": None, "errors_count": 0}


def test_health66_all_endpoints_handles_mixed_results(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:10808")

    def fake_probe(url: str) -> str:
        if "openrouter" in url:
            raise TimeoutError("proxy timeout")
        return f"{url.split('//', 1)[1]} · 142 ms"

    ok, report = health66.all_endpoints(probe=fake_probe)
    assert ok is True
    assert "Proxy · configured" in report
    assert "Gemini API · generativelanguage.googleapis.com · 142 ms" in report
    assert "OpenRouter · Ошибка / Failed · TimeoutError" in report
    assert "OpenAI API · api.openai.com · 142 ms" in report


def test_health66_all_endpoints_false_when_all_fail(monkeypatch):
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
        monkeypatch.delenv(key, raising=False)

    def fail_probe(url: str) -> str:
        raise OSError("offline")

    ok, report = health66.all_endpoints(probe=fail_probe)
    assert ok is False
    assert "direct / напрямую" in report


def test_live_agent_adaptive_frame_gap():
    now = [100.0]
    sess = NS(clock=NS(now=lambda: now[0]))
    backend = NS(name="gemini-live:gemini-4-live", model="gemini-4-live", max_fps=2.0, audio_rate=16000, prefers_crops=False)
    agent = LiveAgent(sess, backend, None, None, idle_gap_s=3.0, busy_hold_s=4.0)
    # Idle -> throttled to idle_gap_s
    assert agent.frame_gap() == 3.0
    # Voice activity -> full backend rate (0.5 s)
    agent.last_voice_t = 99.8
    assert agent.frame_gap() == 0.5
    # After voice + tool hold expire -> back to idle
    now[0] = 105.0
    assert agent.frame_gap() == 3.0
    # Tool activity -> full rate during busy_hold_s
    agent.last_tool_t = 104.0
    assert agent.frame_gap() == 0.5
