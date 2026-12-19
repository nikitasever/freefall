import asyncio
from pathlib import Path
from xml.etree import ElementTree as ET
import pytest
from freefall import control49
from freefall.meter52 import Meter

root=Path(__file__).resolve().parents[1]
src=(root/"scripts/freefall-windows.ps1").read_text("utf8")

def test52_xaml():
    tree=ET.fromstring(src.split("$xaml = @'\n")[1].split("\n'@")[0])
    names={c.get("{http://schemas.microsoft.com/winfx/2006/xaml}Name"):c for c in tree.iter()}
    assert len(names["Pulse52"])==5
    assert names["Pulse52"].get("IsHitTestVisible")=="False"
    assert tree.get("ShowActivated")=="False"
    assert names["TaskScroll26"].get("VerticalScrollBarVisibility")=="Auto"

def test52_nonactivating():
    code=src.split("function Get-Area52")[1].split("function Update-BackgroundList")[0]
    for name in ("SetForegroundWindow","SetCursorPos",".Activate(",".Focus(","SendKeys","GetDC("):
        assert name not in code
    assert "FromHandle" in code and "TransformFromDevice" in code
    assert "$b.Focusable=$false" in code
    assert "ReferenceEquals" in code
    assert "$TaskStack26.Children.Clear()" not in code

def test52_level():
    meter=Meter()
    for amp,expect in [(0,0),(32767,100),(0,0)]:
        values=[meter.feed(amp.to_bytes(2,"little")*480) for _ in range(3)]
        assert values==[None,None,expect]

@pytest.mark.asyncio
async def test52_meter_bridge(monkeypatch):
    import voice_auto
    async def mic():
        for i in range(12):yield b"\0\x10"*480,16000
    events=[]
    monkeypatch.setattr(voice_auto,"mic_chunks",mic)
    monkeypatch.setattr(voice_auto,"emit",lambda kind,**data:events.append((kind,data)))
    q=asyncio.Queue()
    q.notify_speech=q.meter52=True
    await voice_auto.capture(q)
    assert events[0][0]=="speech_start"
    assert len(events)==5
    assert all(k=="meter52" and set(d)=={"level"} and 0<d["level"]<=100 for k,d in events[1:])

@pytest.mark.asyncio
async def test52_preview_dispatch():
    from direct_worker import DirectPool
    events=[]
    async def execute(app,commands,report):
        report("preview52","Background-001122334455 draw")
        report("running","test")
        report("done","ok")
    pool=DirectPool(execute,lambda k,**kw:events.append((k,kw)))
    assert await pool.run("draw",7,{"control49":{}})
    assert events[0]==("preview52",{"number":7,"message":"Background-001122334455 draw"})
    assert await pool.run("other",8,{"other":{}})
    assert len([e for e in events if e[0]=="preview52"])==1

def test52_real_files(monkeypatch,tmp_path):
    import json
    monkeypatch.setattr(control49,"RESULTS",tmp_path)
    lesson=tmp_path/"task.json"
    lesson.write_text(json.dumps({"strokes":[dict(color="#123456",points=[[20,50],[120,120]],width=4)]}))
    events=[]
    control49.run("draw",str(lesson),1,lambda:True,lambda *a:events.append(a))
    kind,payload=events[0]
    folder,mode=payload.split()
    assert kind=="preview52" and mode=="draw"
    for engine in ("vector","raster"):
        assert (tmp_path/folder/(engine+"-live.png")).stat().st_size>100
