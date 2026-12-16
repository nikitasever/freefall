"""Tests for Google Gemini Decisions API (gemini-decision-2) and neural TTS (Gemini & OpenAI/ChatGPT)."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import wave

import httpx
import pytest

from freefall.audio.tts import AUDIO_RATE, GeminiTts, OpenAITts, audio_to_pcm24k, get_tts, resolve_tts_spec
from freefall.cli import _key_vendor
from freefall.config import Config
from freefall.decide import Question, get_decider
from freefall.decide.gemini_decisions import GeminiDecisions, resolve_model
from freefall.providers import _http
from freefall.server.session import HEADER, Session
from freefall.types import Frame


def _make_wav(frames: int = 240, rate: int = 24000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x10\x00" * (frames * channels))
    return buf.getvalue()


def test_google_decisions_spec_aliases_and_vendor():
    assert resolve_model("") == "gemini-decision-2"
    assert resolve_model("decision-2") == "gemini-decision-2"
    assert resolve_model("google-decision-2") == "gemini-decision-2"
    assert resolve_model("models/gemini-decision-2") == "gemini-decision-2"
    assert _key_vendor("google:gemini-decision-2") == "gemini"
    assert _key_vendor("gemini:decision-2") == "gemini"
    assert _key_vendor("google-decisions:gemini-decision-2") == "gemini"
    with pytest.raises(ValueError):
        resolve_model("gpt-6-luna")

    d = get_decider("google:gemini-decision-2", Config())
    assert isinstance(d, GeminiDecisions)
    assert d.name == "google:gemini-decision-2"


def test_google_decisions_multimodal_request_and_answers(monkeypatch):
    seen = {}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "answers": {
                    "risk": {"type": "noul", "noul": 0.88, "confidence": 0.91},
                    "route": {
                        "type": "choice",
                        "choice": "confirm",
                        "probabilities": {"allow": 0.1, "confirm": 0.85, "deny": 0.05},
                        "confidence": 0.85,
                    },
                    "sev": {
                        "type": "score",
                        "score": 1.6,
                        "probabilities": {"0": 0.1, "1": 0.2, "2": 0.7},
                        "confidence": 0.74,
                    },
                }
            }

    class FakeClient:
        async def post(self, url, *, json=None, headers=None, timeout=None):
            seen["url"] = url
            seen["body"] = json
            seen["headers"] = headers
            return FakeResp()

    monkeypatch.setattr(_http, "client", lambda base_url: FakeClient())
    import freefall.decide.gemini_decisions as gd_mod
    monkeypatch.setattr(gd_mod, "client", lambda base_url: FakeClient())

    d = GeminiDecisions(api_key="AQ.test-key", base_url="https://generativelanguage.googleapis.com/v1beta")
    qs = [
        Question("risk", "predicate", "Is it risky?"),
        Question("route", "choice", "Pick action", options=["allow", "confirm", "deny"]),
        Question("sev", "score", "Severity", levels=3),
    ]
    frame = Frame(b"jpg-bytes", 64, 64, 1.0)
    ans = asyncio.run(d.decide(qs, text="click Send", images=[frame], state={"mode": "drive"}))

    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/decisions"
    assert seen["headers"]["x-goog-api-key"] == "AQ.test-key"
    assert seen["body"]["model"] == "gemini-decision-2"
    assert seen["body"]["questions"]["route"]["criteria"] == {"allow": "allow", "confirm": "confirm", "deny": "deny"}
    assert len(seen["body"]["questions"]["sev"]["criteria"]) == 3
    assert any(p.get("type") == "image" and "data" in p and p.get("mime_type") == frame.mime for p in seen["body"]["input"])
    assert all("type" in p for p in seen["body"]["input"])

    assert ans[0].probability == pytest.approx(0.88)
    assert ans[1].choice == "confirm"
    assert ans[1].probabilities["confirm"] == pytest.approx(0.85)
    assert ans[2].score == pytest.approx(1.6)


def test_tts_resolution_prefers_gemini_then_openai_then_none(monkeypatch):
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    cfg = Config()
    assert resolve_tts_spec("auto", cfg) is None
    assert get_tts("local", cfg) is None

    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    tts_oa = get_tts("auto", cfg)
    assert isinstance(tts_oa, OpenAITts)
    assert tts_oa.voice == "coral"

    monkeypatch.setenv("GEMINI_API_KEY", "AQ.gemini")
    tts_gm = get_tts("auto", cfg)
    assert isinstance(tts_gm, GeminiTts)
    assert tts_gm.voice == "Kore"

    tts_puck = get_tts("gemini:Puck", cfg)
    assert isinstance(tts_puck, GeminiTts) and tts_puck.voice == "Puck"

    tts_chatgpt = get_tts("chatgpt:marin", cfg)
    assert isinstance(tts_chatgpt, OpenAITts) and tts_chatgpt.voice == "marin"


def test_audio_to_pcm24k_handles_wav_and_resamples():
    wav24 = _make_wav(frames=240, rate=24000, channels=1)
    pcm = audio_to_pcm24k(wav24, "audio/wav")
    assert len(pcm) == 240 * 2

    wav16_stereo = _make_wav(frames=160, rate=16000, channels=2)
    pcm2 = audio_to_pcm24k(wav16_stereo, "audio/wav")
    assert len(pcm2) == 240 * 2


def test_gemini_tts_synthesize_and_session_streams_voice_out(monkeypatch):
    wav_bytes = _make_wav(frames=480, rate=AUDIO_RATE, channels=1)
    b64 = base64.b64encode(wav_bytes).decode("ascii")

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "candidates": [
                    {"content": {"parts": [{"inlineData": {"mimeType": "audio/wav", "data": b64}}]}}
                ]
            }

    class FakeClient:
        async def post(self, url, *, json=None, headers=None, timeout=None):
            return FakeResp()

    import freefall.audio.tts as tts_mod
    monkeypatch.setattr(tts_mod, "client", lambda base_url: FakeClient())
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.gemini")

    class FakeWS:
        def __init__(self):
            self.sent = []

        async def send(self, msg):
            self.sent.append(msg)

    async def run():
        ws = FakeWS()
        cfg = Config(provider="fake:demo", decider="local", tts="gemini:gemini-3.8-flash-lite-tts:Puck")
        s = Session(cfg, ws)
        s.capabilities.add("voice.out")
        s.start_tts("Привет!")
        assert s.tts_job is not None
        await s.tts_job
        binary = [m for m in ws.sent if isinstance(m, (bytes, bytearray))]
        assert binary
        kind, _ts, _seq = HEADER.unpack_from(binary[0])
        assert kind == 3  # MEDIA_VOICE_OUT
        total_pcm = sum(len(b) - HEADER.size for b in binary)
        assert total_pcm == 480 * 2

    asyncio.run(run())


def test_instant_russian_open_and_windows_alias_resolution():
    import sys
    from freefall import instant
    from freefall.act import open_win

    assert instant.match("открой браузер") == instant.Intent("open", text="браузер")
    assert instant.match("открой браузер и найди погоду") is None

    if sys.platform == "win32":
        resolved = open_win.resolve_open("браузер")
        assert resolved is not None
