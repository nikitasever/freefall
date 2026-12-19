"""One real Hub with simultaneous private sessions, no OS input or API calls."""
import asyncio
from contextlib import AsyncExitStack
from pathlib import Path
import sys
import pytest
from PIL import Image
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server import Hub
from test_elements import FIELD, payload
from test_server import frame, send, until, ack
from ws_test_server import socket_dir, ws_endpoint


def test_parallel_sessions_keep_targets_and_cancel_separately(monkeypatch):
    async def run():
        hub = Hub(Config(provider="fake", decider="local", tts="off"))
        with socket_dir() as tmp:
            async with ws_endpoint(hub.websocket, tmp + "/ws") as connect, AsyncExitStack() as stack:
                clients = []
                for i in range(3):
                    ws = await stack.enter_async_context(connect("ws://localhost/v1/session"))
                    await send(ws, "session.create", mode="background", modes=["background"], target_app=f"{20+i}@100")
                    await until(ws, "session.created")
                    await ws.send(frame())
                    await send(ws, "media.frame.meta", seq=17, display=7)
                    await send(ws, "ax.elements", **payload(FIELD, table=f"app{i}"))
                    clients.append(ws)
                await asyncio.sleep(.05)
                sessions = sorted(hub.sessions, key=lambda s: s.target_app)
                assert len(sessions) == 3 and all(s.isolated_background for s in sessions)
                assert len({id(s.tasks) for s in sessions}) == 3
                jobs = [asyncio.create_task(s.call("act", lines=[f'type #1 "test{i}"'])) for i,s in enumerate(sessions)]
                # All three commands must be outstanding *before* any acknowledgement.
                events = await asyncio.gather(*(until(ws, "computer.commands") for ws in clients))
                for i, ev in enumerate(events):
                    cmd = ev["cmds"][0]
                    assert cmd["mode"] == "background" and cmd["element"]["table"] == f"app{i}"
                    assert cmd["line"] == f'type #1 "test{i}"'
                jobs[1].cancel()
                await asyncio.gather(jobs[1], return_exceptions=True)
                for i in (0, 2):
                    await ack(clients[i], events[i]["cmds"][0])
                    assert "ok" in (await jobs[i])[0]
                assert jobs[1].cancelled()
                for action in ('click 10 10', 'press enter', 'open "Paint"', 'focus #1'):
                    response = await sessions[0].call("act", lines=[action])
                    assert "ok" not in response[0], response
    asyncio.run(run())


def test_background_png_independent_of_desktop(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from draw_background import save_drawing
    async def run():
        params = (FakeProvider(script="loop #000000 100 200 300 400 500 100"), "test", tmp_path)
        first = await save_drawing(*params)
        with Image.open(first) as im:
            assert im.format == "PNG" and im.convert("L").getextrema()[0] < 100
        assert first != await save_drawing(*params)
        with pytest.raises(ValueError):
            await save_drawing(FakeProvider(script='open "Paint"'), "test", tmp_path)
        assert len(list(tmp_path.glob("*.png"))) == 2
    asyncio.run(run())
