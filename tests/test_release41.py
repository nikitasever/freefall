import asyncio,json
from types import SimpleNamespace as NS
import pytest
from freefall import reliable41 as q,file36,providers,background28,gestures17
from freefall.server import session
from freefall.config import Config

title="Создай презентацию на 5 слайдов про планирование учебного проекта"
def client(monkeypatch,tmp_path):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    monkeypatch.setattr(session,"sys",NS(platform="win32"))
    monkeypatch.setattr(providers,"get_provider",lambda *a:object())
    s=session.Session(Config(provider="gemini"))
    s.local=False
    s.consent=True
    s.mode="drive"
    s.modes={"drive"}
    async def emit(*args,**kw):pass
    s.emit=emit
    return s

async def send(s,text):
    await s.receive(json.dumps(dict(type="input.text.append",data=dict(text=text))))

def test_restart(monkeypatch,tmp_path):
    async def case():
        a=client(monkeypatch,tmp_path)
        b=client(monkeypatch,tmp_path)
        calls=[]
        async def create(*args):
            calls.append(file36.TOKEN.get())
            if not a.disconnect41:await asyncio.Event().wait()
            if len(calls)==1:raise ConnectionError()
            return "OK"
        monkeypatch.setattr(file36,"create",create)
        monkeypatch.setattr(q,"DELAYS",(0,))
        await send(a,title)
        token=a.tokens41[1][1]
        await send(a,title)
        await a.cancel_file(2)
        assert not q.attach(b,b.cfg.provider).pending()
        await a.close()
        assert q.attach(b,b.cfg.provider).pending()==[(token,title)]
        calls.clear()
        await send(b,"восстанови файлы")
        await send(b,"восстанови файлы")
        await asyncio.gather(*b.file_jobs.values())
        assert calls==[token,token]
        assert not q.attach(b,b.cfg.provider).pending()
        await b.close()
    asyncio.run(case())

@pytest.mark.parametrize("error,n",[(TimeoutError,3),(ValueError,1)])
def test_retry_limit(monkeypatch,tmp_path,error,n):
    async def case():
        s=client(monkeypatch,tmp_path)
        calls=[]
        async def fail(*args):
            calls.append(1)
            raise error()
        monkeypatch.setattr(q,"DELAYS",(0,0))
        monkeypatch.setattr(file36,"create",fail)
        await send(s,title)
        await asyncio.gather(*s.file_jobs.values())
        assert len(calls)==n
        assert len(q.attach(s,s.cfg.provider).pending())==(n>1)
        await send(s,"забудь очередь файлов")
        assert not q.attach(s,s.cfg.provider).pending()
        await s.close()
    asyncio.run(case())

def test_lease(monkeypatch,tmp_path):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    a,b=[q.Journal(tmp_path,"fixture") for _ in range(2)]
    token=a.add(title)
    with a.db() as db:db.execute("UPDATE queue SET born=0")
    assert b.pending(claim=1)==[(token,title)]
    a.finish(token)
    b.finish(token,True)
    assert a.pending()==[(token,title)]

def test_tab_fallback():
    def unavailable(*a):raise OSError()
    rows=[NS(kind=50019,label="Главная",obj=NS(GetCurrentPattern=unavailable))]
    events=[]
    assert background28.tab_route("нажми вкладку Главная",rows,None,lambda:None,lambda *a:events.append(a)) is None
    assert events

def test_focus_stop():
    def stop():raise RuntimeError("focus")
    c=NS(guard=NS(held=False,after_input=stop),_perform=lambda *a:None)
    with pytest.raises(RuntimeError,match="focus"):
        gestures17.Client.perform(c,[(1,1)])
    assert not c.pressed and not c.guard.held

def test_committed_file(tmp_path):
    async def case():
        from freefall.project25 import slides
        token="a"*32
        file36.TOKEN.set(token)
        p=tmp_path/("presentation-"+token+".pptx")
        data=slides([dict(title=f"Этап {i}",text="Пример плана работ.") for i in range(5)],None)
        p.write_bytes(data)
        assert "Уже сохранено" in await file36.create(None,title,tmp_path)
        assert list(tmp_path.iterdir())==[p] and p.read_bytes()==data
    asyncio.run(case())

def test_queue_cycles(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    a,b=[q.Journal(tmp_path,"fixture") for _ in range(2)]
    for _ in range(32):
        tokens=[a.add(title) for i in range(32)]
        for t in tokens:a.finish(t,True)
        assert {k for k,_ in b.pending(claim=32)}==set(tokens)
        for t in tokens:b.finish(t)
    assert not a.pending()
