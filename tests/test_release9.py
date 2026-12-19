import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from PIL import Image

from freefall import native9, isolated
from freefall.dialog9 import NAMES
from freefall.direct import update
from freefall.memory9 import Preferences
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify, Segmenter
from freefall.vision8 import cycle, request


@pytest.fixture
def u(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker
    return unified_worker


def session(u, root, events, jobs):
    def notify(kind, **fields):
        events.append(fields.get("message",""))
    async def hold(app,cmd,report):
        jobs.append((app,cmd))
        await asyncio.Event().wait()
    return u.Session(None,u.Journal(root,"test",root),notify,office=u.DirectPool(hold,notify))


def test_preferences_restart_and_forget(tmp_path,u):
    async def run():
        events, jobs = [],[]
        s=session(u,tmp_path,events,jobs)
        for t in ("Запомни браузер Хром","Запомни стиль кратко","Запомни режим экономный",
                  "Найди на странице прайс","Нет, цены","Запомни поправку"):
            await s.command(t)
        assert not jobs
        await s.close(True)
        s=session(u,tmp_path,events,jobs)
        await s.command("что ты помнишь?")
        assert "замена прайс → цены" in events[-1] and "Chrome" in events[-1]
        await s.command("Найди на странице прайс")
        assert "цены" in events[-1] and not jobs
        await s.command("подтверждаю")
        await asyncio.sleep(.01)
        assert jobs[0][1]["vision"]["pace"]=="экономный"
        assert jobs[0][1]["vision"]["goal"]=="цены"
        await s.command("Забудь замену прайс")
        assert s.memory.correct("прайс")=="прайс"
        await s.command("/forget-all")
        assert not s.memory.path.exists()
        await s.close(True)
    asyncio.run(run())


def test_corrupt_storage(tmp_path):
    p=Preferences(tmp_path)
    p.path.write_bytes(b"bad")
    damaged=Preferences(tmp_path)
    with pytest.raises(Clarify):
        damaged.command("Запомни режим быстрый",NAMES)
    assert damaged.path.read_bytes()==b"bad"
    damaged.command("/forget-all",NAMES)
    assert not p.path.exists()


@pytest.mark.parametrize("bad",["Запомни замену имя на /restore","Запомни замену пароль на TEST",
                                "Запомни браузер cmd","Запомни режим автоклик","Запомни текст номер 123"])
def test_memory_reject(tmp_path,bad):
    p=Preferences(tmp_path)
    with pytest.raises(Clarify):
        p.command(bad,NAMES)
    assert not p.path.exists()


def test_group_and_no_mutation(tmp_path,u):
    async def run():
        events,jobs=[],[]
        s=session(u,tmp_path,events,jobs)
        await s.command("Запомни замену Свет на Тени")
        await s.command("Найди в Хроме Свет, параллельно создай слои в Фотошопе Свет и Небо")
        assert "Тени" in events[-1] and "Свет;Небо" in events[-1] and not s.office.active
        await s.command("Подтверждаю")
        await asyncio.sleep(.02)
        assert set(s.office.active)=={"Chrome","Photoshop"}
        await s.command("Проверяй Excel суммы параллельно найди в Chrome заказ")
        with pytest.raises(Clarify):
            await s.command("Подтверждаю")
        assert "Excel" not in s.office.active
        await s.close(True)
    asyncio.run(run())


@pytest.mark.parametrize("phrase,app",[
    ("Покажи значение ячейки B2 в Excel","Excel"),
    ("Сумма в Экселе от B2 до C9","Excel"),
    ("Покажи листы в Excel","Excel"),
    ("Сколько слов в Ворде?","Word"),
    ("Прочитай абзац 2 в Word","Word"),
    ("Прочитай заголовок слайда 3 в PowerPoint","PowerPoint"),
    ("Покажи слои в Фотошопе","Photoshop"),
    ("Прокрути в Хроме в конец страницы","Chrome"),
    ("Прокрути Edge на 50%","Edge")])
def test_local(phrase,app):
    assert native9.parse_local(phrase,NAMES)[0]==app


@pytest.mark.parametrize("bad",["A1:B800","B1:A1","XFE2:XFE3","A1:B1048577"])
def test_bad_range(bad):
    with pytest.raises(Clarify):
        native9.span(bad)


def test_native_read():
    block=NS(EntireRow=NS(Hidden=False),EntireColumn=NS(Hidden=False),Value2=((0.1,0.2),(None,5)))
    doc=NS(ReadOnly=True,Worksheets=NS(Item=lambda _: NS(Visible=-1,Range=lambda _:block)))
    assert update("Excel",doc,("sum","A1:B2",""),lambda **kw:None).endswith("5.3")
    block.EntireColumn.Hidden=True
    with pytest.raises(Clarify):
        update("Excel",doc,("read","A1",""),lambda **kw:None)


def test_exact_seek():
    seen=[]
    item=NS(GetText=lambda _:"Контакты",ScrollIntoView=lambda _:seen.append(True))
    visible=NS(CompareEndpoints=lambda *a:0)
    api=NS(DocumentRange=NS(FindText=lambda *a:item),
           GetVisibleRanges=lambda:NS(Length=len(seen),GetElement=lambda _:visible))
    ui=NS(IUIAutomationTextPattern=None)
    doc=NS(GetCurrentPattern=lambda _:NS(QueryInterface=lambda _:api))
    assert native9.exact_seek(doc,ui,"раздел Контакты",lambda:None)
    assert len(seen)==1
    api.DocumentRange.FindText=lambda *a:None
    assert not native9.exact_seek(doc,ui,"доставка",lambda:None)
    assert len(seen)==1


def test_boundaries():
    _,spec=request("/seek Edge footer")
    calls=[]
    async def think(frame,data):
        calls.append(data["allowed"])
        return ("down" if "down" in data["allowed"] else "up"),"ok"
    def edge(cmd):
        raise Clarify("Дальнейшая прокрутка недоступна.")
    with pytest.raises(Clarify, match="Оба направления"):
        asyncio.run(cycle(spec,lambda:Image.new("RGB",(5,5)),edge,think,print,0))
    assert "down" not in calls[-1] and len(calls)==2


def test_local_literal(tmp_path,u):
    async def run():
        provider=FakeProvider()
        jobs=await isolated.plan(provider,"Запиши дословно в заметку: Не забудь купить чай")
        result,_=await u.execute(provider,jobs[0],[],root=tmp_path)
        assert result=="Не забудь купить чай" and not provider.calls
        assert next(tmp_path.glob("*.txt")).read_text("utf-8-sig")==result
    asyncio.run(run())


def test_cached_plan(tmp_path,u,monkeypatch):
    async def run():
        s=session(u,tmp_path,[],[])
        calls=[]
        async def fake(provider,text):
            calls.append(text)
            return [dict(text=text,app="document",after=[],query="")]
        monkeypatch.setattr(u,"plan",fake)
        a=await s.make_plan("план")
        a[0]["after"].append(1)
        b=await s.make_plan("план")
        assert b[0]["after"]==[] and len(calls)==1
        await s.command("/forget-all")
        await s.make_plan("план")
        assert len(calls)==2
        await s.close(True)
    asyncio.run(run())


def test_economy_style(tmp_path,u):
    provider=FakeProvider(script="Готовый текст")
    asyncio.run(u.execute(provider,dict(app="notes",text="подробный отчёт"),["данные"],
                          root=tmp_path,style="списком",economy=True))
    assert len(provider.calls)==1 and "списком" in provider.calls[0]["messages"][0].content


def test_shorter_pause():
    for limit in (23,38):
        s=Segmenter(limit)
        for _ in range(2):
            for i in range(10):
                assert s.feed(b"\x00\x20"*480) is None
            for i in range(limit-1):
                assert s.feed(bytes(960)) is None
            assert s.feed(bytes(960))


def test_freeform_needs_confirmation(tmp_path,u):
    async def case():
        events,jobs=[],[]
        s=session(u,tmp_path,events,jobs)
        s.provider=FakeProvider(script='{"mode":"vision","goal":"когда появится итог"}')
        await s.command("Фрифол, посмотри в Экселе, когда появится итог")
        assert not jobs and "когда появится итог" in events[-1]
        assert s.provider.calls[0]["images"]==0
        await s.command("подтверждаю")
        await asyncio.sleep(.01)
        assert jobs[0][0]=="Excel"
        await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("reply",['{"mode":"fill","goal":"B2"}','{"mode":"seek","goal":"B2"}',
    '{"mode":"vision","goal":"invented"}','{"mode":"vision","app":"Chrome","goal":"B2"}'])
def test_untrusted_proposal_rejected(reply):
    from freefall.dialog9 import infer_visual
    with pytest.raises(Clarify):
        asyncio.run(infer_visual(FakeProvider(script=reply),"Покажи в Excel B2"))
