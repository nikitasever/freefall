import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from freefall import parallel23 as p, desktop10 as d, gestures17 as g
from freefall.providers.fake import FakeProvider

@pytest.fixture
def session(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    s=u.Session(FakeProvider(),u.Journal(tmp_path,"fake",tmp_path),lambda *a,**kw:None)
    s.desktop.catalog=lambda:[d.Target(h,h if h==1 else 2,1,"mspaint" if h==1 else "Demo",f"Window {h}") for h in range(1,6)]
    return s


@pytest.mark.parametrize("fail",[True,False])
def test_overlap(session,fail):
    s=session
    async def case():
        started=[]
        end=asyncio.Event()
        async def execute(key,cmd,report):
            n=cmd["desktop"]["target"]["hwnd"]
            started.append(n)
            if n==1:
                await end.wait()
            report("failed" if n==1 and fail else "done","checked")
        s.office.execute=execute
        await s.command("Покажи окна")
        await s.command("Фоном в окне 1 нарисуй снеговика параллельно в окне 2 заполни поле Город текст Омск параллельно в окне 3 нажми 40 60 параллельно в окне 4 перетащи 10 20 в 50 60 после рисунка в окне 5 прочитай поле Итог")
        assert not started
        await s.command("Подтверждаю")
        workers=[t for _,t in s.office.active.values()]
        await asyncio.sleep(.02)
        assert sorted(started)==[1,2,3,4]
        end.set()
        await asyncio.gather(*workers)
        assert (5 in started)!=fail
        await s.close(True)
    asyncio.run(case())


def test_cancel_dependency(session):
    async def case():
        async def hold(*a):
            await asyncio.Event().wait()
        session.office.execute=hold
        await session.command("покажи окна")
        await session.command("фоном в окне один нарисуй дом после рисунка в окне два нажми 10 20")
        await session.command("подтверждаю")
        await asyncio.sleep(.01)
        session.office.cancel(10002)
        await asyncio.sleep(.01)
        assert len(session.office.active)==1
        assert not next(iter(session.office.active.values()))[1].cancelling()
        await session.close(True)
    asyncio.run(case())


def test_stale(session):
    async def case():
        await session.command("покажи окна")
        with pytest.raises(p.Clarify):
            await session.command("фоном в окне два нарисуй дом")
        with pytest.raises(p.Clarify):
            await session.command("фоном в окне два нажми 10 10 параллельно в окне два нажми 11 11")
        await session.command("фоном в окне два нажми 10 10")
        session.desktop.catalog=lambda:[]
        with pytest.raises(p.Clarify):
            await session.command("подтверждаю")
        assert not session.office.active
        await session.close(True)
    asyncio.run(case())


def test_release_on_interruption():
    events=[]
    def guard():
        if len(events)>1:
            raise p.Clarify("changed")
    with pytest.raises(p.Clarify):
        g.trace([(5,6),(8,9),(20,21)],lambda op,pos:events.append((op,pos)),guard)
    assert events==[(g.DOWN,(5,6)),(g.MOVE,(8,9)),(g.UP,(8,9))]


def test_relative_canvas():
    nodes=[NS(enabled=True,automation_id=k,rect=(100,150,700,400)) for k in ("image","scrollViewer")]
    box=p.canvas_box(nodes,(50,100),(800,600))
    assert box==(68,68,732,432)
    paths=p.strokes([("000000",[(0,0),(960,720)])],box)
    assert all(68<=x<=732 and 68<=y<=432 for path in paths for x,y in path)


def test_named_group(session):
    async def case():
        await session.command("Фоном в Paint нарисуй дом параллельно в Demo «Window 2» прочитай поле Итог")
        parts=session.dialog.draft.parts
        assert [c["desktop"]["target"]["hwnd"] for _,c in parts]==[1,2]
        assert not session.office.active
        old=session.desktop.catalog()
        session.desktop.catalog=lambda:old+[d.Target(12,13,1,"mspaint","Another")]
        with pytest.raises(p.Clarify):
            await session.command("Подтверждаю")
        assert not session.office.active
        await session.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("name,app",[("Крите","krita"),("GIMP","gimp-3.0"),("Adobe Photoshop","Photoshop"),("Paint.NET","paintdotnet"),("Блокноте","Notepad"),("Inkscape","inkscape")])
def test_named_editor(session,name,app):
    session.desktop.catalog=lambda:[d.Target(42,4,1,app,"Art")]
    group=p.prepare(session,"в "+name+" нажми 40 60")
    assert next(iter(group.values()))["desktop"]["op"]=="visual16"


def test_title_only(session):
    with pytest.raises(p.Clarify):
        p.prepare(session,"в окне «Window» нажми 40 60")
    assert list(p.prepare(session,"в окне «Window 3» нажми 40 60"))==["Demo [3]"]


def test_art_group(session):
    async def case():
        events=[]
        async def execute(key,c,report):
            events.append(key)
            report("done","ok")
        session.office.execute=execute
        await session.command("Фоном для Krita нарисуй дом после рисунка в окне «Window 4» прочитай поле Итог")
        assert not events
        await session.command("Подтверждаю")
        await asyncio.gather(*(t for _,t in session.office.active.values()))
        assert events==["Results/ORA","Demo [4]"]
        await session.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("fmt",["ora","svg"])
def test_editable(tmp_path,fmt):
    from freefall import paint,editor24
    import zipfile,io
    from PIL import Image
    from xml.etree import ElementTree as ET
    plan=paint.paths(["line #ff0000 1 1 99 99","line #0000ff 99 1 1 99"])
    with pytest.raises(p.Clarify):
        editor24.write(plan,fmt,tmp_path,lambda:False)
    assert not list(tmp_path.iterdir())
    file=editor24.write(plan,fmt,tmp_path,lambda:True)
    if fmt=="svg":
        assert [x.attrib["stroke"] for x in ET.parse(file).getroot()]==["#ff0000","#0000ff"]
    else:
        with zipfile.ZipFile(file) as z:
            assert z.read("mimetype")==b"image/openraster"
            assert len(ET.fromstring(z.read("stack.xml"))[0])==3
            assert Image.open(io.BytesIO(z.read("mergedimage.png"))).getpixel((50,50))==(0,0,255,255)
