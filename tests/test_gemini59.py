import asyncio
from types import SimpleNamespace
import pytest
from freefall import gemini59 as g

ITEMS={"tab":["Вид"],"tree":["Система"],"button":["Добавить"],"check":["Сетка"]}


@pytest.mark.parametrize("reply",['[["invoke","Удалить"]]','[["find","Нет"]]',
    '[["on","Сетка"]]','[["section","Файл"]]','[["tab","Вид"]]','[]','bad'])
def test_untrusted(reply):
    with pytest.raises(g.Clarify):
        g.decode(reply,ITEMS,"Найди кнопку")


def test_direction():
    with pytest.raises(g.Clarify):
        g.decode('[["off","Сетка"]]',ITEMS,"Включи сетку")


def test_replan(monkeypatch):
    captures=[]
    def capture(*args):
        captures.append(1)
        return ITEMS,object()
    monkeypatch.setattr(g,"observe",capture)
    async def stream(messages,images,max_tokens):
        assert len(images)==1
        yield '[["find","Добавить"]]' if len(captures)==2 else '[["find","Случайная"]]'
    result=asyncio.run(g.plan(SimpleNamespace(stream=stream),"example",[],"найди добавление",lambda *a,**k:None))
    assert result==[["find","Добавить",""]] and len(captures)==2


@pytest.fixture
def session(monkeypatch):
    target=SimpleNamespace(app="msinfo32",hwnd=20,pid=30,born=42)
    monkeypatch.setattr(g.desktop10,"catalog",lambda:[target])
    jobs={}
    return SimpleNamespace(provider_name="gemini:example",provider=None,jobs=jobs,
        office=SimpleNamespace(dispatch_group=jobs.update),notify=lambda *a,**k:None)


def test_separate_permissions(session,monkeypatch):
    async def plan(*a):
        return [["section","Мультимедиа",""]]
    monkeypatch.setattr(g,"plan",plan)
    async def steps():
        assert g.handle(session,"В сведениях о системе открый мультимедиа")
        assert not session.jobs and session.preview59[1]=="scan"
        assert g.handle(session,"Разрешаю анализ окна.")
        await session.planning59
        assert not session.jobs and session.preview59[1]=="run"
        assert g.handle(session,"Выполняй план.")
        assert session.jobs["Интерфейс/msinfo32.exe"]["work54"]["map58"]["binding"]==[20,30,42]
        with pytest.raises(g.Clarify):
            g.handle(session,"Выполняй план")
    asyncio.run(steps())


def test_no_early_approval(session):
    assert g.handle(session,"Найди мультимедиа в сведениях о системе")
    with pytest.raises(g.Clarify):
        g.handle(session,"Выполняй план")
    assert not session.jobs


def test_cancel(session):
    g.handle(session,"Открой мультимедиа в сведениях о системе")
    assert g.handle(session,"Отмена")
    assert not session.preview59
    assert not g.handle(session,"Открой сведения о системе")
    assert not g.handle(session,"Не открывай раздел в сведениях о системе")


def test_window_identity():
    ui=SimpleNamespace(win=SimpleNamespace(h=1,proc=SimpleNamespace(pid=2,create_time=lambda:44)))
    with pytest.raises(g.Clarify):
        g.check_window(ui,[1,2,43])


def test_voice_subject_bound_to_foreground_paint(session,monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules,"win32gui",SimpleNamespace(GetForegroundWindow=lambda:12))
    monkeypatch.setattr(g.desktop10,"catalog",lambda:[
        SimpleNamespace(app="mspaint",hwnd=h,pid=30,born=42,title="Paint") for h in (11,12)])
    assert g.handle(session,"Нарисуй мне рыжую сову с голубыми крыльями в Paint.")
    assert not session.jobs and session.preview59[3]==[12,30,42]
    assert g.handle(session,"Рисуй цветом!")
    spec=next(iter(session.jobs.values()))["work54"]["map58"]
    assert spec["goals"][0][:2]==["color","рыжую сову с голубыми крыльями"]
    assert spec["binding"]==[12,30,42]
    assert g.handle(session,"Нарисуй сову")
    assert g.handle(session,"Отмена")
    with pytest.raises(g.Clarify): g.handle(session,"Рисуй цветом")
