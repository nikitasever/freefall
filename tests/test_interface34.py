from pathlib import Path
from types import SimpleNamespace as Obj
from xml.etree import ElementTree as ET
import asyncio
import pytest
from PIL import Image
from freefall import gestures17,marker27
from freefall.voice_auto import Clarify
from test_tasks26 import make
from test_live32 import PLAN
from freefall.objects31 import decode

ROOT=Path(__file__).resolve().parents[1]


def test_bloom():
    with Image.open(ROOT/"assets/orbit34.png") as atlas:
        assert atlas.mode=="RGBA" and atlas.size==(768,768)
        frames=[atlas.crop((x,y,x+96,y+96)) for y in range(0,768,96) for x in range(0,768,96)]
        assert len({im.tobytes() for im in frames})==64
        for im in frames:
            assert im.getpixel((0,0))[3]==0
            assert im.getpixel((48,48))[3]==255
            assert im.getbbox()[0]>0 and im.getbbox()[2]<96


def test_panel():
    src=(ROOT/"scripts/freefall-windows.ps1").read_text()
    doc=ET.fromstring(src.split("$xaml = @'\n")[1].split("\n'@")[0])
    names={x.get("{http://schemas.microsoft.com/winfx/2006/xaml}Name"):x for x in doc.iter()}
    assert {"Toast34","Bloom34","Shelf34","Capsule34","Cards34","Halt27"}<=names.keys()
    assert doc.get("ShowActivated")=="False" and names["Reply27"].get("IsHitTestVisible")=="False"
    assert names["Halt27"].get("Focusable")=="False"
    code=src.split("function Update-Bloom34")[1].split("$script:fold27 = $false")[0]
    assert all(x not in code for x in ("SetForegroundWindow","Activate(",".Focus(","SetCursorPos"))
    assert "ClientAreaAnimation" in code and "IsMouseOver" in code


def test_motion():
    path=[marker27.glide((0,20),(90,-20),i/1000) for i in range(0,80,4)]
    assert path[0]==(0,20) and path[-1]==(90,-20)
    assert all(a[0]<=b[0] and a[1]>=b[1] for a,b in zip(path,path[1:]))
    assert marker27.glide((0,20),(1500,100),.01)==(1500,100)


def test_halo(monkeypatch):
    monkeypatch.setattr(marker27,"number",10002)
    assert marker27.sprite(62,"target").tobytes()!=marker27.sprite(62,"click").tobytes()


def test_stale_after_highlight():
    calls=[]
    c=object.__new__(gestures17.Client)
    c.root=1
    c.gui=Obj(GetWindowRect=lambda h:(0,0,480,320),ClientToScreen=lambda h,p:p)
    c.valid=lambda h:None
    c.check=lambda:None
    c.pointer=Obj(highlight=lambda h,p:calls.append(p))
    c.resolve=lambda p:2 if not calls else 3
    c.dispatch=lambda *args:pytest.fail("unexpected action")
    with pytest.raises(Clarify,match="подсветки"):
        c._perform([(32,32)],False)
    assert calls==[(32,32)]


def test_two_minis(make):
    async def case():
        s=make()
        events=[]
        s.notify=lambda name,**kw:events.append((name,kw))
        a,b=s.scenes.create(),s.scenes.create()
        for c in (a,b):
            c.change(decode(PLAN))
            c.paused=True
            s.scenes.refresh(c)
        await asyncio.gather(*s.scenes.timers.values())
        assert {k for k,_ in events}=={"thumb34","scene32"}
        assert all((s.scenes.root.parent/v["path"]).is_file() if s.scenes.root.name=="Results" else (s.scenes.root/v["path"][8:]).is_file() for k,v in events)
        s.scenes.drop(a.n)
        assert events[-1]==("thumb34",dict(number=a.n,path=""))
        await s.close(True)
    asyncio.run(case())
