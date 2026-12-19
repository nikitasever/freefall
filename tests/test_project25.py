import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from freefall import project25 as p, desktop10 as d, visual16, parallel23
from freefall.voice_auto import Clarify


class Model:
    supports_images=True
    def __init__(self):
        self.art=0
        self.checks=0
        self.topics=[]

    async def stream(self,messages,images=None,**kwargs):
        if images:
            self.checks+=1
            yield json.dumps(dict(ok=self.checks>1,issue="Добавь солнце"))
        elif "slides" in messages[0].content:
            self.topics.append(messages[1].content)
            yield json.dumps([dict(title="Слайд "+str(i),text="Белый снег отражает солнечный свет.") for i in range(1,4)])
        else:
            self.art+=1
            if self.art>1:
                assert "солнце" in messages[1].content
            yield "line #0077cc 50 600 400 180 900 600\n"+("circle #ff8800 780 165 80" if self.art>1 else "")


@pytest.fixture
def session(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    monkeypatch.setattr(u,"ROOT",tmp_path)
    s=u.Session(Model(),u.Journal(tmp_path,"fake",tmp_path),lambda *a,**kw:None)
    s.desktop.catalog=lambda:[d.Target(7,8,1,"krita","Lake")]
    return s


def test_project(session,monkeypatch,tmp_path):
    import apps15
    from pptx import Presentation
    monkeypatch.setattr(p,"executable",lambda:None)
    monkeypatch.setattr(apps15,"libreoffice",lambda:None)
    monkeypatch.setattr(p.shutil,"which",lambda *a:None)
    async def run():
        await session.command("Нарисуй зимний пейзаж и параллельно подготовь презентацию на три слайда")
        await session.project.task
        assert session.provider.art==session.provider.checks==2,session.project.state
        assert "зимний пейзаж" in session.provider.topics[0]
        dest=next(tmp_path.glob("project-*"))
        deck=Presentation(dest/"presentation.pptx")
        assert len(deck.slides)==3
        assert deck.slides[0].shapes[-1].image.blob==(dest/"drawing.png").read_bytes()
        assert (dest/"drawing.svg").exists()
        await session.close(True)
    asyncio.run(run())


def test_amend_cancel(session,monkeypatch,tmp_path):
    async def run():
        both=set()
        async def hold(provider,topic,*args):
            both.add(topic)
            await asyncio.Event().wait()
        monkeypatch.setattr(p,"outline",hold)
        monkeypatch.setattr(p,"artwork",hold)
        await session.command("Нарисуй горы и подготовь презентацию о спорте на 3 слайда")
        await asyncio.sleep(.01)
        assert len(both)==2
        a,b=session.project.work.values()
        session.accept("Измени презентацию, сделай 7 слайдов")
        await asyncio.sleep(.01)
        assert b.cancelled() and session.project.work["art"] is a
        assert p.slide_count(session.project.jobs["deck"])==7
        session.accept("В рисунке добавь снег")
        await asyncio.sleep(.01)
        assert a.cancelled() and "снег" in session.project.jobs["art"]
        session.accept("Останови проект")
        await session.close(True)
        assert not list(tmp_path.glob("project-*"))
    asyncio.run(run())


def test_named_tools(session):
    assert p.recognize([NS(label="Кисть (B)",kind=50000),NS(label="Brush",kind=50000),NS(label="Text",kind=50004)])=={"Кисть":2}
    assert next(iter(parallel23.prepare(session,"в Krita распознай инструменты").values()))["desktop"]["op"]=="tools25"
    steps,bindings=visual16.plan(session,"в Krita найди слои")
    assert bindings[1]["target"]["hwnd"]==7


def test_limits():
    for value in ("1 слайд","15 слайдов"):
        with pytest.raises(Clarify):
            p.slide_count(value)
    assert p.parse("Нарисуй цветок") is None
    with pytest.raises(Clarify):
        p.parse("Подготовь презентацию и отправь её")
    assert p.parse("Фоном нарисуй горы")=={"art":"горы"}


def test_rejected(tmp_path,session,monkeypatch):
    async def reject(*args):
        return "Добавь солнце"
    monkeypatch.setattr(p.quality,"review",reject)
    monkeypatch.setattr(p,"executable",lambda:None)
    async def run():
        await session.command("Фоном нарисуй горы")
        await session.project.task
        assert session.provider.art==3
        assert not list(tmp_path.glob("project-*"))
        await session.close(True)
    asyncio.run(run())


def test_replan(session,tmp_path,monkeypatch):
    from freefall.providers.fake import FakeProvider
    from freefall.goals13 import Mission
    async def hold(self):
        await asyncio.Event().wait()
    monkeypatch.setattr(Mission,"run",hold)
    def data(text):
        return json.dumps({"steps":[dict(tool="notes",task=text,after=[])]})
    session.provider=FakeProvider(script=[data("Отчёт"),data("Краткий отчёт")])
    session.goals.root=tmp_path
    async def run():
        await session.command("Самостоятельно подготовь отчёт")
        await session.command("Подтверждаю")
        await asyncio.sleep(.01)
        assert session.goals.active()
        await session.command("Измени общий план, нужен краткий отчёт")
        assert not session.goals.active()
        assert "краткий" in session.dialog.draft.goal
        assert session.dialog.draft.parts[0][1].task=="Краткий отчёт"
        await session.close(True)
    asyncio.run(run())
