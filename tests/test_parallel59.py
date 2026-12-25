import asyncio
import hashlib
from types import SimpleNamespace
import pytest
from freefall import parallel59 as p,gemini59 as g
from freefall.live import word36
from freefall.providers.base import ProviderError


@pytest.fixture
def session(monkeypatch):
    docs=[SimpleNamespace(app=app,hwnd=i,pid=30,born=42,title=title) for i,(app,title) in
          enumerate([("WINWORD","Word"),("msedge","YouTube - Microsoft Edge")],1)]
    monkeypatch.setattr(p.desktop10,"catalog",lambda:docs)
    monkeypatch.setattr(p.apps59,"word_token",lambda h:(h,"test",hashlib.sha256(bytes([13])).digest()))
    jobs={}
    return SimpleNamespace(provider_name="gemini:example",jobs=jobs,notify=lambda *a,**k:None,
                           office=SimpleNamespace(active=jobs,dispatch_group=jobs.update))


@pytest.mark.parametrize("command",["Напиши в Word статью о природе","Напиши статью в Ворде про природу",
                                    "Подготовь статью про природу в Word"])
def test_parallel(session,command):
    session.jobs["Интерфейс/mspaint.exe"]=object()
    assert g.handle(session,command)
    assert len(session.jobs)==1
    assert g.handle(session,"Пиши статью")
    assert g.handle(session,"Прокрути YouTube вниз 5 раз")
    assert len(session.jobs)==3
    for app,h in (("winword",1),("msedge",2)):
        job=session.jobs["Интерфейс/"+app+".exe"]["work54"]["parallel59"]
        assert job["binding"]==[h,30,42]
    assert job["count"]==5 and job["direction"]=="вниз"


def test_cancel(session):
    g.handle(session,"Напиши в Word статью о природе")
    g.handle(session,"отмена")
    with pytest.raises(p.Clarify):g.handle(session,"Пиши статью")
    assert not session.jobs


def test_nonempty(session,monkeypatch):
    monkeypatch.setattr(p.apps59,"word_token",lambda h:(h,"test",b"modified"))
    with pytest.raises(p.Clarify):g.handle(session,"Напиши в Word статью о природе")
    assert not session.jobs


@pytest.mark.parametrize("phrase",["Не прокручивай YouTube","Прокрути YouTube 6 раз","Прокрути YouTube и открой ссылку"])
def test_reject(phrase):
    assert not p.SCROLL.fullmatch(phrase)


@pytest.mark.parametrize("status,expected",[("UNAVAILABLE",3),("HTTP 503",3),("HTTP 403",1)])
def test_retry(status,expected,monkeypatch):
    calls=[]
    async def fail(*args):
        calls.append(True)
        raise ProviderError(status)
    async def no_wait(*args):pass
    monkeypatch.setattr(word36,"article",fail)
    monkeypatch.setattr(asyncio,"sleep",no_wait)
    with pytest.raises(p.Clarify):asyncio.run(p.generate(None,"topic",lambda:True,lambda *_:None))
    assert len(calls)==expected


def test_stop_before_retry(monkeypatch):
    calls=[]
    async def fail(*args):
        calls.append(True)
        raise ProviderError("UNAVAILABLE")
    async def no_wait(*args):pass
    monkeypatch.setattr(word36,"article",fail)
    monkeypatch.setattr(asyncio,"sleep",no_wait)
    with pytest.raises(InterruptedError):asyncio.run(p.generate(None,"topic",lambda:not calls,lambda *_:None))
    assert len(calls)==1
