import asyncio
import random
import sys
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from freefall.instant import windows_notches
from freefall.live.intent36 import route
from freefall.server.scroll_check import moved
from freefall.types import Frame
from test_server import DELETE, ack, client, frame, send, until


def page(seed=1):
    return Image.frombytes("L", (96, 230), random.Random(seed).randbytes(96 * 230))


def shot(im, seq=1):
    data = BytesIO()
    im.save(data, "JPEG", quality=90)
    return Frame(data.getvalue(), im.width, im.height, 0.1, seq=seq)


def test_motion_requires_direction_and_shared_content():
    im = page()
    original = im.crop((0, 0, 96, 144))
    first = shot(original)
    later = shot(im.crop((0, 15, 96, 159)), 2)
    assert moved(first, later, 48, 72, 0, 120)
    assert moved(later, first, 48, 72, 0, -120)
    assert not moved(first, later, 48, 72, 0, -120)
    assert not moved(first, first, 48, 72, 0, 120)
    assert not moved(first, shot(page(2).crop((0, 0, 96, 144))), 48, 72, 0, 120)
    ImageDraw.Draw(original).ellipse((28, 32, 54, 58), fill=255)
    assert not moved(first, shot(original), 48, 72, 0, 120)


def test_wheel_units():
    assert [windows_notches(v) for v in (0, 1, 120, 360, -360, 10**20)] == [0, -1, -1, -3, 3, -30]
    assert route("Прокрути немного вниз") == ("scroll", -1)
    assert route("Прокрути немного вверх") == ("scroll", 1)


def test_drive_requires_risky_confirmation_even_if_disabled():
    async def case():
        async with client("drive", drive_consent=True, confirmations=False) as (ws, s):
            work = asyncio.create_task(s.call("act", lines=[DELETE]))
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[0]
            assert not s.acted
    asyncio.run(case())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wire units")
@pytest.mark.parametrize("changed", [True, False])
def test_drive_planner_scroll_needs_motion(changed):
    async def case():
        async with client("drive", drive_consent=True) as (ws, s):
            b = s.brain()
            b.executor.planner_pixels = True
            im = page()
            s.ring.push(shot(im.crop((0, 0, 96, 144))), seq=18)
            work = asyncio.create_task(b.raw(["scroll 48 72 0 360"]))
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["line"] == "scroll 48 72 0 -3"
            await ack(ws, cmd)
            source = im if changed else page(2)
            s.ring.push(shot(source.crop((0, 15, 96, 159))), seq=19)
            await asyncio.wait_for(work, 2)
            assert bool(b.timings[-1].extra.get("error")) != changed
    asyncio.run(case())


def test_approval_is_invalid_after_changing_apps():
    async def case():
        async with client("drive", drive_consent=True) as (ws, s):
            await send(ws, "client.state", frontmost_app="Explorer")
            await send(ws, "bad")
            await until(ws, "error")
            work = asyncio.create_task(s.call("act", lines=[DELETE]))
            q = await until(ws, "confirm.request")
            await send(ws, "client.state", frontmost_app="Word")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            assert "denied" in (await work)[0]
            assert not s.acted
    asyncio.run(case())


@pytest.mark.parametrize("changed", [True, False])
def test_drive_menu_requires_new_evidence_without_repeating_click(changed):
    from freefall.providers.fake import FakeProvider
    from freefall.decide.fake import FakeDecider

    async def case():
        async with client("drive", drive_consent=True) as (ws, s):
            b = s.brain()
            b.cfg.app_response_timeout_s = 0.05
            b.provider = FakeProvider(script=['click 45 30\ndone "Menu opened"\n'])
            b.decider = FakeDecider({"risk": 0, "step_done": 0.99})
            b.gate.decider = b.decider
            job = asyncio.create_task(b.run("Открой меню Создать и ничего не создавай"))
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["line"] == "click 45 30"
            await ack(ws, cmd)
            await ws.send(frame(18, "gray" if changed else "white"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            done = (await until(ws, "computer.commands"))["cmds"][0]
            assert done["line"].startswith("done ")
            await ack(ws, done)
            result = await asyncio.wait_for(job, 2)
            assert result.status == ("done" if changed else "unverified")
            assert len(s.acted) == 1
    asyncio.run(case())
