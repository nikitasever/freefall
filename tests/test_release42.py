import asyncio
from types import SimpleNamespace as NS
import pytest
from PIL import Image
from freefall import resume42 as r, steps12,desktop10,windows7,vision8,visual16
from freefall.voice_auto import Clarify

target=dict(hwnd=110,pid=11,born=100.0,app="demo",title="Demo")
spec=dict(target=target,op="steps",value=[["scroll","","вниз"],["scroll","","вверх"]])
def image(n):
    return Image.new("RGB",(10,10),(n,0,1))
@pytest.fixture(autouse=True)
def base(tmp_path,monkeypatch):
    monkeypatch.setattr(r,"BASE",tmp_path)
def guard():pass
guard.target=NS(**target)
guard.after_input=guard
def log(*a,**kw):pass

def test_chain(monkeypatch):
    calls=[]
    def act(rows,ui,op,label,value,g):
        calls.append(value)
        return "Проверено"
    monkeypatch.setattr(desktop10,"perform",act)
    monkeypatch.setattr(windows7,"capture",lambda *a,**k:image(len(calls)))
    def execute(s,c,report):
        return steps12.execute(s["value"],lambda:[],None,guard,report)
    def interrupt(*args):
        if args[1].startswith("1. "):raise InterruptedError()
    with pytest.raises(Clarify):
        r.run(spec,lambda:True,interrupt,execute)
    key=next(r.BASE.glob("*.state")).stem
    assert r.load(key)["progress"]["count"]==1
    r.run(dict(spec,resume42=key),lambda:True,log,execute)
    assert calls==["вниз","вверх"]
    assert not list(r.BASE.glob("*.state"))

def test_uncertain():
    def crash(s,c,report):
        report.point42.start(image(1))
        report.point42.before()
        raise InterruptedError()
    with pytest.raises(InterruptedError):r.run(spec,None,log,crash)
    key=next(r.BASE.glob("*.state")).stem
    with pytest.raises(Clarify):r.run(dict(spec,resume42=key),None,log,crash)
    with pytest.raises(Clarify):r.command(None,"продолжи задачу окна "+key)

def test_binding(monkeypatch):
    key="abc123456789"
    point=r.Point(key,spec,False)
    point.start(image(1))
    with pytest.raises(Clarify):r.Point(key,spec,True).start(image(2))
    sent=[]
    s=NS(office=NS(dispatch_group=sent.append),notify=log)
    monkeypatch.setattr(desktop10,"catalog",lambda:[desktop10.Target(**dict(target,born=200))])
    with pytest.raises(Clarify):r.command(s,"продолжи задачу окна "+key)
    assert not sent
    monkeypatch.setattr(desktop10,"catalog",lambda:[desktop10.Target(**target)])
    with r.lock(key):
        with pytest.raises(Clarify):r.command(s,"забудь задачу окна "+key)
    assert r.command(s,"продолжи задачу окна "+key)
    assert sent[0]["demo/110"]["desktop"]["resume42"]==key
    r.command(s,"забудь задачу окна "+key)
    assert not point.path.exists()

def test_visual_resume(monkeypatch):
    point=r.Point("abcdabcdabcd",dict(spec,op="visual16"),False)
    point.commit(image(1),completed=[],history=[dict(action="first")],count=1)
    def report(*a):pass
    report.point42=point
    async def decide(provider,frame,data):
        assert data["history"]==[dict(action="first")]
        return dict(done="OK")
    monkeypatch.setattr(visual16,"decide",decide)
    monkeypatch.setattr(visual16,"policy",lambda goal:[])
    assert asyncio.run(visual16.cycle("проверить",None,lambda:(image(1),[]),None,guard,report))=="OK"

def test_long_monitor(monkeypatch):
    elapsed=0
    calls=0
    async def sleep(seconds):
        nonlocal elapsed
        elapsed+=seconds
    monkeypatch.setattr(asyncio,"sleep",sleep)
    async def think(frame,data):
        nonlocal calls
        calls+=1
        assert len(data["history"])<=8
        if calls in (10,11,12,13):raise ConnectionError()
        if elapsed>=8*3600:return "stop","end42"
        return "wait","ok"
    events=[]
    def report(state,msg):
        if "связ" in msg or "восстановлено" in msg:events.append(state)
    with pytest.raises(Clarify,match="end42"):
        asyncio.run(vision8.cycle(dict(mode="vision",items={}),lambda:image(calls%255),None,think,report,2))
    assert calls>14000 and events==["paused","running"]

def test_watch_resume(monkeypatch):
    point=r.Point("fedcba987654",dict(spec,op="monitor"),False)
    point.commit(image(1),history=[["wait","last"]],count=30)
    def report(*a):pass
    report.point42=point
    frames=iter([image(1),image(2)])
    async def think(frame,data):
        assert frame.getpixel((0,0))[0]==2 and data["history"]==[["wait","last"]]
        return "stop","end42"
    with pytest.raises(Clarify,match="end42"):
        asyncio.run(vision8.cycle(dict(mode="vision",items={}),lambda:next(frames),None,think,report,0))

def test_same_window_serialized():
    def outer(s,c,report):
        with pytest.raises(Clarify,match="занята"):
            r.run(spec,c,log,lambda *a:pytest.fail("concurrent write"))
        return "ok"
    assert r.run(spec,None,log,outer)=="ok"

def test_no_global_input():
    import ast
    from pathlib import Path
    for module in (r,steps12,visual16,desktop10):
        tree=ast.parse(Path(module.__file__).read_text("utf8"))
        forbidden={"SetCursorPos","SendInput","mouse_event","keybd_event","SetFocus","SetForegroundWindow","AttachThreadInput","SetActiveWindow"}
        assert not any(isinstance(n,ast.Attribute) and n.attr in forbidden for n in ast.walk(tree))
