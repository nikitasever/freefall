import asyncio
import json
from pathlib import Path
import threading
import uuid

import pytest
from PIL import Image

from freefall import isolated
from freefall.delivery import stage, receive
from freefall.providers.fake import FakeProvider
from freefall.quality import renders
from freefall.types import Frame
from freefall.vm_pool import Guests, Paused, get
from freefall.voice_auto import Clarify


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import isolated_worker
    return isolated_worker


def job(app, text):
    return dict(app=app, text=text, after=[], query="")


def test_local_no_api_no_vm(worker, monkeypatch, tmp_path):
    monkeypatch.setattr(isolated, "catalog", lambda: pytest.fail("VM lookup"))
    jobs = asyncio.run(isolated.plan(None, "Посчитай 125 умножить на 37"))
    body, _ = asyncio.run(worker.execute(None, jobs[0], [], tmp_path))
    assert body.endswith("4625")
    assert next(tmp_path.glob("*.txt")).read_text("utf-8-sig") == body


def test_complex_deliverable(worker, tmp_path):
    steps = dict(steps=["fees", "compare"], criteria=["cite"])
    provider = FakeProvider(script=[json.dumps(steps), "draft1", "draft2", "report"])
    status = []
    result, _ = asyncio.run(worker.execute(provider, job("notes", "Сравни цены"), ["source"], tmp_path,
                                            progress=status.append))
    assert "draft1" in provider.calls[2]["messages"][1].content
    assert "draft2" in provider.calls[3]["messages"][1].content
    assert "cite" in provider.calls[3]["messages"][1].content
    assert result == "report" and len(status)==4 and len(list(tmp_path.iterdir())) == 1


def test_draw_recheck(worker, tmp_path):
    provider = FakeProvider(script=["line #000000 100 100 500 500",
        '{"ok":false,"issue":"missing circle"}', "oval #000000 100 100 500 500", '{"ok":true}'])
    asyncio.run(worker.execute(provider, job("png", "Нарисуй круг"), [], tmp_path))
    assert [c["images"] for c in provider.calls] == [0,1,0,1]
    assert "missing circle" in provider.calls[2]["messages"][1].content
    assert len(list(tmp_path.glob("*.png"))) == 1


def test_failed_review_does_not_publish(worker, tmp_path):
    provider = FakeProvider(script=["line #000000 100 100 500 500",
        '{"ok":false,"issue":"missing"}']*2)
    with pytest.raises(Clarify):
        asyncio.run(worker.execute(provider, job("png", "Нарисуй дом"), [], tmp_path))
    assert not list(tmp_path.iterdir())


def test_render_pdf_sample(tmp_path):
    pytest.importorskip("pypdfium2")
    path = tmp_path/"x.pdf"
    images = [Image.new("RGB",(200,300), color) for color in ("red","blue","green","yellow")]
    images[0].save(path, save_all=True, append_images=images[1:])
    frames = renders(path)
    assert len(frames)==3 and len({f.jpeg for f in frames})==3


def test_delivery_validation(tmp_path):
    guest, share, root = (tmp_path/x for x in ("guest","share","results"))
    guest.mkdir()
    share.mkdir()
    (guest/"abc.txt").write_text("ok")
    (guest/"other.exe").write_text("ignored")
    ident, token = uuid.uuid4().hex, uuid.uuid4().hex
    files = stage(guest, share, ident)
    assert len(files)==1
    for changes in (dict(ext="../bad"), dict(size=3), dict(sha256="0"*64)):
        with pytest.raises(Paused):
            receive(share, ident, token, [files[0]|changes], root)
        assert not list(root.iterdir())
    receive(share, ident, token, files, root)
    receive(share, ident, token, files, root)
    path = root/("vm-"+token)/"1.txt"
    assert path.read_text()=="ok"
    path.write_text("changed")
    with pytest.raises(Paused):
        receive(share, ident, token, files, root)
    assert path.read_text()=="changed"


def test_full_guest_export(worker, tmp_path):
    import vm_guest
    async def case():
        base = tmp_path/"VMs"
        folder = base/"1"
        folder.mkdir(parents=True)
        token = uuid.uuid4().hex
        output = tmp_path/"guest"/"outputs"/token
        stop = threading.Event()
        class Window:
            def __init__(self, path):
                (output/"demo.txt").write_text("Hello")
            def current(self):
                return self
            def snapshot(self):
                return Frame(b"picture", 420, 400, 0), {}
            def identity(self):
                return dict(pid=42, handle=8, created=1)
            def apply(self, action):
                assert action["op"]=="done"
        provider = FakeProvider(script=['{"op":"done","message":"Saved"}',
            '{"ok":false,"issue":"check title"}','{"op":"done","message":"Saved"}','{"ok":true}'])
        work = asyncio.create_task(vm_guest.serve(folder, {"Writer":"writer"}, provider, stop,
                     lambda _:None, Window, tmp_path/"guest"/"steps"))
        try:
            while not get(folder/"ready.json"):
                await asyncio.sleep(.01)
            guest = Guests(base, results=tmp_path/"Results")
            task = dict(job("vm", "Сохрани файл"), query="Writer")
            _, label = await guest.perform(task, [], token=token, pin=lambda _:None)
            assert "Results/vm-" in label
            assert (tmp_path/"Results"/("vm-"+token)/"1.txt").read_text()=="Hello"
            assert (output/"demo.txt").exists()
            assert not list(folder.glob("out-*.bin"))
            assert len(provider.calls)==4
            assert "check title" in provider.calls[2]["messages"][1].content
        finally:
            stop.set()
            await work
    asyncio.run(asyncio.wait_for(case(), 10))
