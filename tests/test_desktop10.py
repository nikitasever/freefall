import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from freefall import desktop10 as desk
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify

A=desk.Target(11,101,12.0,"Notepad","Новый документ")
B=desk.Target(12,102,12.0,"Widget","Демо")
C=desk.Target(13,103,12.0,"Notepad","Второй документ")


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    events,jobs,windows=[],[],[A,B]
    def report(kind,**kwargs):
        events.append(kwargs.get("message",""))
    async def hold(app,commands,notify):
        jobs.append((app,commands["desktop"]))
        await asyncio.Event().wait()
    provider=FakeProvider()
    s=u.Session(provider,u.Journal(tmp_path,"fake",tmp_path),report,office=u.DirectPool(hold,report))
    s.desktop.catalog=lambda:list(windows)
    return s,events,jobs,windows


def test_speech_to_two_workers(env,monkeypatch):
    import voice_auto
    s,events,jobs,_=env
    phrases=iter(["Покажи окна","Выбери окно один","Покажи элементы параллельно в окне два прокрути вниз","Подтверждаю"])
    class STT:
        async def transcribe(self,*args):
            return next(phrases)
    def forward(k,**kw):
        if k=="unified":
            s.accept(kw["text"])
    monkeypatch.setattr(voice_auto,"emit",forward)
    async def case():
        task=asyncio.create_task(s.consume())
        try:
            for n in range(4):
                await voice_auto.route({"unified":True},None,STT(),(b"pcm",16000))
                await s.pending.join()
                if n<3:
                    assert not jobs
            await asyncio.sleep(.02)
            assert [j[1]["op"] for j in jobs]==["list","scroll"],events
            assert not s.provider.calls
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("phrase,op,label,value",[
 ("В Блокноте покажи элементы","list","",""),
 ("В окне Widget прочитай поле Статус","read","Статус",""),
 ("В приложении Widget заполни поле Город текст Москва","write","Город","Москва"),
 ("В окне Widget включи флажок Цвет","check","Цвет","включить"),
 ("Прокрути в Widget вниз","scroll","","вниз"),
 ("В окне Widget посмотри, видна ли сумма?","inspect","","видна ли сумма"),
])
def test_local(env,phrase,op,label,value):
    s,events,jobs,_=env
    async def case():
        await s.command(phrase)
        assert not jobs and "Подтверждаю" in events[-1]
        await s.command("подтверждаю")
        await asyncio.sleep(.01)
        cmd=jobs[0][1]
        assert (cmd["op"],cmd["label"],cmd["value"])==(op,label,value)
        assert not s.provider.calls
        await s.close(True)
    asyncio.run(case())


def test_ambiguous_stale(env):
    s,events,jobs,windows=env
    async def case():
        windows.append(C)
        with pytest.raises(Clarify):
            await s.command("В Блокноте покажи элементы")
        await s.command("Покажи окна")
        await s.command("В окне 1 покажи элементы")
        windows[0]=desk.Target(A.hwnd,A.pid,55,A.app,A.title)
        with pytest.raises(Clarify):
            await s.command("подтверждаю")
        assert not jobs
        with pytest.raises(Clarify):
            await s.command("Выбери окно 1")
    asyncio.run(case())


def test_correction(env):
    s,events,jobs,_=env
    async def case():
        await s.command("В окне Widget заполни поле Город текст Казань")
        await s.command("Нет, Москва")
        assert "Москва" in events[-1] and "Казань" not in events[-1]
        await s.command("отмена")
        with pytest.raises(Clarify):
            await s.command("подтверждаю")
        assert not jobs
    asyncio.run(case())


def test_natural(env):
    s,events,jobs,_=env
    s.provider=FakeProvider(script=json.dumps([dict(app="Widget",op="read",label="Баланс",value="")]))
    async def case():
        await s.command("Фрифол, можешь в окне Widget подсказать, что показывает Баланс?")
        assert "Баланс" in events[-1] and not jobs
        payload=s.provider.calls[0]["messages"][-1].content
        assert A.title not in payload and B.title not in payload
        await s.command("подтверждаю")
        await asyncio.sleep(.01)
        assert jobs[0][1]["label"]=="Баланс"
        await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("app,op,value", [("Notepad","read",""),("Widget","write","Москва"),
    ("Widget","click",""),("Widget","read","invented"),("Widget","shell","")])
def test_no_expansion(env,app,op,value):
    s,events,jobs,_=env
    s.provider=FakeProvider(script=json.dumps([dict(app=app,op=op,label="Город",value=value)]))
    with pytest.raises(Clarify):
        asyncio.run(s.command("В окне Widget подскажи, что показывает Город?"))
    assert not jobs and s.dialog.draft is None


class Field:
    CurrentIsPassword=False
    CurrentIsOffscreen=False
    CurrentIsEnabled=True
    CurrentValue=""
    CurrentIsReadOnly=False
    CurrentName="Город"
    writes=0
    def GetCurrentPattern(self,n):
        return self
    def QueryInterface(self,i):
        return self
    def SetValue(self,v):
        self.writes+=1
        self.CurrentValue=v


def apply(obj,guard=lambda:None,multiple=1):
    return desk.perform([desk.Control(50004,"Город",obj)]*multiple,NS(IUIAutomationValuePattern=None),
                        "write","Город","Москва",guard)


def test_one_write():
    obj=Field()
    assert "проверена" in apply(obj)
    with pytest.raises(Clarify):
        apply(obj)
    assert obj.writes==1


@pytest.mark.parametrize("attr",["CurrentIsReadOnly","CurrentIsPassword","CurrentIsOffscreen","CurrentValue"])
def test_protected(attr):
    obj=Field()
    setattr(obj,attr,True)
    with pytest.raises(Clarify):
        apply(obj)
    assert not obj.writes


def test_change_before_write():
    obj=Field()
    with pytest.raises(Clarify):
        apply(obj,multiple=2)
    counter=[]
    def guard():
        counter.append(1)
        if len(counter)>3:
            raise Clarify("changed")
    with pytest.raises(Clarify):
        apply(obj,guard)
    assert not obj.writes


def test_foreground_and_pid_guards(monkeypatch):
    import sys
    state=NS(front=5,born=A.born,title=A.title)
    monkeypatch.setitem(sys.modules,"win32gui",NS(GetForegroundWindow=lambda:state.front,
        IsWindow=lambda h:True, IsWindowVisible=lambda h:True, IsIconic=lambda h:False,
        IsWindowEnabled=lambda h:True, GetWindowText=lambda h:state.title))
    monkeypatch.setitem(sys.modules,"win32process",NS(GetWindowThreadProcessId=lambda h:(1,A.pid if h==A.hwnd else 42)))
    monkeypatch.setitem(sys.modules,"psutil",NS(Process=lambda pid:NS(create_time=lambda:state.born)))
    monkeypatch.setattr(desk.ctypes,"windll",NS(user32=NS(GetLastActivePopup=lambda h:h.value)),raising=False)
    guard=desk.check_target(A,lambda:True)
    for k,v in (("front",6),("born",99),("title","other"),("front",A.hwnd)):
        old=getattr(state,k)
        setattr(state,k,v)
        with pytest.raises(Clarify):
            guard()
        setattr(state,k,old)
    with pytest.raises(Clarify):
        desk.check_target(A,lambda:False)


def test_no_input_api():
    import inspect,ast
    tree=ast.parse(inspect.getsource(desk))
    forbidden={"SetForegroundWindow","ShowWindow","SetFocus","SetCursorPos","SendInput",
               "keybd_event","mouse_event","Activate","Invoke","SendKeys","PostMessage",
               "SetClipboardData","SwitchDesktop","AttachThreadInput"}
    assert not {a.attr for a in ast.walk(tree) if isinstance(a,ast.Attribute)} & forbidden


def test_toggle_verified():
    obj=Field()
    obj.CurrentToggleState=0
    calls=[]
    def toggle():
        calls.append(True)
        obj.CurrentToggleState=1
    obj.Toggle=toggle
    for _ in range(2):
        desk.perform([desk.Control(50002,"Город",obj)],NS(IUIAutomationTogglePattern=1),
                     "check","Город","включить",lambda:None)
    assert len(calls)==1


def test_scroll_verified():
    obj=Field()
    obj.CurrentVerticalScrollPercent=25
    obj.CurrentVerticallyScrollable=True
    obj.Scroll=lambda x,y:setattr(obj,"CurrentVerticalScrollPercent",35)
    msg=desk.perform([desk.Control(50033,"Город",obj)],NS(IUIAutomationScrollPattern=1),
                     "scroll","","вниз",lambda:None)
    assert "35.0%" in msg


def test_expired(env):
    s,events,jobs,windows=env
    async def case():
        await s.command("Покажи окна")
        await s.command("В окне 2 покажи элементы")
        s.desktop.clock=lambda:float("inf")
        with pytest.raises(Clarify):
            await s.command("Подтверждаю")
        with pytest.raises(Clarify):
            await s.command("Выбери окно два")
        assert not jobs
    asyncio.run(case())


def test_monitoring(env):
    s,events,jobs,_=env
    async def case():
        await s.command("В окне Widget отслеживай изменение цены")
        assert "до остановки" in events[-1] and not jobs
        await s.command("Подтверждаю")
        await asyncio.sleep(.01)
        assert jobs[0][1]["op"]=="monitor"
        s.accept("Останови анализ Widget")
        await asyncio.sleep(.01)
        assert not s.office.active
        await s.close(True)
    asyncio.run(case())


def test_no_implicit_monitoring(env):
    s,events,jobs,_=env
    s.provider=FakeProvider(script=json.dumps([dict(app="Widget",op="monitor",label="",value="цена")]))
    with pytest.raises(Clarify):
        asyncio.run(s.command("В окне Widget какая цена"))
    assert not jobs and s.dialog.draft is None
