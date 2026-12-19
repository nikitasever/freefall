"""Exercise both sides of VM restarts with a simulated guest process and real files."""
import asyncio
import json
from pathlib import Path
import threading
import time
import uuid

import pytest

from freefall.guest_checkpoint import Receipt
from freefall.isolated import Pool, plan
from freefall.providers.fake import FakeProvider
from freefall.recovery import Journal
from freefall.types import Frame
from freefall.vm_pool import Guests, Paused, get, put
from freefall.voice_auto import Clarify


@pytest.fixture
def guest(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import vm_guest
    return vm_guest


def job(text="Открой Paint", after=None):
    return dict(app="vm", query="Paint", text=text, after=after or [])


def test_resume_queue_and_keep_slot(tmp_path):
    async def case():
        seen = []
        async def offline(j, inputs):
            raise Paused("offline")
        async def execute(j, inputs):
            seen.append((j["text"], inputs))
            return "result", "ok"
        def emit(*a, **k):
            pass
        first = Journal(tmp_path, "same", tmp_path, vm_only=True)
        other = Journal(tmp_path, "same", tmp_path)
        assert first.path != other.path
        other.close()
        pool = Pool(offline, emit)
        pool.checkpoint = first.save
        pool.submit([job(), job("second", [1])])
        pool.entries[1].slot = 3
        token = pool.entries[1].output_id
        while pool.entries[1].state != "paused":
            await asyncio.sleep(.01)
        first.close()
        second = Journal(tmp_path, "same", tmp_path, vm_only=True)
        recovered = Pool(offline, emit)
        recovered.checkpoint = second.save
        second.restore(recovered)
        assert recovered.entries[1].slot == 3 and recovered.entries[1].output_id == token
        while recovered.entries[1].state != "paused":
            await asyncio.sleep(.01)
        recovered.execute = execute
        recovered.resume_paused()
        while recovered.entries:
            await asyncio.sleep(.01)
        assert seen == [("Открой Paint", []), ("second", ["result"])]
        assert not second.path.exists()
        second.close()
    asyncio.run(asyncio.wait_for(case(), 4))


class Window:
    def __init__(self, path):
        self.applied = []
        self.image = b"before"

    def current(self):
        return self

    def snapshot(self):
        return Frame(self.image, 640, 480, 0), {1: "edit"}

    def identity(self):
        return {"pid": 42, "created": 1234, "handle": 99}

    def apply(self, action):
        self.applied.append(action["op"])
        if action["op"] == "write":
            self.image = b"after"


def test_recover_after_guest_and_host_restart(guest, tmp_path):
    async def case():
        share = tmp_path / "share"
        storage = tmp_path / "private"
        a, b = share / "1", share / "2"
        a.mkdir(parents=True)
        b.mkdir()
        put(a/"ready.json", dict(session=uuid.uuid4().hex, apps=["Paint"], idle=True,
                                 recovery=3, time=time.time()))
        (a/"active.lock").write_text("another task")
        window = Window("program")
        starts = []
        class Factory:
            def __new__(cls, path):
                starts.append(path)
                return window
            @staticmethod
            def resume(path, identity):
                assert identity == window.identity()
                return window
        token = uuid.uuid4().hex
        slots = []
        for n in range(3):
            provider = FakeProvider(script=[json.dumps(dict(op="write", id=1, text="Hello")),
                                            json.dumps(dict(op="done", message="ok"))][min(n,1):])
            stop = threading.Event()
            worker = asyncio.create_task(guest.serve(b, {"Paint":"program"}, provider, stop,
                                                     lambda msg: None, Factory, storage))
            try:
                while not get(b/"ready.json"):
                    await asyncio.sleep(.01)
                task = asyncio.create_task(Guests(share).perform(job(), [], token=token,
                                           slot=2 if n else None, pin=slots.append))
                if n == 0:
                    while not window.applied:
                        if task.done():
                            task.result()
                        await asyncio.sleep(.01)
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                else:
                    assert (await task)[0] == "ok"
                    if n == 1:
                        payload = json.loads(provider.calls[0]["messages"][1].content)
                        assert payload["recent"][0]["op"] == "write"
                    else:
                        assert not provider.calls
            finally:
                stop.set()
                await worker
        assert (a/"active.lock").read_text() == "another task"
        assert starts == ["program"] and slots == [2]
        assert window.applied == ["write", "done"]
    asyncio.run(asyncio.wait_for(case(), 12))


def test_inflight_or_unknown_request_never_relaunched(guest, tmp_path):
    req = dict(token=uuid.uuid4().hex, app="Paint", text="test", context=[])
    provider = FakeProvider()
    with pytest.raises(Paused):
        Receipt(tmp_path, dict(req, resume=True), "path", provider.name)
    receipt = Receipt(tmp_path, req, "path", provider.name)
    receipt.save(phase="applying")
    with pytest.raises(Paused):
        asyncio.run(guest.run_task(req, "path", provider, lambda:None, print,
                                   lambda _: pytest.fail("duplicate launch"), receipt))
    with pytest.raises(Paused):
        Receipt(tmp_path, dict(req, text="other"), "path", provider.name)
    assert not provider.calls


def test_replan_from_unchanged_frame(guest):
    window = Window("test")
    provider = FakeProvider(script=["invalid", '{"op":"click","x":2,"y":3}',
        '{"op":"click","x":2,"y":3}', '{"op":"write","id":1,"text":"ok"}',
        '{"op":"done","message":"готово"}'])
    req = dict(app="Paint", text="test", context=[])
    assert asyncio.run(guest.run_task(req, "path", provider, lambda: None, print,
                                     lambda _: window)) == "готово"
    assert window.applied == ["click", "write", "done"]
    assert "No visible change" in provider.calls[2]["messages"][1].content


def test_retry_limit_and_refusal(guest):
    req = dict(app="Paint", text="test", context=[])
    for reply, count in [('{"op":"blocked","message":"permission"}', 1), ('bad', 4)]:
        window = Window("path")
        provider = FakeProvider(script=reply)
        with pytest.raises(Clarify):
            asyncio.run(guest.run_task(req, "path", provider, lambda: None, print, lambda _: window))
        assert not window.applied and len(provider.calls) == count


def test_plan_repair_does_not_override_refusal():
    j = dict(app="notes", query="", text="запиши чай", after=[])
    good = json.dumps({"jobs":[j]})
    assert asyncio.run(plan(FakeProvider(script=["bad", good]), j["text"])) == [j]
    provider = FakeProvider(script=['{"jobs":[]}', good])
    with pytest.raises(Clarify):
        asyncio.run(plan(provider, j["text"]))
    assert len(provider.calls) == 1


def test_voice_restore_only_vm(guest, capsys):
    import voice_auto
    for vm, expected in ((True, "restore"), (False, "error")):
        req = dict(privatePool=True, vmOnly=vm, text="Восстанови очередь виртуальных машин.")
        asyncio.run(voice_auto.route(req, None, None))
        assert json.loads(capsys.readouterr().out.splitlines()[-1])["type"] == expected


def test_recover_temporary_provider_error(guest):
    from freefall.providers.base import ProviderError
    class Temporary:
        calls = 0
        async def stream(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise ProviderError("HTTP 503 from service")
            yield '{"op":"done","message":"ok"}'
    provider = Temporary()
    window = Window("path")
    req = dict(app="Paint", text="test", context=[])
    assert asyncio.run(guest.run_task(req, "path", provider, lambda: None, print,
                                     lambda _: window)) == "ok"
    assert window.applied == ["done"] and provider.calls == 2


def test_missing_original_slot_is_not_replaced(tmp_path):
    other = tmp_path / "2"
    other.mkdir()
    put(other/"ready.json", dict(session=uuid.uuid4().hex, apps=["Paint"], idle=True,
                                 recovery=3, time=time.time()))
    with pytest.raises(Paused):
        asyncio.run(Guests(tmp_path).perform(job(), [], token=uuid.uuid4().hex,
                                            slot=1, pin=lambda _: pytest.fail("repinned")))
    assert not (other/"request.json").exists()
