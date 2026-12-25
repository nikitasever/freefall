import asyncio,json,sys
from types import SimpleNamespace as N
import pytest
from PIL import Image
from freefall import plan61 as p,route60 as r
from direct_worker import DirectPool

def quiet(*a,**kw):pass

@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setitem(sys.modules,"win32gui",N(GetWindowText=lambda h:"Demo"+str(h)))
    monkeypatch.setattr(r.desktop10,"catalog",lambda:[N(app=name,title="Demo"+str(i),hwnd=i,pid=i+10,born=i+20) for i,name in enumerate(["CanvasLab","Editor","Studio"],1)])
    return "Автономно в окне CanvasLab цель «Просмотр» параллельно в окне Editor выбери «Вид» затем включи «Сетка»"

def test_compile(windows):
    got={}
    s=N(office=N(active={},dispatch_group=got.update),notify=quiet)
    assert r.handle(s,windows) and not got
    assert r.handle(s,"Выполняй план") and len(got)==2
    assert [len(x["work54"]["plan61"]["goals"]) for x in got.values()]==[1,2]
    assert not r.handle(s,"Выполняй план")

def test_busy(windows):
    s=N(office=N(active={},windows={"job":2}),notify=quiet)
    r.handle(s,windows)
    with pytest.raises(p.Clarify):r.handle(s,"Выполняй план")
    assert s.preview61 is None

def test_invalid(windows):
    s=N(notify=quiet)
    with pytest.raises(p.Clarify):r.handle(s,windows.replace("Editor","CanvasLab"))
    with pytest.raises(p.Clarify):r.handle(s,windows.replace("Сетка","Удалить"))
    assert p.split('найди «это затем то» затем выбери «Вид»',"затем")==['найди «это затем то»','выбери «Вид»']

def test_fanout(windows):
    async def test():
        started=set()
        gate=asyncio.Event()
        async def run(name,commands,report):
            started.add(name)
            if len(started)==2:gate.set()
            await asyncio.wait_for(gate.wait(),1)
            report("done","ok")
        pool=DirectPool(execute=run,notify=quiet)
        s=N(office=pool,notify=quiet)
        r.handle(s,windows)
        r.handle(s,"Выполняй план")
        assert set(pool.windows.values())=={1,2}
        jobs=[t for _,t in pool.active.values()]
        assert await asyncio.gather(*jobs)==[True,True]
        assert not pool.windows
    asyncio.run(test())

class Port:
    epoch=0
    def __init__(self):
        self.state="Старт"
        self.commands=[]
        _,self.images,self.edges,_=p.graph.load(p.ROOT.parent/"examples/Vision57/map.json")
    def guard(self):pass
    def frame(self):
        im=Image.new("RGB",(230,125),"white")
        im.paste(self.images[self.state],(12,13))
        return im
    def menu(self):return {e[1]:e[1] for e in self.edges}
    def send(self,cmd,ident):
        self.commands.append(cmd)
        self.state=next(b for a,c,b in self.edges if a==self.state and c==cmd)

@pytest.fixture
def fast(monkeypatch):monkeypatch.setattr(p,"time",N(sleep=quiet,monotonic=lambda:1))

def test_full(fast,tmp_path):
    ui=Port()
    spec=dict(app="canvaslab.exe",goals=[p.subtask("цель «Просмотр»","canvaslab.exe")])
    result=p.execute(ui,spec,tmp_path,["id"],quiet)
    assert ui.commands==["View/Tools","View/Preview"] and "проверено" in result
    assert json.loads(next(tmp_path.rglob("*.json")).read_text())=={"0":1,"1":1}
    p.execute(ui,spec,tmp_path,["id"],quiet)
    assert len(ui.commands)==2

def test_alternative(fast):
    ui=Port()
    ui.edges.append(["Старт","Shortcut","Просмотр"])
    send=ui.send
    def changed(cmd,i):
        if cmd=="Shortcut":
            ui.state="Инструменты"
            ui.commands.append(cmd)
        else:send(cmd,i)
    ui.send=changed
    assert p.navigate(ui,ui.images,ui.edges,"Просмотр",{},quiet)==["1"]
    assert ui.commands==["Shortcut","View/Preview"]

def test_cycle(fast):
    ui=Port()
    def cycle(cmd,i):
        ui.commands.append(cmd)
        ui.state="Инструменты" if len(ui.commands)==1 else "Старт"
    ui.send=cycle
    with pytest.raises(p.Clarify,match="Цикл"):p.navigate(ui,ui.images,ui.edges,"Просмотр",{},quiet)
    assert len(ui.commands)==2

def test_unverified(fast,tmp_path):
    ui=Port()
    ui.send=lambda cmd,i:ui.commands.append(cmd)
    with pytest.raises(p.Clarify):p.execute(ui,dict(app="canvaslab.exe",goals=[p.subtask("цель «Просмотр»","canvaslab.exe")]),tmp_path,[],quiet)
    assert len(ui.commands)==1 and not list(tmp_path.rglob("*.json"))

def test_dialog(fast):
    statuses=[]
    blocked=iter([True,True,False,False])
    assert p.wait_dialog(lambda:next(blocked),lambda:True,lambda:True,lambda status,_:statuses.append(status))
    assert statuses==["waiting","running"]
    with pytest.raises(p.Clarify):p.wait_dialog(lambda:True,lambda:True,lambda:True,quiet,0)
    with pytest.raises(InterruptedError):p.wait_dialog(lambda:True,lambda:True,lambda:False,quiet)

def test_hang():
    async def test():
        killed=[]
        async def stuck():await asyncio.sleep(10)
        proc=N(stdout=N(readline=stuck),kill=lambda:killed.append(1))
        with pytest.raises(p.Clarify,match="Зависание"):await p.supervised(proc,quiet,.01)
        assert killed
        async def missing():return b""
        proc.stdout.readline=missing
        with pytest.raises(p.Clarify,match="подтверждения"):await p.supervised(proc,quiet)
    asyncio.run(test())

def test_memory(tmp_path,monkeypatch):
    monkeypatch.setattr(p,"ROOT",tmp_path)
    g=p.subtask("найди «Настройки» запомни как «Мой вид»","demo.exe")
    p.record(tmp_path,"demo.exe",g["save"],["one"],g["text"],g["steps"])
    h=p.subtask("повтори «Мой вид»","demo.exe")
    assert h["steps"]==g["steps"]
    with pytest.raises(p.Clarify,match="Программа изменилась"):p.execute(None,dict(goals=[h]),tmp_path,["two"],quiet)

def test_auto_and_fallback(fast):
    n=p.controls.Node("Просмотр","tabs",50019,(1,1,16,16),True,None)
    a=N(snapshot=lambda:([n],None),pattern=lambda n,op:True,satisfied=lambda n,op,x:op=="select" and x,guard=quiet)
    assert p.control(a,p.subtask("цель «Просмотр»","demo.exe"),{},quiet)==["Просмотр"]
    assert p.control(a,p.subtask("выбери «Вид» или «Просмотр»","demo.exe"),{},quiet)==["Просмотр"]
    n.role=50000
    with pytest.raises(p.Clarify):p.control(a,p.subtask("цель «Просмотр»","demo.exe"),{},quiet)

def test_final_check(fast):
    n=p.controls.Node("Вид","tab",50019,(1,1,16,16),True,None)
    states=iter([True,True,False])
    a=N(snapshot=lambda:([n],None),pattern=lambda n,op:True,satisfied=lambda n,op,x:next(states),guard=quiet)
    with pytest.raises(p.Clarify):p.control(a,p.subtask("выбери «Вид»","demo.exe"),{},quiet)

def test_one_failed_branch(windows):
    async def case():
        seen=[]
        async def run(name,commands,report):
            good="canvaslab" in name
            report("done" if good else "failed","verified" if good else "uncertain")
        pool=DirectPool(execute=run,notify=lambda event,**kwargs:seen.append(kwargs["state"]))
        s=N(office=pool,notify=quiet)
        r.handle(s,windows)
        r.handle(s,"Выполняй план")
        assert await asyncio.gather(*(t for _,t in pool.active.values()))==[True,False]
        assert seen.count("done")==1 and seen.count("failed")==1
    asyncio.run(case())
