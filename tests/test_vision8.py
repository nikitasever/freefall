import asyncio
from PIL import Image
import pytest
from freefall.vision8 import request,cycle,decide,Clarify

@pytest.mark.parametrize("cmd",["/seek Word hi","/fill Excel A1==1","/fill Excel XFE1=4","/fill Excel A1=2;a1=3","/layers Photoshop a;","/vision desktop test"])
def test_block(cmd):
    with pytest.raises(Clarify):
        request(cmd)

def test_cycle():
    _,spec=request("/fill Excel B2=42;C2=15")
    calls=[]
    actions=iter(["2","1","done"])
    async def think(frame,data):
        action=next(actions)
        assert action in data["allowed"]
        return action,"ok"
    asyncio.run(cycle(spec,lambda:Image.new("RGB",(5,5)),calls.append,think,print,0))
    assert calls==[["cell","C2","15"],["cell","B2","42"]]

def test_replan():
    _,spec=request("/seek Edge footer")
    calls=[]
    frames=iter(["red","blue"]+["red"]*6)
    actions=iter(["down","up","down","done"])
    async def think(*a):
        return next(actions),"ok"
    def perform(cmd):
        calls.append(cmd)
        if len(calls)==1:
            raise Clarify("Дальнейшая прокрутка недоступна.")
    asyncio.run(cycle(spec,lambda:Image.new("RGB",(5,5),next(frames)),perform,think,print,0))
    assert calls==[["scroll",1],["scroll",3]]

def test_uncertain():
    _,spec=request("/layers Illustrator Свет")
    calls=[]
    async def think(*a):
        return "1","ok"
    def perform(cmd):
        calls.append(cmd)
        raise Clarify("busy")
    with pytest.raises(Clarify):
        asyncio.run(cycle(spec,lambda:Image.new("RGB",(5,5)),perform,think,print,0))
    assert len(calls)==1

def test_observe():
    _,spec=request("/vision Chrome test")
    frames=iter(["red","red","blue"])
    calls=[]
    async def think(frame,data):
        calls.append(frame)
        assert data["allowed"]==["wait","stop"]
        return ("wait" if len(calls)==1 else "stop"),"ok"
    with pytest.raises(Clarify):
        asyncio.run(cycle(spec,lambda:Image.new("RGB",(5,5),next(frames)),None,think,print,0))
    assert len(calls)==2

def test_model():
    class Fake:
        async def stream(self,messages,images,max_tokens):
            assert len(images)==1
            yield '{"action":"click","note":"abc"}'
    with pytest.raises(Clarify):
        asyncio.run(decide(Fake(),Image.new("RGB",(3,3)),dict(allowed=["wait"])))

def test_guard_no_retry():
    _,spec=request("/vision Chrome test")
    calls=[]
    async def think(*a):
        calls.append(1)
        raise Clarify("active")
    with pytest.raises(Clarify,match="active"):
        asyncio.run(cycle(spec,lambda:Image.new("RGB",(5,5)),None,think,print,0))
    assert len(calls)==1


def test_session_route(tmp_path,monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    async def run():
        actions=[]
        async def hold(app,commands,report):
            actions.append((app,commands))
            await asyncio.Event().wait()
        pool=u.DirectPool(hold,lambda *a,**k:None)
        s=u.Session(None,u.Journal(tmp_path,"fake",tmp_path),office=pool)
        s.provider_name="demo"
        await s.command("/seek Chrome контакты")
        await s.command("/vision Excel заголовок")
        await asyncio.sleep(.01)
        assert len(actions)==2 and actions[0][1]["vision"]["mode"]=="seek"
        s.cancel(10001)
        await asyncio.sleep(.01)
        assert list(pool.active)==["Excel"]
        await s.close(True)
    asyncio.run(run())
