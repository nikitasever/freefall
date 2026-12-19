import asyncio
import json
from pathlib import Path
from dataclasses import asdict
from PIL import Image,ImageDraw
import pytest
from freefall import continuity31 as c,project25 as p,desktop10 as d
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify
from test_tasks26 import make


def test_revise_slide_restarts_narration(make,monkeypatch,tmp_path):
    async def case():
        import apps15
        monkeypatch.setattr(apps15,"convert",None)
        gate=asyncio.Event()
        async def hold(*args):
            await gate.wait()
            return {}
        async def deck(provider,topic):
            return [dict(title="Слайд "+str(i),text=topic) for i in range(p.slide_count(topic))]
        monkeypatch.setattr(p,"artwork",hold)
        monkeypatch.setattr(p,"outline",deck)
        s=make()
        s.provider=FakeProvider(script=[json.dumps(["Первая версия подготовленного выступления."]*3),
                                       json.dumps(["Изменённая версия текста для выступления."]*5)])
        await s.command("Нарисуй горы и подготовь презентацию на 3 слайда и составь текст выступления")
        await s.project.work["speech"]
        assert s.project.cache["speech"].count("Первая")==3
        art=s.project.work["art"]
        s.accept("Измени презентацию, сделай пять слайдов")
        await s.project.work["speech"]
        assert s.project.work["art"] is art
        assert s.project.cache["speech"].count("Изменённая")==5
        gate.set()
        await s.project.task
        assert "Слайд 5." in next(tmp_path.glob("project-*/speech.txt")).read_text("utf-8-sig")
        await s.close(True)
    asyncio.run(case())


def test_bad_script_fallback():
    rows=[dict(title="Зима",text="Лес под снегом")]
    out=asyncio.run(c.narration(FakeProvider(script="[]"),"тема",rows))
    assert "Слайд 1. Зима" in out and "Лес под снегом" in out


def test_new_windows(make):
    async def case():
        s=make()
        await s.command("Нарисуй маяк в новом Paint и параллельно напиши три пункта о море в новом Блокноте")
        assert s.dialog.draft.mode=="parallel23"
        assert [x["fresh31"]["app"] for _,x in s.dialog.draft.parts]==["mspaint","notepad"]
        assert not s.office.active
        s.accept("отмена")
        await s.close(True)
    asyncio.run(case())


def test_after_drawing(make):
    from freefall.parallel23 import prepare
    groups=prepare(make(),"в новом Krita нарисуй птицу после рисунка в новом Блокноте напиши три пункта о птицах")
    assert groups["Новый notepad"]["after"]=="Новый krita"


def test_recovery(make,tmp_path,monkeypatch):
    monkeypatch.setattr(c,"BASE",tmp_path/"recovery")
    async def case():
        s=make()
        target=s.desktop.catalog()[1]
        spec=dict(op="paint23",value="нарисуй маяк",target=asdict(target),token31="a"*32,
                  provider=s.provider_name,event27="discard")
        area=(1,1,100,100)
        frame=Image.new("RGB",(99,99),"white")
        c.checkpoint(spec,area,[[(2,2),(4,4)]],0,frame,Path("paint-"+"a"*32+".png"),0)
        await s.command("Восстанови рисунки")
        assert s.dialog.draft.mode=="restore31"
        new=s.dialog.draft.parts[0][1]["desktop"]
        assert "event27" not in new and new["resume31"]
        assert c.resume(new,area,frame)["index"]==0
        frame.putpixel((1,1),(0,0,0))
        with pytest.raises(Clarify):
            c.resume(new,area,frame)
        s.desktop.catalog=lambda:[]
        with pytest.raises(Clarify):
            await s.command("подтверждаю")
        assert not s.office.active
        await s.close(True)
    asyncio.run(case())


def test_queued_detail(make,tmp_path,monkeypatch):
    monkeypatch.setattr(c,"BASE",tmp_path/"queue")
    s=make()
    token="b"*32
    s.office.tokens31={10001:token}
    s.accept("Добавь к рисунку маленький парусник")
    assert c.read(next(c.BASE.glob("*.part")))=="маленький парусник"
    im=Image.new("RGB",(600,400),"white")
    paths=c.detail(FakeProvider(script="line #333333 100 200 300 500 700 100 100 200"),token,
                   im,(0,0,600,400),[],lambda *args:None)
    assert paths and not list(c.BASE.glob("*.part"))


def test_slot_checks_whole_segment():
    blank=Image.new("RGB",(600,450),"white")
    area=(0,0,600,450)
    first=c.slot(blank,area,[])
    assert first
    assert c.slot(blank,area,[[(0,50),(599,50)]])!=first
    assert not c.slot(Image.new("RGB",blank.size,"red"),area,[])


@pytest.mark.parametrize("missing",[(3,4),(1,),(0,1),(2,3,7),(1,2,3,4,5,6)])
def test_repair_only_short_internal_gap(missing):
    path=[(12+i*9,20) for i in range(10)]
    image=Image.new("RGB",(115,60),"white")
    for i,point in enumerate(path):
        if i not in missing:
            image.putpixel(point,(0,0,0))
    assert bool(c.missing(image,(0,0,115,60),path))==(missing==(3,4))


def test_full_draw_restart(tmp_path,monkeypatch):
    from types import SimpleNamespace as NS
    import sys
    from freefall import parallel23 as par, windows7,providers,config,gestures17
    from freefall.act import uia
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    monkeypatch.setattr(c,"BASE",tmp_path/"recovery")
    monkeypatch.setattr(par,"__file__",str(tmp_path/"src"/"freefall"/"parallel23.py"))
    target=d.Target(11,2,1.0,"mspaint","Canvas")
    canvas=Image.new("RGB",(320,240),"white")
    paths=[[(40,50),(49,50),(58,50)],[(40,80),(49,80),(58,80)]]
    calls=[]
    class Client:
        size=canvas.size
        gui=NS(ClientToScreen=lambda *a:(0,0))
        def check(self):pass
        def perform(self,path,stroke):
            calls.append(path)
            ImageDraw.Draw(canvas).line(path,fill="black")
    monkeypatch.setattr(gestures17,"Client",lambda *a:Client())
    monkeypatch.setattr(par,"canvas_box",lambda *a:(18,18,302,222))
    monkeypatch.setattr(par,"strokes",lambda *a:paths)
    monkeypatch.setattr(uia,"window_nodes",lambda *a,**k:[])
    monkeypatch.setattr(windows7,"capture",lambda *a,**k:canvas.copy())
    from freefall import everyday30
    async def plan(*a):
        return []
    monkeypatch.setattr(everyday30,"checked_plan",plan)
    monkeypatch.setattr(config,"load_config",lambda:None)
    monkeypatch.setattr(providers,"get_provider",lambda *a:FakeProvider())
    monkeypatch.setitem(sys.modules,"preview_paint",NS(render_plan=lambda plan:canvas.copy()))
    spec=dict(target=asdict(target),token31="a"*32,provider="fake",value="дом",op="paint23")
    def report(state,msg):
        if msg=="Рисую · 1/2":
            raise RuntimeError("restart")
    with pytest.raises(RuntimeError,match="restart"):
        par.draw(spec,target,lambda:None,report)
    assert calls==paths[:1]
    par.draw(dict(spec,resume31=True),target,lambda:None,lambda *_:None)
    assert len(calls)==2 and calls[1][0]==[40,80]
    assert not c.file(spec["token31"]).exists()


def test_auto_new_and_independent_stop(make):
    async def case():
        s=make()
        s.desktop.catalog=lambda:[]
        hold=asyncio.Event()
        async def run(app,cmd,report):
            await hold.wait()
            report("done","ok")
        s.office.execute=run
        await s.command("Нарисуй снеговика в Paint")
        assert s.dialog.draft.parts[0][1]["fresh31"]["app"]=="mspaint"
        await s.command("подтверждаю")
        await s.command("Напиши три пункта о зиме в новом Блокноте")
        await s.command("подтверждаю")
        await asyncio.sleep(.01)
        assert len(s.office.active)==2
        s.accept("Останови только Блокнот")
        await asyncio.sleep(.01)
        assert list(s.office.active)==["Новый mspaint"]
        hold.set()
        assert await s.office.active["Новый mspaint"][1]
        await s.close(True)
    asyncio.run(case())


def test_new_window_bound_to_queue(make):
    async def case():
        from direct_worker import DirectPool
        ready=asyncio.Event()
        async def hold(app,commands,report):
            report("bound31","555")
            ready.set()
            await asyncio.Event().wait()
        pool=DirectPool(hold,lambda *a,**k:None)
        pool.dispatch_group({"new":{"fresh31":{"app":"notepad"}}})
        await asyncio.wait_for(ready.wait(),1)
        assert pool.windows["new"]==555
        with pytest.raises(Clarify):
            pool.dispatch_group({"again":{"desktop":{"target":{"hwnd":555,"app":"notepad"}}}})
        await pool.close()
        assert not pool.windows
    asyncio.run(case())
