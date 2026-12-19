import asyncio
from types import SimpleNamespace as NS
import pytest
from PIL import Image
from freefall import autonomy29 as a,visual16 as v,parallel23 as p,desktop10 as d
from freefall.learn20 import Library,Route
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify
from test_visual16 import UI,Element
from test_parallel23 import session

def test_independent_group(session):
    async def case():
        session.desktop.catalog=lambda:[d.Target(i,i,1,name,name) for i,name in enumerate(("mspaint","krita","Demo"),1)]
        started=[]
        end=asyncio.Event()
        async def execute(key,commands,report):
            spec=commands["desktop"]
            started.append(spec)
            await end.wait()
            report("failed" if spec.get("canvas29") else "done","test")
        session.office.execute=execute
        await session.command("Фоном в Paint нарисуй дом параллельно в Krita на холсте 100 100 600 400 нарисуй лес параллельно в Demo автономно найди вкладку Май")
        assert not started
        await session.command("Подтверждаю")
        workers=[task for _,task in session.office.active.values()]
        await asyncio.sleep(.03)
        assert [x["op"] for x in started]==["paint23","paint23","visual16"]
        assert started[1]["canvas29"]==[118,118,582,382]
        end.set()
        assert await asyncio.gather(*workers)==[True,False,True]
        await session.close(True)
    asyncio.run(case())

@pytest.mark.parametrize("body",["автономно отправь письмо","на холсте 10 5 400 300 нарисуй лес","автономно удали файл"])
def test_block(session,body):
    with pytest.raises(Clarify):
        p.prepare(session,"в Demo «Window 2» "+body)

@pytest.mark.parametrize("size,split",[((200,200),False),((600,500),True)])
def test_bad_area(size,split):
    client=NS(size=size,resolve=lambda xy: int(split and xy[0]>300))
    with pytest.raises(Clarify):
        a.region(client,[120,120,420,340])

@pytest.mark.parametrize("until",[0,1,100])
def test_wait(until):
    now=[0]
    def run():
        return a.wait_dialog(lambda:now[0]<until,lambda:None,lambda *_:None,lambda:now[0],lambda s:now.__setitem__(0,now[0]+s))
    if until>30:
        with pytest.raises(Clarify):run()
    else:
        assert run()==bool(until)

def test_identity_changed():
    def invalid():raise Clarify("changed")
    with pytest.raises(Clarify,match="changed"):
        a.wait_dialog(lambda:True,invalid,lambda *_:None,sleep=lambda _:None)

def test_scroll_memory(tmp_path):
    for i in range(2):
        item=Element(50033,"Данные")
        def snap():
            return Image.new("RGB",(90,90),"red" if item.calls else "blue"),[item.row]
        script=([] if i else ['{"id":1}'])+['{"ok":true,"evidence":"Май"}','{"done":"Май"}','{"ok":true}']
        provider=FakeProvider(script=script)
        route=Route(Library(tmp_path),"Demo","Май")
        assert asyncio.run(v.cycle("Найди Май",provider,snap,UI,lambda:None,lambda *_:None,object(),route))=="Май"
        assert item.calls==1 and route.hits==i
        assert [c["images"] for c in provider.calls]==([1,2,1,1] if not i else [2,1,1])

@pytest.mark.parametrize("changed",[True,False])
def test_failed_proof_no_replay(tmp_path,changed):
    item=Element(50019,"Май")
    def snap():
        return Image.new("RGB",(90,90),"red" if changed and item.calls else "blue"),[item.row]
    provider=FakeProvider(script=['{"id":1}','{"ok":false}'])
    route=Route(Library(tmp_path),"Demo","Май")
    with pytest.raises(Clarify):
        asyncio.run(v.cycle("Найди Май",provider,snap,UI,lambda:None,lambda *_:None,object(),route))
    assert item.calls==1 and not route.new

@pytest.mark.parametrize("reply,mark,valid",[
    ('{"rect":[100,100,900,900]}',False,True),
    ('{"rect":[100,100,900,900]}',True,False),
    ('{"rect":[100,100,1010,900]}',False,False),
    ('{}',False,False),('{"rect":[true,100,900,900]}',False,False)])
def test_locate(reply,mark,valid):
    frame=Image.new("RGB",(800,600),"white")
    frame.putpixel((1,1),(0,0,0))
    if mark:frame.putpixel((400,300),(230,230,230))
    provider=FakeProvider(script=[reply])
    if valid:
        assert a.locate(provider,"krita",frame)==[98,78,702,522]
    else:
        with pytest.raises(Clarify):a.locate(provider,"krita",frame)

def test_auto_group(session):
    session.desktop.catalog=lambda:[d.Target(i,i,1,name,name) for i,name in enumerate(("krita","inkscape"),1)]
    groups=p.prepare(session,"в Krita на белом холсте нарисуй лес параллельно в Inkscape на белом холсте нарисуй море")
    assert [g["desktop"]["canvas29"] for g in groups.values()]==["auto","auto"]
