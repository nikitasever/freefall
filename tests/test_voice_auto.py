import asyncio
import json
from pathlib import Path

import pytest

from freefall.audio.stt import FakeSTT
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify, Segmenter, plan, validate

TARGETS = [{"app": "Notepad.exe", "key": "1@100"}, {"app": "CalculatorApp.exe", "key": "2@100"}]
PARTS = ["Напиши в блокноте «чай и кофе»", "посчитай 23 плюс 5", "нарисуй маяк"]
TEXT = ", ".join(PARTS[:2]) + " и " + PARTS[2]
VOICE = b"\x00\x20" * 480
ZERO = bytes(960)


def answer(*pairs):
    return json.dumps({"jobs": [dict(app=a, text=t) for a, t in pairs]})


def test_voice_to_parallel_plan(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import voice_auto
    provider = FakeProvider(script=answer(*zip(["notes", "calculator", "png"], PARTS)))
    asyncio.run(voice_auto.route(dict(targets=TARGETS), provider, FakeSTT(TEXT), (VOICE * 300, 16000)))
    heard, event = map(json.loads, capsys.readouterr().out.splitlines())
    assert heard["text"] == TEXT
    assert event["type"] == "plan"
    assert [j["key"] for j in event["jobs"]] == ["1@100", "2@100", "png"]
    assert [j["text"] for j in event["jobs"]] == PARTS


@pytest.mark.parametrize("text, raw", [
    ("напиши", answer(("notes", "отправь"))),
    ("напиши", answer(("powershell", "напиши"))),
    ("напиши", answer(("browser", "напиши"))),
    ("не напиши", answer(("notes", "напиши"))),
    ("напиши потом посчитай", answer(("notes", "напиши"), ("calculator", "посчитай"))),
    ("напиши и сохрани", answer(("notes", "напиши"))),
    ("напиши «чай и кофе»", answer(("notes", "напиши «чай"), ("png", "кофе»"))),
    ("напиши", answer()),
])
def test_bad_plan_fails_closed(text, raw):
    with pytest.raises(Clarify):
        asyncio.run(plan(FakeProvider(script=raw), text, TARGETS))


def test_ambiguous():
    with pytest.raises(Clarify):
        validate("запиши", answer(("notes", "запиши")), TARGETS + [dict(app="notepad.exe", key="5@200")])


def test_short_pause_and_overflow():
    s = Segmenter()
    clips = [s.feed(x) for x in [ZERO]*25+[VOICE]*12+[ZERO]*25+[VOICE]*10+[ZERO]*40+[VOICE]*1100+[ZERO]*40]
    valid, discarded = [x for x in clips if x is not None]
    assert valid.count(VOICE) == 22 and discarded == b""


def test_live_keeps_capturing_while_busy(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import voice_auto
    second = asyncio.Event()

    async def stream():
        for _ in range(2):
            for chunk in [VOICE]*15+[ZERO]*42:
                yield chunk, 16000
                await asyncio.sleep(0)
        second.set()
        await asyncio.sleep(10)

    class Recognizer:
        calls = 0

        async def transcribe(self, pcm, rate):
            self.calls += 1
            await second.wait()
            return "стоп!" if self.calls == 2 else "нарисуй дом"

    monkeypatch.setattr(voice_auto, "mic_chunks", stream)
    monkeypatch.setattr(voice_auto, "get_provider", lambda *_: FakeProvider(script=answer(("png", "нарисуй дом"))))
    monkeypatch.setattr(voice_auto, "make_stt", lambda *_: Recognizer())

    async def run():
        await asyncio.wait_for(voice_auto.run(dict(type="live", provider="", stt="", targets=[])), 3)
    asyncio.run(run())
    assert [json.loads(x)["type"] for x in capsys.readouterr().out.splitlines()] == ["listening", "heard", "plan", "stop"]


def test_explicit_target_wins():
    text = "Найди в Chrome погоду"
    browsers = [{"app": "chrome.exe", "key": "4@100"}, {"app": "msedge.exe", "key": "5@100"}]
    assert validate(text, answer(("browser", text)), browsers)[0]["key"] == "4@100"
    with pytest.raises(Clarify):
        validate(text, answer(("msedge", text)), browsers)
    with pytest.raises(Clarify):
        validate("Нарисуй в Paint", answer(("png", "Нарисуй в Paint")), [])
