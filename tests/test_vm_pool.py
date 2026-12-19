"""Simulate guest windows. Exercise the real folder protocol, planner and scheduler."""
import asyncio
import json
from pathlib import Path
import threading
import time
import uuid

import pytest

from freefall import isolated
from freefall.providers.fake import FakeProvider
from freefall.vm_pool import Guests, catalog, get, put, valid_request
from freefall.voice_auto import Clarify


@pytest.fixture
def guest(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import vm_guest
    return vm_guest


def job(name):
    return dict(app="vm", query=name, text="Открой " + name, after=[])


def test_strict_routing(monkeypatch):
    monkeypatch.setattr(isolated, "catalog", lambda: ["Krita"])
    def plan(j, mode=True):
        return asyncio.run(isolated.plan(FakeProvider(script=json.dumps({"jobs":[j]})), j["text"], vm_only=mode))
    assert plan(job("Krita")) == [job("Krita")]
    for j in (job("Inkscape"), dict(job("Krita"), app="notes", query="")):
        with pytest.raises(Clarify):
            plan(j)
    with pytest.raises(Clarify):
        plan(job("Krita"), False)
    monkeypatch.setattr(isolated, "catalog", lambda: [])
    with pytest.raises(Clarify):
        plan(job("Krita"))


def test_bad_request():
    session = uuid.uuid4().hex
    req = dict(id=uuid.uuid4().hex,session=session,app="Krita",text="Открой",time=time.time(),context=[])
    assert valid_request(req,session,["Krita"])
    for delta in (dict(session="wrong"),dict(app="../notepad.exe"),dict(time=0),dict(id=None),dict(context=[42])):
        assert not valid_request(req|delta,session,["Krita"])


@pytest.mark.parametrize("op", [
    {"op":"shell"}, {"op":"click","x":-1,"y":0}, {"op":"click","x":True,"y":0},
    {"op":"drag","x":5,"y":5,"to_x":100,"to_y":5}, {"op":"write","id":9,"text":"abc"}])
def test_bad_ui(guest, op):
    with pytest.raises(Clarify):
        guest.verify_action(op,(100,100),{1:True})


class FakeWindow:
    def __init__(self, path):
        self.path = path
    def current(self):
        return self
    def snapshot(self):
        from freefall.types import Frame
        return Frame(b"mock",640,480,0), {}
    def apply(self, action):
        return action["op"]


def test_parallel_guests(guest,tmp_path):
    async def case():
        stop = threading.Event()
        started = set()
        class Window(FakeWindow):
            def __init__(self,path):
                super().__init__(path)
                started.add(path)
            def apply(self,action):
                assert len(started)==2
                return super().apply(action)
        workers = []
        apps = ["Krita","LibreOffice"]
        for i,name in enumerate(apps,1):
            folder=tmp_path/str(i)
            folder.mkdir()
            provider=FakeProvider(script=json.dumps(dict(op="done",message=name)))
            workers.append(asyncio.create_task(guest.serve(folder,{name:name},provider,stop,lambda s:None,Window)))
        try:
            await asyncio.sleep(.05)
            assert catalog(tmp_path)==apps
            guests=Guests(tmp_path)
            results=await asyncio.wait_for(asyncio.gather(*(guests.perform(job(a),[]) for a in apps)),5)
            assert [r[0] for r in results]==apps
            assert not guests.busy and not list(tmp_path.glob("*/request.json"))
        finally:
            stop.set()
            await asyncio.gather(*workers)
        assert not catalog(tmp_path)
    asyncio.run(case())


def test_stop_during_model_response(guest,tmp_path):
    async def case():
        folder=tmp_path/"1"
        folder.mkdir()
        stop=threading.Event()
        actions=[]
        class Window(FakeWindow):
            def apply(self,action):
                actions.append(action)
                return "done"
        provider=FakeProvider(script='{"op":"done","message":"x"}', first_token_s=1)
        worker=asyncio.create_task(guest.serve(folder,{"Test":"Test"},provider,stop,lambda s:None,Window))
        try:
            await asyncio.sleep(.05)
            task=asyncio.create_task(Guests(tmp_path).perform(job("Test"),[]))
            for _ in range(60):
                if provider.calls:
                    break
                await asyncio.sleep(.05)
            assert provider.calls
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            assert not get(folder/"lease.json")
            await asyncio.sleep(1.2)
            assert not actions
        finally:
            stop.set()
            await worker
    asyncio.run(case())


def test_offline(tmp_path):
    folder=tmp_path/"1"
    folder.mkdir()
    put(folder/"ready.json",dict(session=uuid.uuid4().hex,apps=["Test"],time=0,idle=True))
    with pytest.raises(Clarify):
        asyncio.run(Guests(tmp_path).perform(job("Test"), []))
    assert not (folder/"request.json").exists()
