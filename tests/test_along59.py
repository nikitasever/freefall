import sys
import uuid
from types import SimpleNamespace
import pytest
from PIL import Image
from freefall import along59 as a, gemini59 as g


@pytest.mark.parametrize("text",["Открой мне Ютуб","Открой YouTube в Microsoft Edge.","Покажи ютюб в Эдже"])
def test_open(text):
    assert a.website(text)=="YouTube"


@pytest.mark.parametrize("text",["Не открывай YouTube","Открой youtube.com.fake","Открой YouTube и удали файл","Открой YouTube в Chrome"])
def test_reject(text):
    assert a.website(text) is None


def test_two_requests(monkeypatch):
    monkeypatch.setitem(sys.modules,"win32gui",SimpleNamespace(GetForegroundWindow=lambda:5))
    monkeypatch.setattr(g.desktop10,"catalog",lambda:[SimpleNamespace(app="mspaint",hwnd=20,pid=30,born=42,title="Paint")])
    jobs={}
    session=SimpleNamespace(provider_name="gemini:example",notify=lambda *a,**k:None,
                            office=SimpleNamespace(active=jobs,dispatch_group=jobs.update))
    assert g.handle(session,"Нарисуй в Paint корабль")
    assert not jobs
    assert g.handle(session,"Рисуй цветом")
    draw=jobs["Интерфейс/mspaint.exe"]["work54"]["map58"]
    assert draw["binding"]==[20,30,42] and draw["goals"][0][:2]==["color","корабль"]
    assert g.handle(session,"Открой YouTube в Microsoft Edge")
    assert len(jobs)==2
    assert jobs["Edge/вкладка"]["work54"]["edge59"]==["YouTube",draw["channel"],20]
    jobs.clear()
    assert g.handle(session,"Открой YouTube")
    assert jobs["Edge/вкладка"]["work54"]["edge59"]==["YouTube",None,None]


@pytest.mark.skipif(sys.platform!="win32",reason="Windows named mutex")
@pytest.mark.parametrize("changed",[True,False])
def test_mouse_up_handoff(changed):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    name=uuid.uuid4().hex
    gate=a.Gate(name)
    ui=SimpleNamespace(alive=lambda:True)
    gate.acquire(ui.alive)
    frame=Image.new("RGB",(5,5),"white")
    ready=threading.Event()
    entered=threading.Event()
    def browser():
        peer=a.Gate(name)
        peer.ev.SetEvent(peer.request)
        ready.set()
        peer.acquire(ui.alive)
        try:
            peer.ev.ResetEvent(peer.request)
            entered.set()
            if changed:
                frame.putpixel((1,1),(255,0,0))
        finally:
            peer.release()
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(browser)
        try:
            assert ready.wait(2) and not entered.is_set()
            if changed:
                with pytest.raises(a.Clarify): gate.boundary(ui,frame.copy)
            else:
                gate.boundary(ui,frame.copy)
            assert entered.is_set() and gate.held
        finally:
            gate.release()
        future.result()
