import asyncio
from dataclasses import asdict,replace
from types import SimpleNamespace as NS
import pytest
from PIL import Image
from freefall import restart43 as a,resume42 as j,windows7
from freefall.voice_auto import Clarify

key="abababababab"
g="1"*32
old=a.Target(4,5,6.0,"Demo","Plan")
new=a.Target(14,15,16.0,"Demo","Plan")
spec=dict(op="steps",target=asdict(old),value=[["scroll","","вниз"]])
frame=Image.new("RGB",(10,10),"red")

@pytest.fixture
def point(tmp_path,monkeypatch):
    monkeypatch.setattr(j,"BASE",tmp_path)
    a.marker().write_text(g)
    monkeypatch.setattr(a,"signature",lambda t:["demo.exe",1,2,"demo"])
    monkeypatch.setattr(a,"catalog",lambda:[new])
    monkeypatch.setattr(a,"inactive",lambda t:True)
    monkeypatch.setattr(windows7,"capture",lambda *args,**kw:frame)
    p=j.Point(key,spec,False)
    p.commit(frame,count=1,remaining=[])
    return p

def test_reboot(point):
    cmd=a.plan(key,g,[new])
    def run(s,c,report):
        assert c() and s["target"]==asdict(new)
        assert report.point42.start(frame)==dict(count=1,remaining=[])
        return "ok"
    assert j.run(cmd,lambda:True,lambda *a:None,run)=="ok"
    assert not point.path.exists()

@pytest.mark.parametrize("windows",[[],[old],[old,new],[new,replace(new,hwnd=25)],[replace(new,title="Other")],[replace(new,app="Other")]])
def test_wrong_or_ambiguous(point,windows):
    assert not a.plan(key,g,windows)

def test_reject(point,monkeypatch):
    cmd=a.plan(key,g,[new])
    monkeypatch.setattr(a,"inactive",lambda t:False)
    assert not a.plan(key,g,[new])
    with pytest.raises(Clarify):j.run(cmd,None,None,None)
    monkeypatch.setattr(a,"inactive",lambda t:True)
    monkeypatch.setattr(windows7,"capture",lambda *args,**kw:Image.new("RGB",(10,10),"blue"))
    with pytest.raises(Clarify):j.run(cmd,None,None,None)
    monkeypatch.setattr(a,"signature",lambda t:["another.exe",1,2,"demo"])
    assert not a.plan(key,g,[new])

def test_pending_and_disable(point):
    assert not a.plan(key,"2"*32,[new])
    point.before()
    assert not a.plan(key,g,[new])
    point.commit(frame)
    assert j.command(NS(notify=lambda *a,**kw:None),"останови восстановление "+key)
    assert not a.plan(key,g,[new])

def test_control_loop(point,monkeypatch):
    called=[]
    async def restore(k,s):
        called.append(k)
        a.marker().unlink()
    monkeypatch.setattr(a,"restore",restore)
    sleep=asyncio.sleep
    async def tick(n):await sleep(0)
    monkeypatch.setattr(a.asyncio,"sleep",tick)
    async def run():await asyncio.wait_for(a.supervise(g),1)
    asyncio.run(run())
    assert called==[key]

def test_reopen_once(point,tmp_path,monkeypatch):
    import hashlib,psutil,subprocess,os
    path=tmp_path/"a.txt"
    path.write_text("test")
    exe=tmp_path/"notepad.exe"
    (tmp_path/"notepad43").touch()
    d=point.data
    d["text43"]=[str(path),hashlib.sha256(path.read_bytes()).hexdigest()]
    exe.touch()
    d["identity43"][:3]=[os.path.normcase(os.path.realpath(exe)),0,exe.stat().st_mtime_ns]
    monkeypatch.setattr(a,"classic",lambda t:exe)
    monkeypatch.setattr(psutil,"process_iter",lambda *a:[])
    monkeypatch.setattr(subprocess,"STARTUPINFO",lambda:NS(dwFlags=0),raising=False)
    monkeypatch.setattr(subprocess,"STARTF_USESHOWWINDOW",1,raising=False)
    calls=[]
    monkeypatch.setattr(subprocess,"Popen",lambda args,**kw:calls.append((args,kw["startupinfo"].wShowWindow)))
    a.reopen(key,d,[])
    a.reopen(key,d,[])
    assert calls==[([str(exe),str(path)],4)]
