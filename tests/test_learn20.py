import asyncio
import json
from pathlib import Path
import pytest
from PIL import Image
from freefall import goals13 as g, visual16 as v
from freefall.learn20 import Library,Route,digest
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify
from test_visual16 import Element,UI


@pytest.fixture
def u(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker
    return unified_worker


def session(u,path,provider,runner):
    return u.Session(provider,u.Journal(path,"test",path),lambda *a,**k:None,runner)


def test_route_restart(tmp_path):
    def go(identity,tab):
        item=Element(50019,tab)
        route=Route(Library(tmp_path),identity,"Найди отчёт")
        saved=bool(route.old and tab=="Май")
        provider=FakeProvider(script=([] if saved else ['{"id":1}'])+['{"done":"Найден отчёт"}'])
        def snapshot():
            return Image.new("RGB",(30,40)),[item.row] if not item.calls else []
        asyncio.run(v.cycle("Найди отчёт",provider,snapshot,UI,lambda:None,lambda *a:None,route=route))
        assert item.calls==1
        return len(provider.calls)
    assert go("app","Май")==2
    assert go("app","Май")==1
    assert go("other","Май")==2
    assert go("app","Июнь")==2
    print("UIA 2 -> 1, changed interface 2")


def test_no_unsafe_replay(tmp_path):
    db=Library(tmp_path)
    r=Route(db,"app","job")
    for action in (("write","Город","Москва"),("gesture","кнопка",""),("check","да","")):
        r.old={"state":digest(action)}
        assert not r.pick("state",[action])
    r.old={"state":digest(("tab","Отчёт",""))}
    assert not r.pick("state",[("tab","Отчёт","")]*2)


def test_clear_stale_writer(tmp_path):
    old=Library(tmp_path)
    new=Library(tmp_path)
    new.reset("clear")
    assert not old.write("plan","stale",[])
    new.reset("off")
    assert not Library(tmp_path).write("plan","x",[])
    new.reset("on")
    assert new.write("plan","ok",[1])
    assert Library(tmp_path).get("plan","ok")==[1]


def test_restart_file_and_correct(tmp_path,u,monkeypatch):
    async def run():
        planned=[]
        output=[]
        async def plan(provider,text):
            planned.append(text)
            return [dict(app="document",text=text,after=[],query="")]
        monkeypatch.setattr(u,"plan",plan)
        async def make(provider,job,context,**options):
            output.append(job["text"])
            if len(output)==2:
                await asyncio.Event().wait()
            return "OK","OK"
        text="Создай документ о весне"
        s=session(u,tmp_path,None,make)
        await s.command(text)
        await asyncio.sleep(.03)
        await s.command("Запомни сценарий Весна по задаче 1")
        await s.close(True)
        s=session(u,tmp_path,None,make)
        await s.command(text)
        await asyncio.sleep(.01)
        assert len(planned)==1
        await s.command("Измени задачу 1, добавь вывод")
        await asyncio.sleep(.03)
        await s.command("Исправь сценарий Весна по задаче 1")
        await s.close(True)
        s=session(u,tmp_path,None,make)
        await s.command("Повтори сценарий Весна")
        await asyncio.sleep(.03)
        assert len(planned)==1 and "добавь вывод" in output[-1]
        await s.command("/forget-all")
        with pytest.raises(Clarify):
            await s.command("Повтори сценарий Весна")
        await s.close(True)
    asyncio.run(run())


def test_failed_not_learned(tmp_path,u,monkeypatch):
    async def run():
        async def plan(provider,text):
            return [dict(app="notes",text=text,after=[],query="")]
        monkeypatch.setattr(u,"plan",plan)
        async def make(*a,**k):
            raise Clarify("broken")
        s=session(u,tmp_path,None,make)
        await s.command("Составь обзор")
        await asyncio.sleep(.03)
        assert not s.library.get("plan",s.plan_key("Составь обзор"))
        with pytest.raises(Clarify):
            await s.command("Запомни сценарий Обзор по задаче 1")
        await s.close(True)
    asyncio.run(run())


def test_goal_restart(tmp_path,u):
    class Provider:
        name="demo"
        calls=[]
        async def stream(self,messages,**kwargs):
            prompt=messages[0].content
            self.calls.append(prompt)
            if prompt==g.PLAN:
                yield json.dumps({"steps":[dict(tool="notes",task="Подготовь текст",after=[])]})
            elif prompt==g.REVIEW:
                yield '{"fix":0}'
            else:
                yield "Текст"
    async def run():
        for i in range(2):
            s=session(u,tmp_path,Provider(),None)
            s.goals.root=tmp_path
            await s.command("/goal Напиши заметку")
            assert not s.goals.active() and s.dialog.draft
            await s.command("Подтверждаю")
            await s.goals.task
            await s.close(True)
        assert Provider.calls.count(g.PLAN)==1 and Provider.calls.count(g.REVIEW)==2
        print("Goal calls",len(Provider.calls))
    asyncio.run(run())


def test_correct_tab(tmp_path):
    db=Library(tmp_path)
    db.tab_rule("Запомни вкладку Данные для Excel при цели Найди отчёт")
    choices=[("tab","Файл",""),("tab","Данные","")]
    def pick(app,goal,options):
        return Route(Library(tmp_path),"excel",goal,app).pick("state",options)
    assert pick("EXCEL","найди отчёт",choices)==2
    assert not pick("Word","найди отчёт",choices)
    assert not pick("Excel","Другая цель",choices)
    assert not pick("Excel","найди отчёт",choices*2)
    assert not pick("Excel","найди отчёт",[("write","Данные","123")])
    db.tab_rule("Забудь вкладку для Excel при цели Найди отчёт")
    assert not pick("EXCEL","найди отчёт",choices)
