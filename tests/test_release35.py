import asyncio
import json
from pathlib import Path
import hashlib
import httpx
import pytest
from test_tasks26 import make
from test_live32 import PLAN,START
from freefall import isolated,objects31 as art,local35
from freefall.config import Config


def test_discovery():
    visited=[]
    def handler(req):
        assert not req.headers.get("authorization")
        assert req.url.host=="localhost"
        visited.append(req.url.port)
        if req.url.port==1234:
            return httpx.Response(302,headers={"Location":"https://example.org/"})
        return httpx.Response(200,json={"data":[{"id":"qwen:7b"},{"id":"qwen:7b"},{"id":"bad\nid"}]})
    cfg=Config()
    cfg.base_urls["vllm"]="https://example.org/v1"
    assert asyncio.run(local35.discover(cfg,httpx.MockTransport(handler)))==["ollama:qwen:7b"]
    assert sorted(visited)==[1234,11434]


@pytest.mark.parametrize("cancel",[False,True])
def test_one_query_two_canvases(make,monkeypatch,cancel):
    async def case():
        s=make()
        calls=[]
        gate=asyncio.Event()
        async def fake(*args,**kw):
            calls.append(args)
            await gate.wait()
            return json.dumps(PLAN)
        monkeypatch.setattr(isolated,"ask",fake)
        s.accept(START)
        a=s.scenes.current
        s.accept(START)
        b=s.scenes.current
        await asyncio.sleep(.02)
        assert len(calls)==1
        if cancel:
            s.scenes.drop(a.n)
        gate.set()
        await asyncio.gather(*s.scenes.running.values(),return_exceptions=True)
        assert len(b.items)==2 and not s.scenes.inflight
        if not cancel:
            s.accept("Удали дом")
            assert len(a.items)==2 and len(b.items)==1
        await s.close(True)
    asyncio.run(case())


def test_incremental():
    items=art.decode(PLAN)
    image=None
    seen=[]
    for o in items:
        for line in o["lines"]:
            delta=[dict(o,lines=[line])]
            seen.extend(delta)
            image,data=art.next_frame(image,delta)
            assert data==art.png(art.render(seen))


def test_manifest(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import setup22 as setup
    src=tmp_path/"src"
    names=["BUILD.txt","runtime/python.exe","scripts/setup22.py","scripts/start-local.ps1"]
    for name in names:
        f=src/name
        f.parent.mkdir(exist_ok=True,parents=True)
        f.write_bytes(b"3501")
    files={n:hashlib.sha256((src/n).read_bytes()).hexdigest() for n in names}
    (src/"files35.json").write_text(json.dumps(files))
    assert setup.verify_tree(src,tmp_path/"copy")==3501
    (src/names[1]).write_bytes(b"bad")
    with pytest.raises(ValueError):
        setup.verify_tree(src)
    setup.commit(tmp_path,dict(auto=True,version=3501))
    (tmp_path/"Updates").mkdir()
    for n in (3501,3502):
        (tmp_path/"Updates/latest.json").write_text(json.dumps(dict(build=n)))
        assert setup.pending(tmp_path)==(n==3502)
