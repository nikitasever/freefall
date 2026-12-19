import asyncio
from types import SimpleNamespace
import pytest
from freefall.talk21 import Conversation,Fragments
from freefall.isolated import Pool
from freefall.voice_auto import Clarify

def make(*apps):
    messages=[]
    def notify(k,**kw):
        if k=="reply":messages.append(kw["message"])
    files=Pool(None,notify,limit=0)
    files.submit([dict(app=app,query="",text="Работа",after=[] if not i else [1]) for i,app in enumerate(apps)])
    t=Conversation(SimpleNamespace(files=files,dialog=SimpleNamespace(draft=None),notify=notify))
    return t,files.entries,messages

def test50_multi():
    t,e,m=make("document","spreadsheet")
    t.handle("В документе сократи вывод, а в таблице добавь итог.")
    assert "сократи вывод" in e[1].job["text"] and "добавь итог" in e[2].job["text"]
    assert e[2].job["after"]==[1]
    t.handle("В обеих добавь дату")
    assert all("добавь дату" in x.job["text"] for x in e.values())
    t.handle("Во второй из них добавь строки")
    assert "строки" not in e[1].job["text"] and "строки" in e[2].job["text"]

def test50_choice():
    t,e,m=make("notes","document","document")
    t.handle("В заметке убери заголовок и в документе добавь дату")
    assert "номер" in m[-1] and e[1].job["text"]=="Работа"
    t.handle("три")
    assert "дату" in e[3].job["text"] and e[2].job["text"]=="Работа"

def test50_expiry():
    t,e,m=make("notes","document")
    t.handle("В задачах один и два уточни сроки")
    t.follow.clock=lambda:t.follow.until+1
    with pytest.raises(Clarify):t.handle("В обеих убери сроки")

@pytest.mark.parametrize("phrase",["В задачах 1 и 3 добавь дату","В задачах 1 и 1 добавь дату","В задаче 1 добавь дату, а в задаче 2 "+"я"*3950])
def test50_all_or_none(phrase):
    t,e,m=make("notes","document")
    with pytest.raises(Clarify):t.handle(phrase)
    assert e[1].job["text"]=="Работа"

def test50_pause():
    f=Fragments()
    assert f.add("В документе сократи текст, а в таблице") is None
    assert f.add("добавь суммы")=="В документе сократи текст, а в таблице добавь суммы"
    assert f.add("Создай документ для") is None
    assert f.add("Поправка, подготовь отчёт")=="подготовь отчёт"

@pytest.mark.asyncio
async def test50_onset(monkeypatch):
    import voice_auto as audio
    events=[]
    async def mic():
        for i in range(60):
            yield ((b"\0\x10" if 3<=i<15 else b"\0\0")*480,16000)
            if i==3:assert events==["speech_start"]
    monkeypatch.setattr(audio,"mic_chunks",mic)
    monkeypatch.setattr(audio,"emit",lambda kind,**kw:events.append(kind))
    q=asyncio.Queue()
    q.notify_speech=True
    await audio.capture(q)
    assert events==["speech_start","speech_end"] and q.qsize()==1

@pytest.mark.asyncio
async def test50_running():
    t,e,m=make("document","notes")
    pool=t.s.files
    e[2].deps=[]
    e[2].job["after"]=[]
    async def execute(job,context):
        if job["text"]=="Работа":await asyncio.sleep(10)
        return job["text"],"ok"
    pool.execute=execute
    pool.limit=2
    pool.pump()
    await asyncio.sleep(.01)
    original=list(e.values())
    t.handle("В задачах 1 и 2 добавь месяц")
    for _ in range(100):
        if not e:break
        await asyncio.sleep(.01)
    assert all(x.state=="done" and "месяц" in x.result for x in original)

@pytest.mark.asyncio
async def test50_unified(tmp_path):
    import unified_worker as u
    events=[]
    s=u.Session(None,u.Journal(tmp_path,"demo",tmp_path),lambda k,**kw:events.append((k,kw)))
    s.files.limit=0
    s.files.submit([dict(app=app,query="",text="Пример",after=[]) for app in ("notes","document")])
    s.accept("Давай поговорим")
    s.accept("В заметке добавь дату, а в документе сократи вступление")
    s.accept("В обеих используй рубли")
    assert s.pending.empty()
    assert all("рубли" in e.job["text"] for e in s.files.entries.values())
    assert "дату" in s.files.entries[1].job["text"]
    assert "вступление" in s.files.entries[2].job["text"]
    s.accept("Забудь разговор")
    with pytest.raises(Clarify):s.accept("В обеих добавь дату")
    await s.close(True)
