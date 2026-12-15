"""Audio source behavior that can be tested without microphone hardware."""

import asyncio
import sys
from types import SimpleNamespace

from freefall.audio.sources import mic_chunks


def test_microphone_uses_device_rate_and_resamples_to_requested_rate(monkeypatch):
    seen = {}

    class FakeStream:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        def __enter__(self):
            seen["callback"](b"\x01\x00" * 1440, 1440, None, None)
            return self

        def __exit__(self, *_args):
            seen["closed"] = True
            return False

    sd = SimpleNamespace(
        query_devices=lambda **kwargs: {"max_input_channels": 2, "default_samplerate": 48000},
        RawInputStream=FakeStream,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", sd)

    async def first_chunk():
        source = mic_chunks(rate=16000)
        try:
            return await source.__anext__()
        finally:
            await source.aclose()

    pcm, rate = asyncio.run(first_chunk())

    assert rate == 16000 and len(pcm) == 960
    assert seen["samplerate"] == 48000 and seen["channels"] == 1
    assert seen["closed"]


def test_microphone_fails_explicitly_without_a_default_sample_rate(monkeypatch):
    sd = SimpleNamespace(query_devices=lambda **kwargs: {"max_input_channels": 1, "default_samplerate": 0})
    monkeypatch.setitem(sys.modules, "sounddevice", sd)

    async def first_chunk():
        source = mic_chunks()
        return await source.__anext__()

    try:
        asyncio.run(first_chunk())
    except RuntimeError as exc:
        assert "no usable default input sample rate" in str(exc)
    else:
        raise AssertionError("microphone without a sample rate must fail")
