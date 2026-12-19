import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
from PIL import Image,ImageDraw
import pytest
from freefall import workspace27 as w, parallel23 as p, marker27, desktop10 as d
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify

@pytest.fixture
def s(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    session=u.Session(FakeProvider(),u.Journal(tmp_path,"fake",tmp_path),lambda *a,**kw:None)
    session.desktop.catalog=lambda:[d.Target(n,n,1,stem,stem) for n,stem in enumerate(["mspaint","chrome","krita"],1)]
    return session


@pytest.mark.parametrize("existing",[False,True])
def test_interrupt_note(s,existing):
    async def case():
        windows=s.desktop.catalog()
        if existing:
            windows.append(d.Target(4,4,1,"notepad","Untitled"))
        s.desktop.catalog=lambda:windows
        started=[]
        end=asyncio.Event()
        stopped=asyncio.Event()
        async def hold(key,c,report):
            started.append(key)
            if key.startswith("mspaint"):
                await end.wait()
                report("done","ok")
            else:
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
        s.office.execute=hold
        await s.command("Нарисуй снеговика в Paint")
        await s.command("Подтверждаю")
        await asyncio.sleep(.01)
        await s.command("Открой Блокнот справа и напиши три пункта")
        assert s.dialog.draft.mode=="notes27"
        assert len(started)==1
        await s.command("Подтверждаю")
        await asyncio.sleep(.01)
        assert len(started)==2
        s.accept("Останови только Блокнот")
        await asyncio.wait_for(stopped.wait(),1)
        await asyncio.sleep(.01)
        assert list(s.office.active)==["mspaint [1]"]
        end.set()
        assert await s.office.active["mspaint [1]"][1]
        await s.close(True)
    asyncio.run(case())


def test_workspace(s,monkeypatch):
    current={t.hwnd:(10*t.hwnd,20,530,350) for t in s.desktop.catalog()}
    old=current.copy()
    monkeypatch.setattr(w.layout,"screens",lambda:[(-1000,0,0,800)])
    monkeypatch.setattr(w,"rect",lambda t:current[t.hwnd])
    def apply(rows,areas,positions):
        for row,pos in zip(rows,positions):
            current[row[0].hwnd]=pos
    monkeypatch.setattr(w.layout,"apply",apply)
    async def case():
        await s.command("Расставь окна Paint, Chrome и Krita 25/25/50")
        assert current==old
        await s.command("Подтверждаю")
        assert list(current.values())==[(-1000,0,250,800),(-750,0,250,800),(-500,0,500,800)]
        await s.command("Верни расположение окон")
        before=current[1]
        current[1]=old[1]
        with pytest.raises(Clarify):
            await s.command("Подтверждаю")
        current[1]=before
        await s.command("Восстанови раскладку")
        await s.command("Подтверждаю")
        assert current==old
        await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("count,mode",[(2,"поровну"),(3,"25/25/50"),(4,"четвертями"),(5,"сеткой"),(6,"сеткой")])
def test_tiles(count,mode):
    tiles=w.tiles((-731,13,300,800),count,mode)
    assert len(tiles)==count and sum(a*b for x,y,a,b in tiles)==1031*787
    for i,(x,y,a,b) in enumerate(tiles):
        for u,v,c,e in tiles[i+1:]:
            assert x+a<=u or u+c<=x or y+b<=v or v+e<=y


def test_resume():
    points=[(5,5),(10,10),(15,15),(20,20)]
    calls=[]
    def perform(path,stroke):
        calls.append(path)
        if len(calls)==1:
            raise p.gesture.Busy("pause")
    fake=NS(perform=perform,last_index=1,check=lambda:None)
    checks=[]
    p.continue_stroke(fake,points,lambda i,path:checks.append(i),lambda *a:None,lambda _:None)
    assert checks==[1] and calls==[points,points[1:]]


def test_outside():
    blank=Image.new("RGB",(100,100),"white")
    after=blank.copy()
    ImageDraw.Draw(after).line((20,20,40,40),fill="black")
    assert p.localized(blank,after,(10,10,110,110),[(30,30),(50,50)])
    after.putpixel((90,90),(0,0,0))
    with pytest.raises(Clarify):
        p.localized(blank,after,(10,10,110,110),[(30,30),(50,50)])


def test_marker():
    im=marker27.sprite()
    assert im.getpixel((1,1))[3]>0 and im.getpixel((31,0))[3]==0
    assert len(im.convert("RGBa").tobytes("raw","BGRa"))==4096


def test_notes():
    provider=FakeProvider(script=["invalid",'["А","Б","В"]'])
    assert asyncio.run(w.generate(provider,"пример"))=="1. А\r\n2. Б\r\n3. В"
