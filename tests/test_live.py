"""Live mode: offline tests (fake backend, local session, no network)."""
import array
import asyncio
import json
import math
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from freefall.config import Config
from freefall.elements import ElementStore
from freefall.live import Resolver, make_backend, match_ax
from freefall.live.agent import voiced
from freefall.live.base import LiveEvent, Usage, resample_pcm16
from freefall.live.fake import FakeLiveBackend
from freefall.live.gemini import GeminiLiveBackend, usage_from
from freefall.live.openai import OpenAIRealtimeBackend
from freefall.live.openai import usage_from as oa_usage
from freefall.server.session import Session
from freefall.types import Frame

FIXTURE = [
    dict(role="AXStaticText", value="Fixture", x=907, y=526, w=54, h=20),
    dict(role="AXTextField", placeholder="Search", id="search-field", x=907, y=558, w=259, h=20),
    dict(role="AXButton", label="Search", id="search-button", x=1172, y=558, w=57, h=20),
    dict(role="AXStaticText", id="result-label", value="Results for Jev", x=907, y=590, w=120, h=15),
    dict(role="AXButton", title="Jev result 1", id="result-1", x=907, y=612, w=90, h=16),
    dict(role="AXButton", title="Jev result 2", id="result-2", x=907, y=632, w=90, h=16),
    dict(role="AXButton", title="Jev result 3", id="result-3", x=907, y=652, w=90, h=16),
]


def tone(seconds, amp=0.3, rate=24000):
    a = array.array("h", (int(amp * 32767 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(int(seconds * rate))))
    return a.tobytes()


def silence(seconds, rate=24000):
    return b"\0" * (int(seconds * rate) * 2)


def jpeg(w=1280, h=831):
    b = BytesIO()
    Image.new("RGB", (w, h), "black").save(b, "JPEG")
    return b.getvalue()


def test_match_ax_targets_and_ordinals():
    get = lambda t: (match_ax(t, FIXTURE) or ({},))[0].get("id")  # noqa: E731
    assert get("search field") == "search-field"
    assert get("the Search button") == "search-button"
    assert get("second result") == "result-2"
    assert get("the second result in the list") == "result-2"
    assert get("last result") == "result-3"
    assert get("send button") is None


def test_voiced_and_resample():
    assert voiced(tone(0.04)) and not voiced(silence(0.04))
    out = resample_pcm16(tone(0.1), 24000, 16000)
    assert abs(len(out) // 2 - 1600) <= 1


def test_usage_cost():
    u = usage_from({"promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 1000}, {"modality": "IMAGE", "tokenCount": 2000},
                                            {"modality": "TEXT", "tokenCount": 500}], "responseTokenCount": 30, "thoughtsTokenCount": 20})
    assert (u.in_audio, u.in_image, u.in_text, u.out_text) == (1000, 2000, 500, 50)
    assert abs(u.cost("gemini-4-live") - (1000 * 3 + 2000 * 1 + 500 * 0.75 + 50 * 4.5) / 1e6) < 1e-12
    o = oa_usage({"input_token_details": {"audio_tokens": 10, "image_tokens": 5}, "output_token_details": {"text_tokens": 3}})
    assert (o.in_audio, o.in_image, o.out_text) == (10, 5, 3)
    assert Usage().cost("unknown-model") == 0.0


class StubGeminiSession:
    def __init__(self, msgs):
        self.msgs = list(msgs)

    async def recv_message(self):
        if not self.msgs:
            from freefall.providers.base import ProviderError

            raise ProviderError("closed")
        return self.msgs.pop(0)


def test_gemini_live_supports_speech_interruption():
    backend = GeminiLiveBackend(api_key="test")
    assert backend.config.activity_handling == "START_OF_ACTIVITY_INTERRUPTS"
    assert not backend.config.disable_automatic_vad


def test_gemini_events_parsing():
    b = GeminiLiveBackend(api_key="k")
    b.session = StubGeminiSession([
        {"voiceActivity": {"type": "ACTIVITY_START"}},
        {"serverContent": {"inputTranscription": {"text": "search for Jev"}}},
        {"toolCall": {"functionCalls": [{"id": "c1", "name": "act", "args": {"lines": ["press enter"]}}]}},
        {"serverContent": {"interrupted": True, "modelTurn": {"parts": [{"inlineData": {"data": "YWE="}}]}}},
        {"serverContent": {"outputTranscription": {"text": "Done."}, "turnComplete": True},
         "usageMetadata": {"promptTokenCount": 10, "responseTokenCount": 2}},
    ])

    async def run():
        return [e async for e in b.events()]

    kinds = [(e.kind, e.name or e.text) for e in asyncio.run(run())]
    assert ("activity", "") in kinds
    assert ("transcript_in", "search for Jev") in kinds
    assert ("tool_call", "act") in kinds
    assert ("interrupted", "") in kinds
    assert ("audio_out", "") not in kinds
    assert ("transcript_out", "Done.") in kinds and ("turn_complete", "") in kinds
    assert kinds[-1][0] == "closed"


def test_gemini_finalizes_spoken_request_with_or_without_last_text():
    async def run():
        b = GeminiLiveBackend(api_key="test")
        b.session = StubGeminiSession([
            {"serverContent": {"inputTranscription": {"text": "Open "}}},
            {"serverContent": {"inputTranscription": {"text": "editor"}}},
            {"serverContent": {"inputTranscription": {"finished": True}}},
            {"serverContent": {"turnComplete": True}},
            {"serverContent": {"inputTranscription": {"text": "Draw a star"}}},
            {"serverContent": {"turnComplete": True}},
        ])
        return [ev.text async for ev in b.events() if ev.kind == "transcript_in" and ev.final]

    assert asyncio.run(run()) == ["Open editor", "Draw a star"]


def test_openai_session_update_has_tools_and_vad():
    b = OpenAIRealtimeBackend(api_key="k")
    from freefall.live import TOOLS

    s = b.session_update("sys", TOOLS)["session"]
    assert {t["name"] for t in s["tools"]} == {"act", "find", "check", "say", "task"}
    assert s["audio"]["input"]["turn_detection"]["interrupt_response"] is True
    assert b.prefers_crops and b.max_fps <= 1


@pytest.mark.parametrize(("limit", "expected"), [(1, "FFFFF"), (2, "FCFFC"), (3, "FCCFC")])
def test_openai_crops_keep_a_full_screen_in_context(limit, expected):
    from freefall.live.agent import LiveAgent

    # F = full screen, C = crop. Two small changes, a new screen, then a small change.
    screen = Image.new("RGB", (320, 160))
    frames = []
    boxes = [None, (16, 16, 48, 48), (256, 96, 288, 128), (0, 0, 320, 160), (80, 64, 112, 96)]
    for seq, box in enumerate(boxes, 1):
        if box:
            screen.paste("black" if seq == 5 else "white", box)
        buf = BytesIO()
        screen.save(buf, "JPEG")
        frames.append(Frame(buf.getvalue(), *screen.size, t=float(seq), seq=seq))

    async def run():
        session = Mock()
        session.ring.wait_for = AsyncMock(side_effect=frames)
        session.ring.newest.side_effect = frames
        backend = OpenAIRealtimeBackend(api_key="k")
        backend.keep_images = limit
        backend._ws = AsyncMock()
        agent = LiveAgent(session, backend, None, None)
        agent.frame_gap = lambda: 0
        with pytest.raises(StopAsyncIteration):
            await agent._frames()
        return [json.loads(call.args[0]) for call in backend._ws.send.await_args_list]

    # Replay the wire messages. Even between deletes a crop needs its full screen.
    retained = {}
    sent = ""
    for message in asyncio.run(run()):
        if message["type"] == "conversation.item.delete":
            del retained[message["item_id"]]
        else:
            assert len(retained) <= limit
            item = message["item"]
            content = item["content"]
            kind = "C" if content[0]["type"] == "input_text" else "F"
            if kind == "F":
                assert content[-1]["image_url"] == frames[len(sent)].data_url()
            retained[item["id"]] = kind
            sent += kind
        assert next(iter(retained.values())) == "F"
    assert sent == expected
    assert len(retained) <= limit


def test_openai_crops_cannot_outlive_their_screen(monkeypatch):
    cm = AsyncMock()
    first, second = AsyncMock(), AsyncMock()
    cm.__aenter__.side_effect = [first, second]
    monkeypatch.setattr("freefall.live.openai.connect", Mock(return_value=cm))

    async def run():
        backend = OpenAIRealtimeBackend(api_key="k")
        full = Frame(jpeg(320, 160), 320, 160, 0)
        crop = Frame(jpeg(16, 16), 16, 16, 1, meta={"crop": [8, 8, 16, 16]})
        await backend.connect("sys", [])
        assert await backend.send_frame(full)
        assert await backend.send_frame(crop, "update")
        assert not await backend.send_frame(crop, "update")
        await backend.close()
        await backend.connect("sys", [])
        assert not await backend.send_frame(crop, "update")
        assert await backend.send_frame(full)
        await backend.close()

    asyncio.run(run())
    # No deletes referencing image IDs from the old connection.
    assert [json.loads(c.args[0])["type"] for c in second.send.await_args_list] == [
        "session.update", "conversation.item.create"
    ]


def local_session():
    cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
    s = Session(cfg)
    s.capabilities = {"ax.query"}
    s.ring.push(Frame(jpeg(), 1280, 831, s.clock.now()))
    seen = []

    async def ax_query():
        seen.append(1)
        return FIXTURE

    s.ax_query = ax_query
    return s, seen


@pytest.mark.parametrize("in_flight", [False, True])
def test_live_wakes_on_a_matching_table_but_uses_fresh_coordinates(monkeypatch, in_flight):
    # Make polling too late to pass, without relying on sub-250 ms scheduling.
    monkeypatch.setattr("freefall.live.resolve.AX_POLL_S", 30)

    async def run():
        s, _ = local_session()
        s.local, s.target_app = False, "FixtureApp"
        asked, release = asyncio.Event(), asyncio.Event()
        results = [dict(e, n=i) for i, e in enumerate(FIXTURE[4:], 1)]

        async def query():
            if not asked.is_set():
                asked.set()
                await release.wait()
                return []
            # The button moved between the push and the next AX read.
            return [results[0], dict(results[1], x=400)]

        s.ax_query = AsyncMock(side_effect=query)
        await s.live_start()
        try:
            if not in_flight:
                release.set()
            lookup = asyncio.create_task(s.live.resolver.find("second result", wait_s=30))
            await asyncio.wait_for(asked.wait(), 2)
            data = dict(table="t1", frame_seq=1, frame=[1280, 831], elements=results)
            await s.receive(json.dumps(dict(type="ax.elements", data=data)))
            release.set()
            found = await asyncio.wait_for(lookup, 2)
            assert (found.x, found.y) == (445, 640)
            assert s.ax_query.await_count == 2
        finally:
            await s.close()

    asyncio.run(run())


def test_provider_disconnect_releases_live_session_for_restart():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        old = s.live
        old.backend.close = AsyncMock(wraps=old.backend.close)
        try:
            await old.backend.q.put(LiveEvent("closed"))
            await asyncio.wait_for(old.loops[0], 2)
            assert s.live is None
            assert all(task.done() for task in old.loops)
            old.backend.close.assert_awaited_once()
            await s.live_stop()  # A late client stop must not notify twice.
            await s.live_start()
            assert s.live is not None and s.live is not old
            states = [c.kwargs for c in s.emit.await_args_list if c.args[0] == "live.state"]
            assert [state["on"] for state in states] == [True, False, True]
            assert states[1]["error"] == "live session closed"
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_live_ignores_unchanged_and_unrelated_tables(monkeypatch):
    monkeypatch.setattr("freefall.live.resolve.AX_POLL_S", 30)

    async def run():
        store = ElementStore()
        store.receive(dict(table="a", frame_seq=1, frame=[1280, 831], elements=[dict(FIXTURE[2], n=1)]))
        query = AsyncMock(return_value=[])
        resolver = Resolver(query, None, lambda: None, elements=store)
        lookup = asyncio.create_task(resolver.find("Search button", wait_s=30))
        await asyncio.sleep(0)
        store.receive(dict(table="a", frame_seq=2, frame=[1280, 831], unchanged=True))
        await asyncio.sleep(0)
        store.receive(dict(table="b", frame_seq=3, frame=[1280, 831], elements=[dict(FIXTURE[4], n=1)]))
        await asyncio.sleep(0)
        lookup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await lookup
        assert query.await_count == 1

    asyncio.run(run())


def test_live_ax_poll_still_finds_a_target_missing_from_the_table():
    async def run():
        store = ElementStore()
        query = AsyncMock(side_effect=[[], FIXTURE])
        resolver = Resolver(query, None, lambda: None, elements=store)
        found = await resolver.find("second result", wait_s=0.05)
        assert found.via == "ax" and query.await_count == 2

    asyncio.run(run())


def test_live_text_uses_same_conversation_and_annotations_do_not_click():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        agent = s.live
        try:
            agent.backend.send_text = AsyncMock()
            s.start = AsyncMock()
            s.live_act = AsyncMock()
            await s.receive(json.dumps({"type": "input.text.append", "data": {"text": "show me"}}))
            agent.backend.send_text.assert_awaited_once_with("show me")
            s.start.assert_not_awaited()
            assert s.live is agent
            result = await agent.tool_find("Search button", mark="arrow", label="Here", color="#abcd12")
            assert result["found"]
            await agent.tool_find(mark="clear")
            marks = [c.kwargs for c in s.emit.await_args_list if c.args[0] == "ink.draw"]
            assert [m["shape"] for m in marks] == ["arrow", "text", "clear"]
            assert marks[0]["color"] == "#abcd12" and marks[1]["params"]["text"] == "Here"
            s.live_act.assert_not_awaited()
            assert not (await agent.tool_check("Did the browser open?"))["ok"]
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_live_repeated_reply_is_silent_until_new_input():
    async def run():
        s, _ = local_session()
        await s.live_start()
        s.emit_media = AsyncMock()
        try:
            a = s.live
            async def answer(text):
                await a._on_event(LiveEvent("audio_out", audio=b"pcm"))
                await a._on_event(LiveEvent("transcript_out", text=text))
                await a._on_event(LiveEvent("turn_complete"))
            await answer("Открываю Paint и рисую снеговика.")
            await answer("Открываю Paint ирисую снеговика.")
            assert s.emit_media.await_count == 1
            await answer("Снеговик готов.")
            await a._on_event(LiveEvent("transcript_in", text="Повтори", final=True))
            await answer("Снеговик готов.")
            assert s.emit_media.await_count == 3
            assert len([r for r in a.trace if "agent" in r]) == 3
        finally:
            await s.live_stop()
    asyncio.run(run())


def test_close_requires_explicit_request_once():
    async def run():
        s, _ = local_session()
        await s.live_start()
        s.live_act = AsyncMock(return_value=["ok"])
        try:
            a = s.live
            for text in ("Промой Paint", "Не закрывай Paint", "Открой Paint"):
                await a._on_event(LiveEvent("transcript_in", text=text, final=True))
                assert not (await a.tool_act("press alt+f4"))["ok"]
            s.live_act.assert_not_awaited()
            await a._on_event(LiveEvent("transcript_in", text="Закрой Paint", final=True))
            assert (await a.tool_act("press alt+f4"))["ok"]
            assert not (await a.tool_act("press alt+f4"))["ok"]
            s.live_act.assert_awaited_once()
        finally:
            await s.live_stop()
    asyncio.run(run())


def test_russian_session_language_can_be_switched_back_to_auto(monkeypatch):
    async def run():
        for language in ("ru", "auto"):
            monkeypatch.setenv("FREEFALL_LIVE_LANGUAGE", language)
            s, _ = local_session()
            await s.live_start()
            try:
                assert s.live.backend.system.startswith("Язык этого сеанса") == (language == "ru")
            finally:
                await s.live_stop()

    asyncio.run(run())


def test_live_queue_prepares_drawing_while_other_job_runs_and_serializes_input():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        gate = asyncio.Event()
        running = asyncio.Event()
        started = []

        async def execute(t, intent, decider, prepared):
            started.append(intent.text)
            running.set()
            await gate.wait()
            s.tasks.done(t.id)
            s.current = None

        s.run_instant = execute
        try:
            first = await a.tool_task("delegate", 'open "Paint"')
            await asyncio.wait_for(running.wait(), 2)
            assert started == ["Paint"]
            second = await a.tool_act('open "Notepad"')
            assert second["state"] == "queued"
            assert first["task_id"] != second["task_id"]
            import sys
            if sys.platform == "win32":
                third = await a.tool_task("delegate", "Draw a kite", ["polygon #112233 200 50 400 300 50 300"])
                plan = await a.pending_jobs[third["task_id"]]
                assert plan[0][1][0] == plan[0][1][-1]
                assert started == ["Paint"]
            gate.set()
            await asyncio.wait_for(a.worker, 3)
            assert started[:2] == ["Paint", "Notepad"]
            assert all(t.status == "done" for t in s.tasks.list())
            assert not s.stopped
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_stop_discards_queued_inputs():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        s.job = asyncio.create_task(asyncio.sleep(60))
        s.start = AsyncMock()
        try:
            t = await a.tool_task("delegate", 'open "Paint"')
            await asyncio.sleep(0)
            await a.tool_task("stop")
            assert not a.pending_jobs
            assert t["task_id"] in s.stopped
            s.start.assert_not_awaited()
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_spoken_stop_finishes_and_live_accepts_followup():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            s.job = asyncio.create_task(asyncio.sleep(60))
            stop = asyncio.create_task(a.tool_task("stop"))
            a.tasks.add(stop)
            assert await stop == {"ok": True}
            assert s.job.cancelled()
            assert not s.stopping
            assert s.live is a
            s.idle()
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_live_literal_text_and_post_launch_screen():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            line = 'type "mail@t12.example"'
            assert await a._resolve_line(line) == (line, None)
            s.mode = "drive"
            a.resolver.ax_query = None
            a.last_act_t = s.clock.now()
            ready = asyncio.create_task(a._screen_ready())
            await asyncio.sleep(0)
            assert not ready.done()
            s.ring.push(Frame(jpeg(), 1280, 831, a.last_act_t + 0.1))
            assert await ready
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_open_requests_are_serialized_and_not_replayed():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            s.mode = "drive"
            s.live_act = AsyncMock(return_value=["ok"])
            agent = s.live
            await asyncio.gather(agent.tool_act('open "Editor"'), agent.tool_act('open "editor.exe"'))
            s.live_act.assert_awaited_once()
            agent.last_open["editor"] -= 10
            await agent.tool_act('open "Editor"')
            s.live_act.assert_awaited_once()
            await agent._on_event(LiveEvent("transcript_in", text="Open editor again", final=True))
            await agent.tool_act('open "Editor"')
            assert s.live_act.await_count == 2
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_invalid_live_provider_releases_client_microphone_and_allows_retry():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        with pytest.raises(ValueError, match="failed to start"):
            await s.live_start("missing:provider")
        assert s.live is None
        s.emit.assert_awaited_once()
        args, kwargs = s.emit.await_args
        assert args == ("live.state",)
        assert kwargs["on"] is False and kwargs["provider"] == "unknown"
        assert kwargs["error"].startswith("cannot start the live session")
        assert "missing" in kwargs["error"]
        await s.live_start()
        assert s.live is not None
        await s.live_stop()

    asyncio.run(run())


def test_late_disconnect_cleanup_does_not_turn_off_replacement():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        old = s.live
        closing, release = asyncio.Event(), asyncio.Event()

        async def slow_close():
            closing.set()
            await release.wait()

        old.backend.close = slow_close
        await old.backend.q.put(LiveEvent("closed"))
        try:
            await asyncio.wait_for(closing.wait(), 2)
            await s.live_stop()
            await s.live_start()
            replacement = s.live
            release.set()
            await asyncio.wait_for(old.loops[0], 2)
            assert replacement is not None and s.live is replacement and replacement is not old
            states = [c.kwargs["on"] for c in s.emit.await_args_list if c.args[0] == "live.state"]
            assert states[-1] is True and states.count(False) <= 1
        finally:
            release.set()
            await s.live_stop()

    asyncio.run(run())


def test_live_agent_end_to_end_with_fake_backend():
    async def run():
        s, seen = local_session()
        await s.live_start()
        assert isinstance(s.live.backend, FakeLiveBackend)
        # utterance 1, pause, utterance 2, pause: sent like a client mic
        for chunk in (tone(0.6), silence(0.5), tone(0.6), silence(0.5)):
            for i in range(0, len(chunk), 1920):
                s.media(bytes([2]) + b"\0" * 12 + chunk[i : i + 1920])
            await asyncio.sleep(0.05)
        for _ in range(100):
            if len(s.live.backend.results) >= 3:
                break
            await asyncio.sleep(0.05)
        results = s.live.backend.results
        trace = s.live.trace
        await s.live_stop()
        return results, trace, seen

    results, trace, seen = asyncio.run(run())
    acts = [r for n, r in results if n == "act"]
    assert len(acts) == 2 and all(a["ok"] for a in acts), results
    assert acts[0]["done"][0].startswith("click 1036 568")  # search field center
    assert acts[1]["done"][0].startswith("click 952 640")  # second result center
    assert seen and any(t.get("vad") == "end" for t in trace)


def test_act_rejects_raw_coordinates_and_unknown_refs():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        raw = await a.tool_act(["click 100 100"])
        ref = await a.tool_act(["click @t9"])
        found = await a.tool_find("Search button")
        by_ref = await a.tool_act([f"click @{found['ref']}"])
        near = await a.tool_act(["click 1200 567"])  # within 16 px of a find result
        await s.live_stop()
        return raw, ref, found, by_ref, near

    raw, ref, found, by_ref, near = asyncio.run(run())
    assert not raw["ok"] and "raw coordinates" in raw["error"]
    assert not ref["ok"] and "unknown ref" in ref["error"]
    assert found["found"] and found["via"] == "ax"
    assert by_ref["ok"] and near["ok"]


def test_act_resolves_two_refs_on_drag():
    async def run():
        s, _ = local_session()
        await s.live_start()
        res = await s.live.tool_act(['drag @"search field" @"Search button"'])
        await s.live_stop()
        return res

    res = asyncio.run(run())
    assert res["ok"] and res["done"][0].startswith("drag 1036 568 1200 568")


def test_frame_pacing_fast_when_speaking_slow_when_idle():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        idle = a.frame_gap()
        a.last_voice_t = s.clock.now()
        talking = a.frame_gap()
        await s.live_stop()
        return idle, talking

    idle, talking = asyncio.run(run())
    assert idle == 3.0 and talking == 1.0


def test_live_protocol_events_route_audio_and_stop():
    class WS:
        def __init__(self):
            self.sent = []

        async def send(self, m):
            self.sent.append(m)

    async def run():
        s, _ = local_session()
        s.ws, s.local = WS(), False
        await s.receive(json.dumps({"type": "live.start", "data": {}}))
        s.media(bytes([2]) + b"\0" * 12 + tone(0.04))
        await asyncio.sleep(0.05)
        heard = s.live.metrics.audio_s
        await s.receive(json.dumps({"type": "computer.input.nack", "data": {"scope": "escape", "cmd_ids": [], "released": []}}))
        types = [json.loads(m)["type"] for m in s.ws.sent if isinstance(m, str)]
        return heard, s.live, types, len(s.audio)

    heard, live, types, buffered = asyncio.run(run())
    assert heard > 0 and buffered == 0  # live audio is not buffered for push-to-talk
    assert live is None  # Esc twice ends the live session
    assert types.count("live.state") == 2


def test_scripted_models_need_dry_run_or_a_declared_target_app():
    async def run():
        s, _ = local_session()
        s.local = False
        s.modes = {"dry-run", "background", "drive"}
        s.mode = "background"
        out = {"dry": s.scripted_ok("dry-run"), "bg_no_target": s.scripted_ok("background")}
        await s.live_start()
        out["live_act_no_target"] = await s.live_act(["press enter"])
        s.target_app = "FixtureApp"
        out["bg_target"] = s.scripted_ok("background")
        s.consent = True
        out["drive_target"] = s.scripted_ok("drive")
        await s.live_stop()
        return out

    out = asyncio.run(run())
    assert out["dry"] and not out["bg_no_target"] and out["bg_target"] and not out["drive_target"]
    assert out["live_act_no_target"][0].startswith("denied")


def test_grounder_follows_the_provider_coordinate_space():
    from freefall.live.resolve import ProviderGrounder

    class Stub:
        def __init__(self, space, reply):
            self.coordinate_space, self.reply, self.prompt = space, reply, ""

        async def stream(self, msgs, images=None, max_tokens=0):
            self.prompt = msgs[-1].content
            yield self.reply

    def grounder(provider):
        g = ProviderGrounder.__new__(ProviderGrounder)
        g.provider, g.calls, g.input_tokens, g.output_tokens = provider, 0, 0, 0
        return g

    frame = Frame(jpeg(1000, 800), 1000, 800, 0.0)
    grid = Stub("norm1000", "click 500 500")
    assert asyncio.run(grounder(grid).locate("Search", frame)) == (500, 400)
    assert "0-1000 grid" in grid.prompt
    px = Stub("pixels", "click 500 500")
    assert asyncio.run(grounder(px).locate("Search", frame)) == (500, 500)
    assert "1000x800" in px.prompt


def test_make_backend_specs():
    cfg = Config()
    assert make_backend("fake:fixture", cfg).name == "fake:fixture"
    try:
        make_backend("nope:x", cfg)
    except ValueError as exc:
        assert "unknown live provider" in str(exc)
    else:
        raise AssertionError


def test_match_ax_supports_windows_uia_role_names():
    win_els = [
        dict(role="field", placeholder="Search", id="q", x=10, y=10, w=200, h=24),
        dict(role="button", title="Search", id="search", x=220, y=10, w=70, h=24),
        dict(role="checkbox", title="Remember me", id="rem", x=10, y=44, w=120, h=20),
    ]
    assert match_ax("search field", win_els)[0]["id"] == "q"
    assert match_ax("Search button", win_els)[0]["id"] == "search"
    assert match_ax("Remember me checkbox", win_els)[0]["id"] == "rem"


def test_stop_replies_while_cancelling_other_work():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            other = asyncio.create_task(asyncio.sleep(30))
            a.tasks.add(other)
            s.job = asyncio.create_task(asyncio.sleep(30))
            await a._on_event(LiveEvent("tool_call", name="task", args={"op": "stop"}, call_id="s"))
            await asyncio.wait_for(asyncio.gather(*a.tasks, return_exceptions=True), 1)
            assert other.cancelled() and s.job.cancelled()
            assert not s.stopping
            assert a.backend.results == [("task", {"ok": True})]
        finally:
            await s.live_stop()
    asyncio.run(run())


def test_live_notepad_and_literal_ref():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            s.live_act = AsyncMock(return_value=["planned"])
            lines = ['open "блокнот"', 'type "mail@t12.example"']
            result = await a.tool_act(lines)
            assert result["ok"] and result["dry_run"]
            assert [c.args[0][0] for c in s.live_act.await_args_list] == lines
        finally:
            await s.live_stop()
    asyncio.run(run())


def test_open_invalidates_refs_and_waits_for_screen():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            old = (await a.tool_find("Search button"))["ref"]
            s.mode = "drive"
            s.live_act = AsyncMock(return_value=["ok"])
            s.ring.wait_for = AsyncMock(return_value=None)
            result = await a.tool_act(['open "Notepad"', 'click @"Search button"'])
            assert not result["ok"] and "fresh" in result["error"]
            assert old not in a.refs
            s.live_act.assert_awaited_once_with(['open "Notepad"'])
            predicate = s.ring.wait_for.await_args.args[0]
            assert not predicate(s.ring.newest())
            new = Frame(jpeg(), 1280, 831, s.clock.now() + 1)
            assert predicate(new)
            s.ring.wait_for.return_value = new
            assert (await a.tool_find("Search button"))["found"]
        finally:
            await s.live_stop()
    asyncio.run(run())


def test_notepad_probe_mock_websocket(monkeypatch):
    import base64
    import runpy
    import wave
    from pathlib import Path

    scripts = Path(__file__).resolve().parents[1] / "scripts"
    probe = runpy.run_path(str(scripts / "check_notepad.py"))
    cm = AsyncMock()
    ws = cm.__aenter__.return_value
    ws.recv.side_effect = [
        '{"setupComplete":{}}',
        json.dumps({"toolCall": {"functionCalls": [
            {"id": "n", "name": "act", "args": {"lines": ['open "блокнот"']}}
        ]}}),
    ]
    monkeypatch.setattr("freefall.providers.gemini_live.connect", Mock(return_value=cm))
    assert asyncio.run(probe["probe"](GeminiLiveBackend(api_key="fixture")))
    sent = [json.loads(c.args[0]) for c in ws.send.await_args_list]
    assert "setup" in sent[0] and sent[-1] == {"realtimeInput": {"audioStreamEnd": True}}
    audio = [m["realtimeInput"]["audio"] for m in sent[1:-1]]
    assert all(m["mimeType"] == "audio/pcm;rate=16000" for m in audio)
    with wave.open(str(scripts / "notepad-ru.wav"), "rb") as wav:
        pcm = wav.readframes(wav.getnframes())
    assert any(pcm) and b"".join(base64.b64decode(m["data"]) for m in audio) == pcm
    assert not probe["expected"](LiveEvent("tool_call", name="act", args={"lines": ['open "Notepad"', "press enter"]}))
    cm.__aexit__.assert_awaited_once()


def test_live_queue_pause_reorder_cancel_and_resume():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        started = []
        async def execute(t, intent, decider, prepared):
            started.append(intent.text)
            s.tasks.done(t.id)
            s.current = None
        s.run_instant = execute
        try:
            a.backend.send_text = AsyncMock()
            await a.send_text("/pause")
            one, two, three = [(await a.tool_task("delegate", f'open "{name}"'))["task_id"]
                               for name in ("Paint", "Notepad", "Calc")]
            await asyncio.sleep(0)
            assert not started
            await a.send_text(f"/next #{three}")
            await a.send_text(f"/cancel {two}")
            assert two in s.stopped
            assert not (await a.tool_task("cancel", task_id=two))["ok"]
            assert not (await a.tool_task("cancel", task_id=True))["ok"]
            status = await a.tool_task()
            assert status["paused"] and [t["task_id"] for t in status["waiting"]] == [three, one]
            s.emit = AsyncMock()
            await s.publish_tasks()
            events = {call.kwargs["task_id"]: call.kwargs for call in s.emit.await_args_list}
            assert events[three]["queue_position"] == 1 and events[one]["queue_paused"]
            assert events[two]["state"] == "stopped"
            await a.send_text("/queue")
            a.backend.send_text.assert_not_awaited()
            await a.send_text("/resume")
            await asyncio.wait_for(a.worker, 2)
            assert started == ["Calc", "Paint"]
        finally:
            await s.live_stop()
    asyncio.run(run())


def test_queue_can_overtake_a_stalled_preparation():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        try:
            first = (await a.tool_task("delegate", 'open "Paint"'))["task_id"]
            stalled = asyncio.get_running_loop().create_future()
            a.pending_jobs[first] = stalled
            await asyncio.sleep(0)
            second = (await a.tool_task("delegate", 'open "Notepad"'))["task_id"]
            await a.tool_task("next", task_id=second)
            for _ in range(50):
                if s.tasks.get(second).status == "done":
                    break
                await asyncio.sleep(.01)
            assert s.tasks.get(second).status == "done"
            assert not stalled.done()
            await a.tool_task("cancel", task_id=first)
            assert stalled.cancelled()
            await asyncio.wait_for(a.worker, 1)
        finally:
            await s.live_stop()
    asyncio.run(run())


def test_gemini_cumulative_text_and_new_utterance():
    async def run():
        b = GeminiLiveBackend(api_key="fixture")
        b.session = StubGeminiSession([
            {"serverContent": {"inputTranscription": {"text": "Открой"}}},
            {"serverContent": {"inputTranscription": {"text": "Открой Paint"}}},
            {"voiceActivity": {"type": "ACTIVITY_START"}},
            {"serverContent": {"inputTranscription": {"text": "Стоп", "finished": True}}},
        ])
        return [e.text async for e in b.events() if e.kind == "transcript_in" and e.final]
    assert asyncio.run(run()) == ["Открой Paint", "Стоп"]


def test_realtime_russian_hint_and_auto_language(monkeypatch):
    b = OpenAIRealtimeBackend(api_key="fixture")
    monkeypatch.setenv("FREEFALL_LIVE_LANGUAGE", "ru")
    audio = b.session_update("sys", [])["session"]["audio"]["input"]
    assert audio["transcription"]["language"] == "ru"
    assert audio["turn_detection"]["prefix_padding_ms"] == 240
    monkeypatch.setenv("FREEFALL_LIVE_LANGUAGE", "auto")
    assert "language" not in b.session_update("sys", [])["session"]["audio"]["input"]["transcription"]


def test_live_audio_backpressure_keeps_latest():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            a.audio_q = asyncio.Queue(2)
            for chunk in (b"aa", b"bb", b"cc"):
                a.feed_audio(chunk)
            assert a.audio_q.get_nowait() == b"bb" and a.audio_q.get_nowait() == b"cc"
            assert a.summary()["audio_chunks_dropped"] == 1
        finally:
            await s.live_stop()
    asyncio.run(run())
