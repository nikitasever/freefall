"""Unit tests for Skydive-style DisplayFrameFence, SteeringState, and soft quiet-period NACK."""
from __future__ import annotations

import asyncio
import json
from io import BytesIO
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from PIL import Image

from freefall.commands import parse_line
from freefall.config import Config
from freefall.live.fence import FrameFence, SteeringState
from freefall.server.dispatch import WireSink
from freefall.server.session import Session
from freefall.types import Frame


def _jpeg(color: str, size=(200, 200)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def test_frame_fence_records_submissions_and_rejects_stale_or_resized():
    fence = FrameFence(max_age_s=1.5, history_limit=8)
    f1 = Frame(_jpeg("white"), 200, 200, 10.0, seq=1, meta={"display": 1})
    f2 = Frame(_jpeg("black"), 200, 200, 12.5, seq=2, meta={"display": 1})
    f_resized = Frame(_jpeg("white", (320, 200)), 320, 200, 12.5, seq=3, meta={"display": 1})
    cmd = parse_line("click 100 100", width=200, height=200)

    assert fence.check(cmd, f1, f2, 11.0).ok  # within max_age_s
    verdict_stale = fence.check(cmd, f1, f2, 12.5)
    assert not verdict_stale.ok and verdict_stale.reason == "stale_target"

    verdict_disp = fence.check(cmd, f1, f_resized, 12.5)
    assert not verdict_disp.ok and verdict_disp.reason == "display_changed"

    # Element refs and non-coordinate commands bypass pixel fencing.
    assert fence.check(parse_line('type "hello"'), f1, f2, 20.0).ok

    # Submission history rolls over cleanly at history_limit.
    for i in range(10):
        fence.record(f"c_{i}", Frame(b"", 200, 200, float(i), seq=i, meta={"display": 1}))
    assert fence.get("c_0") is None
    assert fence.get("c_1") is None
    assert fence.get("c_9").seq == 9
    assert fence.rejected == 2


def test_steering_state_and_wiresink_drop_stale_commands():
    async def case():
        s = Session(Config(decider="local", provider="fake:fixture"))
        s.mode, s.modes, s.consent, s.local = "drive", {"drive"}, True, False
        s.cmd_id = "c_0001"
        s.request = AsyncMock(return_value={"ok": True})
        f = Frame(_jpeg("white"), 200, 200, s.clock.now(), seq=7, meta={"display": 1})
        s.ring.push(f)

        sink = WireSink(s)
        # Stamp revision BEFORE user redirects.
        sink.steering_rev = s.steering.stamp()
        s.steering.bump("voice_activity")
        res = await sink.execute(parse_line("click 50 50", width=200, height=200), f)
        assert res.error == "stale_steering"
        s.request.assert_not_awaited()
        assert s.steering.dropped_stale == 1

        # Fresh revision executes normally and stamps steering_revision on the wire.
        sink.steering_rev = s.steering.stamp()
        res_ok = await sink.execute(parse_line("click 50 50", width=200, height=200), f)
        assert res_ok.error is None
        sent_item = s.request.await_args.kwargs["cmds"][0]
        assert sent_item["steering_revision"] == 1
        assert s.fence.get("c_0001").seq == f.seq
        await s.close()

    asyncio.run(case())


def test_quiet_period_nack_keeps_session_and_live_alive():
    async def case():
        s = Session(Config(decider="local", provider="fake:fixture"))
        s.mode, s.modes, s.consent = "drive", {"drive"}, True
        s.emit = AsyncMock()
        s.stop = AsyncMock()
        s.live_stop = AsyncMock()
        rev_before = s.steering.revision

        await s.receive(json.dumps({
            "type": "computer.input.nack",
            "data": {"scope": "quiet-period", "cmd_ids": ["c_1"], "released": [], "reason": "pointer_quiet_period"},
        }))
        assert s.steering.soft_nacks == 1
        assert s.steering.revision == rev_before + 1
        s.stop.assert_not_awaited()
        s.live_stop.assert_not_awaited()

        # Hard user-input still calls stop() safely.
        await s.receive(json.dumps({
            "type": "computer.input.nack",
            "data": {"scope": "user-input", "cmd_ids": ["c_2"], "released": []},
        }))
        s.stop.assert_awaited_once()
        s.live_stop.assert_not_awaited()
        await s.close()

    asyncio.run(case())


def test_tool_say_deduplicates_with_last_reply_and_russian_frame_mapping_error():
    from freefall.live.agent import LiveAgent
    from freefall.live.base import LiveEvent

    assert "кадр" in Session.INSTANT_ERRORS["no_frame_mapping"].lower()

    async def case():
        s = Session(Config(decider="local", provider="fake:fixture"))
        s.emit = AsyncMock()
        agent = LiveAgent(s, NS(name="fake:live", max_fps=1.0, prefers_crops=False), NS(), None)

        r1 = await agent.tool_say("Что именно вы хотите нарисовать под «ванилью»?")
        r2 = await agent.tool_say("Что именно вы хотите нарисовать под «ванилью»?")
        assert r1["ok"] is True and "deduped" not in r1
        assert r2["ok"] is True and r2.get("deduped") is True
        assert s.emit.await_count == 1

        # Subsequent duplicate turn_complete must also be suppressed.
        agent.agent_text = "Что именно вы хотите нарисовать под «ванилью»?"
        await agent._on_event(LiveEvent("turn_complete"))
        assert s.emit.await_count == 1
        await s.close()

    asyncio.run(case())
