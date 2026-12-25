import asyncio,json
from types import SimpleNamespace
import pytest
from freefall import launch64 as l,flow64 as f,desktop10 as d,studio62 as s,isolated
from freefall.voice_auto import Clarify
from direct_worker import DirectPool

def session():
    log=[]
    return SimpleNamespace(office=SimpleNamespace(active={}),log=log,notify=lambda event,**kw:log.append(kw['message']))

@pytest.mark.parametrize("word,app",[("Эксэль","excel"),("Фотошоп","photoshop"),("гугл хром","chrome"),("Майкрософт Ворд","winword"),("пэйнт","mspaint")])
def test_names(word,app):
    assert l.name(word)==app

@pytest.mark.parametrize("text",["открой cmd","открой ворд /q","запусти блокнот & calc","открой C:\\abc.exe","заполни Excel строку =D4","запиши в Word и Excel текст привет"])
def test_reject(text):
    with pytest.raises(Clarify):f.parse(text)

def test_dictation():
    text="Запиши в ворд текст Заказ номер три новый абзац Отправка завтра и заполни Excel строки Артикул столбец Цена новая строка Ткань столбец 2,75, параллельно прокрути браузер пять раз"
    a,b,c=map(f.parse,f.split(text))
    assert a[1]["items"]==["Заказ номер три","Отправка завтра"]
    assert b[1]["items"]==[["Артикул","Цена"],["Ткань",2.75]]
    assert c[1]["steps"]==5

def test_hearing():
    clock=[1]
    flow=f.Flow(session(),lambda:clock[0])
    assert not flow.hear("Давай обсудим, как открыть Word")
    flow.spoken("Поток, открой Word")
    assert flow.hear("поток открой ворд".replace("ворд","Word"))
    assert not flow.running
    assert flow.hear("Поток открой Блокнот",partial=True)
    assert not flow.running and not flow.pending
    assert flow.hear("Поток напиши в ворд")
    assert flow.pending
    clock[0]+=11
    assert not flow.hear("текст забытая команда")
    assert not flow.pending
    assert flow.hear("Поток открой")
    assert flow.hear("отмена")
    assert not flow.pending and not flow.running

def test_concurrent(monkeypatch):
    async def case():
        seen=set()
        jobs=[]
        release=asyncio.Event()
        async def execute(name,data,report):
            jobs.append(data["work54"]["studio62"]["job"])
            await release.wait()
            report("done","ok")
        obj=session()
        obj.office=DirectPool(execute,lambda *a,**kw:None)
        flow=f.Flow(obj)
        async def ensure(app,*args):
            seen.add(app)
            while len(seen)<3:await asyncio.sleep(.001)
            n=sorted(seen).index(app)+1
            return d.Target(n,n,1,app,app)
        monkeypatch.setattr(l,"ensure",ensure)
        monkeypatch.setattr(l,"front",lambda:99)
        monkeypatch.setattr(d,"catalog",lambda:[])
        monkeypatch.setattr(l,"installed",lambda:{})
        monkeypatch.setattr(s,"position",lambda *a:None)
        assert flow.hear("Поток запиши в Word текст Данные и")
        assert not flow.running
        assert flow.hear("заполни эксель строку Тест столбец 50 и пролистай браузер")
        await asyncio.wait_for(asyncio.gather(*flow.running.values()),2)
        await asyncio.sleep(.01)
        assert len(jobs)==3
        assert flow.hear("Что я поручил?")
        assert "Данные" in obj.log[-1]
        assert flow.hear("Поток пауза ворд")
        assert any(rec["command"]["pause"] for rec in obj.jobs62.values())
        assert flow.hear("продолжи")
        assert not any(rec["command"]["pause"] for rec in obj.jobs62.values())
        release.set()
        await asyncio.gather(*(task for _,task in obj.office.active.values()))
        await flow.close()
    asyncio.run(case())

def test_change_focus(monkeypatch):
    started=[]
    monkeypatch.setattr(l,"front",lambda:2 if started else 1)
    monkeypatch.setattr(l,"spawn",lambda *a:started.append(a))
    with pytest.raises(Clarify):asyncio.run(l.ensure("excel",1,"excel",[]))
    assert len(started)==1

def test_new_window(monkeypatch):
    target=d.Target(4,4,1,"notepad","note")
    monkeypatch.setattr(l,"front",lambda:1)
    monkeypatch.setattr(l,"spawn",lambda *a:None)
    monkeypatch.setattr(l,"owner",lambda *a:True)
    monkeypatch.setattr(d,"catalog",lambda:[target])
    assert asyncio.run(l.ensure("notepad",1,"notepad",[]))==target

def test_cancel_before_start(monkeypatch):
    async def case():
        monkeypatch.setattr(l,"front",lambda:1)
        flow=f.Flow(session())
        assert flow.hear("Поток открой блокнот")
        assert flow.hear("Поток отмени блокнот")
        await flow.close()
        assert not flow.running
    asyncio.run(case())

@pytest.mark.parametrize("a",[{"type":"photo","file":"x"},{"type":"line","xy":[0,0,25,2000],"fill":"#ffeecc"}])
def test_unsafe_layer(monkeypatch,a):
    async def mock(*args):return json.dumps([a])
    monkeypatch.setattr(isolated,"ask",mock)
    with pytest.raises(Clarify):asyncio.run(f.generate(True,dict(kind="paint",request="art")))

def test_no_model():
    with pytest.raises(Clarify):f.Flow(session()).hear("Поток напиши в Word статью про спорт")

def test_pronoun():
    assert f.requests("Открой ворд и запиши в нём текст Здравствуйте")==[("winword",dict(kind="word",items=["Здравствуйте"]))]

def test_chat_is_not_execution(monkeypatch):
    async def case():
        obj=session()
        obj.provider=True
        async def mock(*args):return "Поток открой блокнот"
        monkeypatch.setattr(isolated,"ask",mock)
        flow=f.Flow(obj)
        assert flow.hear("Поток вопрос как запустить блокнот")
        await flow.answer
        assert flow.hear(obj.log[-1]) and not flow.running
        assert len(flow.dialog)==1
    asyncio.run(case())
