import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from freefall import layout26 as layout,project25 as p, desktop10 as d,isolated
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


@pytest.fixture
def make(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    monkeypatch.setattr(u,"ROOT",tmp_path)
    def create():
        s=u.Session(FakeProvider(script=["Ответ один","Ответ два"]),u.Journal(tmp_path,"fake",tmp_path),lambda *a,**kw:None)
        s.desktop.catalog=lambda:[d.Target(4,5,1,"notepad","Untitled"),d.Target(9,8,2,"mspaint","Canvas")]
        return s
    return create


def test_parallel(make,monkeypatch,tmp_path):
    async def case():
        started=[]
        end=asyncio.Event()
        async def draw(provider,topic,report):
            started.append(topic)
            await end.wait()
            return {"drawing.svg":topic.encode()}
        monkeypatch.setattr(p,"artwork",draw)
        s=make()
        for topic in ["горы","море","лес"]:
            await s.command("Фоном нарисуй "+topic)
        await asyncio.sleep(.01)
        assert len(started)==3
        with pytest.raises(Clarify):
            s.accept("Измени рисунок, добавь дом")
        s.accept("Приостанови задачу 60001")
        s.cancel(60002)
        s.accept("Измени задачу 60003, добавь дом")
        end.set()
        await asyncio.sleep(.06)
        assert len(list(tmp_path.glob("project-*")))==1
        assert started[-1].endswith("дом")
        await s.close(False)
        s=make()
        assert s.project.pending
        await s.command("Восстанови проекты")
        assert s.project.status["art"]=="paused"
        s.accept("Продолжи задачу 60001")
        await s.project.task
        assert started.count("горы")==1
        assert len(list(tmp_path.glob("project-*")))==2
        assert not s.project.path.exists()
        await s.close(True)
    asyncio.run(case())


def test_independent_chat(make,monkeypatch):
    async def case():
        async def hold(*a):
            await asyncio.Event().wait()
        monkeypatch.setattr(p,"artwork",hold)
        s=make()
        await s.command("Фоном нарисуй яблоко")
        await s.command("Фоном нарисуй грушу")
        for i in [60001,60002]:
            s.accept(f"Обсудим задачу {i}, какой цвет?")
            await s.project.runs[i-60001].chats["art"].task
        assert "яблоко" in s.project.runs[0].chats["art"].turns[0][0]
        assert "яблоко" not in str(s.provider.calls[-1]["messages"])
        assert "грушу" in str(s.provider.calls[-1]["messages"])
        await s.close(True)
    asyncio.run(case())


def test_parts(make,monkeypatch,tmp_path):
    async def case():
        async def hold(*args):
            await asyncio.Event().wait()
        async def draw(*args):
            return {"drawing.svg":b"sample"}
        monkeypatch.setattr(p,"outline",hold)
        monkeypatch.setattr(p,"artwork",draw)
        s=make()
        await s.command("Нарисуй горы и подготовь презентацию")
        await asyncio.sleep(.01)
        s.accept("Отмени задачу 60002")
        await s.project.task
        assert next(tmp_path.glob("project-*/drawing.svg")).read_bytes()==b"sample"
        await s.close(True)
    asyncio.run(case())


def test_layout(make,monkeypatch):
    async def case():
        s=make()
        monitors=[(0,0,1200,900),(-1201,-10,0,890)]
        calls=[]
        monkeypatch.setattr(layout,"screens",lambda:list(monitors))
        monkeypatch.setattr(layout,"apply",lambda *a:calls.append(a))
        await s.command("Поставь Блокнот слева на второй монитор и размести Paint справа")
        assert not calls
        await s.command("Подтверждаю")
        assert calls[0][0][0][3]==2 and calls[0][0][1][1]=="справа"
        await s.command("Измени размер окна Блокнот 800 на 600")
        monitors.pop()
        with pytest.raises(Clarify):
            await s.command("Подтверждаю")
        assert len(calls)==1
        await s.close(True)
    asyncio.run(case())


def test_geometry():
    area=(-1201,-10,0,890)
    rect=(0,0,800,550)
    assert layout.rectangle(area,rect,"слева")==(-1201,-10,600,900)
    assert layout.rectangle(area,rect,"справа")==(-601,-10,601,900)
    assert layout.rectangle(area,rect,"",(800,600))==(-1001,140,800,600)
    with pytest.raises(Clarify):
        layout.rectangle(area,rect,"",(1202,600))


def test_file_pause():
    async def case():
        stop=asyncio.Event()
        async def execute(job,context):
            await stop.wait()
            return "OK","OK"
        pool=isolated.Pool(execute,lambda *a,**kw:None)
        pool.submit([dict(app="notes",text="Hello",after=[],query="")])
        await asyncio.sleep(.01)
        pool.pause_one(1,False)
        await asyncio.sleep(.01)
        assert pool.entries[1].state=="paused"
        pool.pause_one(1,True)
        stop.set()
        await asyncio.sleep(.01)
        assert not pool.entries
    asyncio.run(case())


def test_batch_queue(make,monkeypatch):
    async def case():
        import json
        entered=[]
        gate=asyncio.Event()
        class Provider:
            async def stream(self,*args,**kwargs):
                entered.append(args)
                await gate.wait()
                yield json.dumps([{"title":str(i),"text":"пример"} for i in range(5)])
        s=make()
        s.provider=Provider()
        await s.command("Одновременно "+" параллельно ".join("создай презентацию о теме "+str(i) for i in range(8)))
        await asyncio.sleep(.01)
        assert len(entered)==6
        assert len([r for r in s.project.runs if r.status["deck"]=="queued"])==2
        s.accept("Отмени задачу 60001")
        await asyncio.sleep(.01)
        assert len(entered)==7
        await s.close(True)
    asyncio.run(case())


def test_file_pause_restore(make):
    async def case():
        s=make()
        s.files.limit=0
        s.files.submit([dict(app="notes",text="One",after=[],query="")])
        s.accept("Пауза 1")
        await s.close(False)
        s=make()
        await s.command("/restore")
        assert s.files.entries[1].state=="paused"
        await s.close(True)
    asyncio.run(case())


def test_loop_guard(monkeypatch):
    from PIL import Image
    from freefall import visual16 as v
    async def case():
        calls=[]
        async def decide(*a):
            calls.append(1)
            return {"gesture":"click","target":"panel"}
        async def gesture(*a):
            return "checked"
        monkeypatch.setattr(v,"decide",decide)
        monkeypatch.setattr(v,"gesture_step",gesture)
        with pytest.raises(Clarify,match="без прогресса"):
            await v.cycle("найди слои",None,lambda:(Image.new("RGB",(48,48)),[]),None,lambda:None,lambda *a:None,client=object())
        assert len(calls)==4
    asyncio.run(case())
