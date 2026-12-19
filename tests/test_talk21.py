import asyncio
from pathlib import Path
import pytest
from freefall.talk21 import Fragments
from freefall.providers.fake import FakeProvider


@pytest.fixture
def u(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker
    return unified_worker


def test_pause():
    now=[0]
    f=Fragments(lambda:now[0])
    assert f.add("Создай таблицу за…") is None
    assert f.add("первый квартал")=="Создай таблицу за первый квартал"
    assert f.add("Напиши о.") is None
    assert f.add("отмени задачу 1")=="отмени задачу 1"
    assert f.add("Подготовь") is None
    now[0]+=13
    assert f.add("статус")=="статус"
    assert f.add("Вопрос, расскажи про") is None
    assert f.add("начни заново")==""
    assert f.add("Привет")=="Привет"


def test_first_frame(u,monkeypatch):
    import voice_auto
    events=[]
    async def mic():
        yield b"\x00\x20"*480,16000
        assert events==["speech_start"]
        for _ in range(45):
            yield bytes(960),16000
    monkeypatch.setattr(voice_auto,"mic_chunks",mic)
    monkeypatch.setattr(voice_auto,"emit",lambda kind,**kw:events.append(kind))
    queue=asyncio.Queue()
    queue.notify_speech=True
    asyncio.run(voice_auto.capture(queue))
    assert events==["speech_start","speech_end"]
    assert queue.empty()


def create(u,tmp,p,events):
    async def hold(*a,**kw):
        await asyncio.Event().wait()
    return u.Session(p,u.Journal(tmp,"demo",tmp),lambda k,**kw:events.append((k,kw)),hold)


def test_chat_memory(u,tmp_path):
    async def run():
        events=[]
        p=FakeProvider(script=["Цены выросли.","Отмени задачу 1."])
        s=create(u,tmp_path,p,events)
        await s.command("Запомни стиль подробно")
        await s.command("Запомни замену прайс на цены")
        s.accept("Давай поговорим")
        s.accept("Как изменился прайс?")
        await s.talk.task
        s.accept("Почему?")
        await s.talk.task
        messages=p.calls[-1]["messages"]
        assert "подробно" in messages[0].content and "цены" in messages[1].content
        assert messages[2].content=="Цены выросли."
        assert s.pending.empty()
        s.accept("Забудь разговор")
        assert not s.talk.turns
        await s.close(True)
    asyncio.run(run())


def test_interrupt_keeps_task(u,tmp_path):
    async def run():
        events=[]
        class Provider:
            async def stream(self,*a,**kw):
                yield "Начало."
                await asyncio.Event().wait()
        s=create(u,tmp_path,Provider(),events)
        s.files.submit([dict(app="spreadsheet",text="План",query="",after=[])])
        s.accept("Вопрос о таблице")
        await asyncio.sleep(.01)
        assert events[-1][1]["message"]=="Начало."
        s.accept("В таблице добавь итоги")
        await asyncio.sleep(.01)
        assert s.talk.task.cancelled()
        assert "итоги" in s.files.entries[1].job["text"]
        await s.close(True)
    asyncio.run(run())


def test_choose_one(u,tmp_path):
    async def run():
        events=[]
        s=create(u,tmp_path,None,events)
        s.files.submit([dict(app=a,text="План",query="",after=[]) for a in ("document","notes")])
        await asyncio.sleep(.01)
        other=s.files.entries[1].task
        s.accept("Нет, лучше в два раза короче")
        assert "Какую задачу" in events[-1][1]["message"]
        s.accept("Номер два")
        s.accept("В заметке добавь вывод")
        await asyncio.sleep(.02)
        text=s.files.entries[2].job["text"]
        assert "вывод" in text and "короче" in text and s.files.entries[1].task is other
        await s.close(True)
    asyncio.run(run())


def test_discussion_scoped(u,tmp_path):
    async def run():
        events=[]
        p=FakeProvider(script=["Да."])
        s=create(u,tmp_path,p,events)
        s.files.submit([dict(app="notes",text=t,query="",after=[]) for t in ("Обзор","Другая запись")])
        s.accept("Обсудим задачу 1, какая структура подойдёт?")
        await s.talk.task
        sent=p.calls[0]["messages"][-1].content
        assert "Обзор" in sent and "Другая запись" not in sent
        assert s.talk.chat
        await s.close(True)
    asyncio.run(run())


def test_interrupt_keeps_topic(u,tmp_path):
    async def run():
        events=[]
        class Provider:
            async def stream(self,messages,**kw):
                if len(messages)==2:
                    yield "Первое."
                    await asyncio.Event().wait()
                else:
                    assert "экспорт" in messages[1].content
                    yield "Кратко."
        s=create(u,tmp_path,Provider(),events)
        s.accept("Давай поговорим")
        s.accept("Объясни экспорт")
        await asyncio.sleep(.01)
        s.talk.interrupt()
        s.accept("Короче")
        await s.talk.task
        assert events[-1][1]["message"]=="Кратко."
        await s.close(True)
    asyncio.run(run())

@pytest.mark.parametrize("prefix", ["Поручение, ", "Поручение: ", "Фрифолл, поручение — "])
def test_spoken_prefix(prefix):
    f = Fragments()
    assert f.add(prefix + "создай таблицу расходов за…") is None
    assert f.add("первый квартал") == prefix + "создай таблицу расходов за первый квартал"


def test_first_chunk_latency(u, tmp_path):
    async def run():
        events = []
        class Stream:
            async def stream(self, *args, **kwargs):
                yield "Один."
                yield "Два."
        s = create(u, tmp_path, Stream(), events)
        s.accept("Вопрос о таблице")
        await s.talk.task
        replies = [fields for kind, fields in events if kind == "reply"]
        assert replies[0]["first_ms"] >= 0
        assert "first_ms" not in replies[1]
        await s.close(True)
    asyncio.run(run())

def test_economy_keeps_local_history_and_complete_words(u, tmp_path):
    async def run():
        events = []
        answer = " ".join(["распознавание"] * 38)
        p = FakeProvider(script=answer, chunk=17)
        s = create(u, tmp_path, p, events)
        s.memory.values["режим"] = "экономный"
        s.talk.turns.extend((str(i), "Ответ") for i in range(6))
        s.accept("Вопрос о таблице")
        await s.talk.task
        assert len(p.calls[-1]["messages"]) == 8
        assert len(s.talk.turns) == 6
        parts = [d["message"] for k, d in events if k == "reply"]
        assert len(parts[0]) <= 90
        assert " ".join(parts) == answer
        await s.close(True)
    asyncio.run(run())
