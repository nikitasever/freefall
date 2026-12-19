import asyncio,json,hashlib,csv
from pathlib import Path
import pytest,httpx
from freefall import local35
from freefall.config import Config
from freefall.providers import get_provider
from freefall.economy53 import Shared,current
from freefall.isolated import ask

def test53_signed(tmp_path,monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import setup22 as s
    s.commit(tmp_path,dict(version=5301,auto=True,current="before"))
    d=tmp_path/"Updates"
    d.mkdir()
    content=b"test data"
    file=d/"Freefall-5302.zip"
    file.write_bytes(content)
    info=dict(build=5302,sha256=hashlib.sha256(content).hexdigest())
    manifest=d/"latest.json"
    manifest.write_text(json.dumps(info))
    installed=[]
    monkeypatch.setattr(s,"install",lambda home,archive,auto,report,version:installed.append(archive.read()))
    with pytest.raises(ValueError):s.update(tmp_path,print)
    signing=Ed25519PrivateKey.generate()
    (tmp_path/"publisher53.pub").write_text(signing.public_key().public_bytes_raw().hex())
    with pytest.raises(ValueError):s.update(tmp_path,print)
    info["signature"]=signing.sign(s.update_message(info["build"],info["sha256"])).hex()
    manifest.write_text(json.dumps(info))
    file.write_bytes(b"bad")
    with pytest.raises(ValueError):s.update(tmp_path,print)
    assert not installed
    file.write_bytes(content)
    assert s.update(tmp_path,print) and installed==[content]
    manifest.write_text(json.dumps(dict(info,build=5303)))
    with pytest.raises(ValueError):s.update(tmp_path,print)

@pytest.mark.asyncio
async def test53_local():
    def handle(req):
        assert not req.headers.get("authorization")
        if req.url.port==8080:return httpx.Response(200,json={"data":[dict(id="test-model")]})
        return httpx.Response(404)
    cfg=Config()
    specs=await local35.discover(cfg,httpx.MockTransport(handle),include_llama=True)
    assert specs==["llamacpp:test-model"]
    p=get_provider(specs[0],cfg)
    assert p.base_url=="http://127.0.0.1:8080/v1" and "authorization" not in p.headers()
    cfg.base_urls["llamacpp"]="https://example.org/v1"
    with pytest.raises(ValueError):get_provider(specs[0],cfg)

@pytest.mark.asyncio
async def test53_merge():
    class Stub:
        calls=0
        async def stream(self,*args,**kw):
            self.calls+=1
            await asyncio.sleep(.02)
            yield "ok"
    p=Stub()
    hits=[]
    group=Shared(lambda:hits.append(1))
    tok=current.set(group)
    try:
        tasks=[asyncio.create_task(ask(p,"prompt",s)) for s in ["a","a","b"]]
        await asyncio.sleep(.005)
        tasks[0].cancel()
        results=await asyncio.gather(*tasks,return_exceptions=True)
        assert results[1:]==["ok","ok"] and p.calls==2 and hits==[1]
        assert not group.live
        await ask(p,"prompt","a")
        assert p.calls==3
    finally:current.reset(tok)

def test53_pairs(tmp_path):
    import compare53 as c
    c.prepare(tmp_path)
    assert "0 из 18" in c.compare(tmp_path)
    path=tmp_path/"results.csv"
    with path.open(encoding="utf-8-sig") as f:rows=list(csv.reader(f,delimiter=";"))
    for i in [1,2,3]:rows[i][3:]=["1","7,5","0","0","4","225"]
    with path.open("w",encoding="utf-8-sig",newline="") as f:csv.writer(f,delimiter=";").writerows(rows)
    report=c.compare(tmp_path)
    assert "1 из 18" in report and report.count("7.5")==2
