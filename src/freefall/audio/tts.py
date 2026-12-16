"""Neural text-to-speech providers (Gemini TTS & OpenAI/ChatGPT TTS) -> 24 kHz PCM16LE."""
from __future__ import annotations

import array
import base64
import io
import os
import re
import wave
from typing import Protocol

import httpx

from ..config import Config, split_spec
from ..live.base import resample_pcm16
from ..providers._http import client

AUDIO_RATE = 24_000
DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-lite-tts"
DEFAULT_GEMINI_VOICE = "Kore"
DEFAULT_OPENAI_TTS_MODEL = "gpt-4o-mini-tts"
DEFAULT_OPENAI_VOICE = "coral"
MAX_SPEECH_CHARS = 500


def clean_speech_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= MAX_SPEECH_CHARS:
        return cleaned
    clipped = cleaned[:MAX_SPEECH_CHARS].rsplit(" ", 1)[0].strip()
    return (clipped or cleaned[:MAX_SPEECH_CHARS]) + "..."


def audio_to_pcm24k(raw: bytes, mime_type: str = "audio/wav") -> bytes:
    """Decode WAV or raw PCM payload into 24 kHz mono signed 16-bit PCM16LE."""
    if not raw:
        return b""
    mime = (mime_type or "").lower()
    if raw[:4] == b"RIFF" or "wav" in mime:
        with wave.open(io.BytesIO(raw), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
        if width != 2:
            raise ValueError(f"unsupported WAV sample width {width * 8}-bit")
        pcm = _downmix_mono(frames, channels)
        return resample_pcm16(pcm, rate, AUDIO_RATE)
    # Raw PCM (e.g. audio/L16;rate=24000 or audio/pcm)
    m = re.search(r"rate=(\d+)", mime)
    rate = int(m.group(1)) if m else AUDIO_RATE
    even = raw[: len(raw) // 2 * 2]
    return resample_pcm16(even, rate, AUDIO_RATE)


def _downmix_mono(pcm: bytes, channels: int) -> bytes:
    if channels <= 1:
        return pcm[: len(pcm) // 2 * 2]
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // (2 * channels) * (2 * channels)])
    out = array.array("h")
    for idx in range(0, len(samples), channels):
        acc = sum(samples[idx : idx + channels])
        out.append(int(acc / channels))
    return out.tobytes()


class TtsProvider(Protocol):
    name: str

    async def synthesize(self, text: str) -> bytes: ...


class GeminiTts:
    """Google Gemini neural speech synthesis via `generateContent`."""

    def __init__(
        self,
        model: str = DEFAULT_GEMINI_TTS_MODEL,
        voice: str = DEFAULT_GEMINI_VOICE,
        *,
        api_key: str | None = None,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    ):
        self.model = model.removeprefix("models/")
        self.voice = voice
        self.name = f"gemini:{self.model}:{self.voice}"
        self._key = api_key
        self.base_url = base_url.rstrip("/")

    async def synthesize(self, text: str) -> bytes:
        spoken = clean_speech_text(text)
        if not spoken:
            return b""
        key = self._key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise ValueError("no Gemini API key (set GEMINI_API_KEY)")
        url = f"{self.base_url}/models/{self.model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": spoken}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": self.voice}
                    }
                },
            },
        }
        response = await client(self.base_url).post(
            url,
            json=payload,
            headers={"x-goog-api-key": key, "content-type": "application/json"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        response.raise_for_status()
        body = response.json()
        for cand in body.get("candidates", []):
            for part in cand.get("content", {}).get("parts", []):
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    raw = base64.b64decode(inline["data"])
                    mime = inline.get("mimeType") or inline.get("mime_type") or "audio/wav"
                    return audio_to_pcm24k(raw, mime)
        raise ValueError("Gemini TTS returned no audio data")


class OpenAITts:
    """OpenAI / ChatGPT neural speech synthesis via `/audio/speech` (PCM 24 kHz)."""

    def __init__(
        self,
        model: str = DEFAULT_OPENAI_TTS_MODEL,
        voice: str = DEFAULT_OPENAI_VOICE,
        *,
        api_key: str | None = None,
        base_url: str = "https://api.openai.com/v1",
    ):
        self.model = model
        self.voice = voice
        self.name = f"openai:{self.model}:{self.voice}"
        self._key = api_key
        self.base_url = base_url.rstrip("/")

    async def synthesize(self, text: str) -> bytes:
        spoken = clean_speech_text(text)
        if not spoken:
            return b""
        key = self._key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ValueError("no OpenAI API key (set OPENAI_API_KEY)")
        url = f"{self.base_url}/audio/speech"
        payload = {
            "model": self.model,
            "voice": self.voice,
            "input": spoken,
            "response_format": "pcm",
        }
        response = await client(self.base_url).post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {key}", "content-type": "application/json"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        response.raise_for_status()
        raw = response.content
        return raw[: len(raw) // 2 * 2]


def _parse_model_voice(rest: str, default_model: str, default_voice: str) -> tuple[str, str]:
    if not rest:
        return default_model, default_voice
    if ":" in rest:
        model, voice = rest.split(":", 1)
        return (model.strip() or default_model), (voice.strip() or default_voice)
    if "-" in rest or "tts" in rest.lower():
        return rest, default_voice
    return default_model, rest


def resolve_tts_spec(spec: str, config: Config) -> str | None:
    raw = (spec or "auto").strip()
    lower = raw.lower()
    if lower in {"", "off", "none", "local", "disabled"}:
        return None
    if lower == "auto":
        if config.api_key("gemini"):
            return f"gemini:{DEFAULT_GEMINI_TTS_MODEL}:{DEFAULT_GEMINI_VOICE}"
        if config.api_key("openai"):
            return f"openai:{DEFAULT_OPENAI_TTS_MODEL}:{DEFAULT_OPENAI_VOICE}"
        return None
    return raw


def get_tts(spec: str, config: Config | None = None) -> TtsProvider | None:
    cfg = config or Config()
    resolved = resolve_tts_spec(spec, cfg)
    if resolved is None:
        return None
    vendor, rest = split_spec(resolved)
    if vendor in {"gemini", "google"}:
        model, voice = _parse_model_voice(rest, DEFAULT_GEMINI_TTS_MODEL, DEFAULT_GEMINI_VOICE)
        return GeminiTts(
            model=model,
            voice=voice,
            api_key=cfg.api_key("gemini"),
            base_url=cfg.base_url("gemini") or "https://generativelanguage.googleapis.com/v1beta",
        )
    if vendor in {"openai", "chatgpt"}:
        model, voice = _parse_model_voice(rest, DEFAULT_OPENAI_TTS_MODEL, DEFAULT_OPENAI_VOICE)
        return OpenAITts(
            model=model,
            voice=voice,
            api_key=cfg.api_key("openai"),
            base_url=cfg.base_url("openai") or "https://api.openai.com/v1",
        )
    raise ValueError(f"unknown TTS vendor {vendor!r}; use auto, gemini[:voice], openai[:voice], chatgpt[:voice] or local")
