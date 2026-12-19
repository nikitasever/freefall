import asyncio
from pathlib import Path
import pytest
from freefall.dialog9 import Dialogue
from freefall.voice_auto import Clarify


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import unified_worker as u
    events, jobs = [], []
    def notify(kind, **kv):
        events.append((kind, kv))
    async def hold(app, cmd, report):
        jobs.append((app,cmd))
        await asyncio.Event().wait()
    pool = u.DirectPool(hold,notify)
    s = u.Session(None,u.Journal(tmp_path,"fake",tmp_path),notify=notify,office=pool)
    s.provider_name = "fake"
    return s, jobs, events


@pytest.mark.parametrize("text,app,mode,goal", [
    ("Проверяй в экселе, видны ли суммы?", "Excel","vision","видны ли суммы"),
    ("Найди в Хроме на странице Контакты.", "Chrome","seek","Контакты"),
    ("Заполни в Excel B2 равно 42 и C2 равно 15", "Excel","fill","B2=42;C2=15"),
    ("Создай слои в Фотошопе Свет и Тени", "Photoshop","layers","Свет;Тени"),
    ("Добавь слои в Illustrator Фон, Текст", "Illustrator","layers","Фон;Текст")])
def test_route(env,text,app,mode,goal):
    s,jobs,events=env
    async def case():
        await s.command(text)
        assert not s.office.active and goal in events[-1][1]["message"]
        await s.command("Подтверждаю.")
        await asyncio.sleep(.01)
        assert jobs[0][0]==app and jobs[0][1]["vision"]["mode"]==mode
        assert jobs[0][1]["vision"]["goal"]==goal
        with pytest.raises(Clarify):
            await s.command("подтверждаю")
        await s.close(True)
    asyncio.run(case())


def test_revision(env):
    s,jobs,_=env
    async def case():
        await s.command("Найди в Chrome")
        await s.command("Цель: тарифы")
        await s.command("Поправка: контакты")
        await s.command("подтверждаю")
        await asyncio.sleep(.01)
        old=s.office.active["Chrome"][1]
        await s.command("Измени цель в Chrome: доставка")
        assert not old.done()
        await s.command("подтверждаю")
        await asyncio.sleep(.01)
        assert old.cancelled()
        assert [j[1]["vision"]["goal"] for j in jobs]==["контакты","доставка"]
        await s.command("Останови анализ Chrome")
        await asyncio.sleep(.01)
        assert not s.office.active
        await s.close(True)
    asyncio.run(case())


def test_expire_cancel(env):
    s,_,_=env
    async def case():
        s.dialog.clock=lambda:0
        await s.command("Создай слои в Photoshop Свет и Тени")
        s.dialog.clock=lambda:61
        with pytest.raises(Clarify):
            await s.command("подтверждаю")
        await s.command("Проверяй Excel заголовки")
        await s.command("отмена")
        with pytest.raises(Clarify):
            await s.command("подтверждаю")
        assert not s.office.active
    asyncio.run(case())


@pytest.mark.parametrize("text",["Заполни в Excel A1=1 и A1=2","Заполни Excel A1=2,5","Создай слои в Word Фон","Найди в Excel сайт","Заполни Excel А1 равно 42"])
def test_invalid(env,text):
    s,_,_=env
    with pytest.raises(Clarify):
        asyncio.run(s.command(text))
    assert not s.dialog.draft and not s.office.active


def test_speech_to_dispatch(env,monkeypatch):
    s,jobs,_=env
    import voice_auto
    class Speech:
        async def transcribe(self,*args):
            return next(phrases)
    phrases=iter(["Найди в Хроме Контакты","Подтверждаю"])
    def receive(kind,**kwargs):
        if kind=="unified":
            s.accept(kwargs["text"])
    monkeypatch.setattr(voice_auto,"emit",receive)
    async def case():
        worker=asyncio.create_task(s.consume())
        for _ in range(2):
            await voice_auto.route({"unified":True},None,Speech(),(b"pcm",16000))
            await s.pending.join()
        await asyncio.sleep(.01)
        assert jobs[0][0]=="Chrome"
        worker.cancel()
        await asyncio.gather(worker,return_exceptions=True)
        await s.close(True)
    asyncio.run(case())


def test_early_confirmation_rejected(env):
    s,_,_=env
    s.accept("Проверяй Excel заголовки")
    with pytest.raises(Clarify):
        s.accept("подтверждаю")
    assert s.pending.qsize()==1
