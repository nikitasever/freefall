from pathlib import Path
from types import SimpleNamespace as N
import json
from PIL import Image,ImageDraw
import pytest
from freefall import vision57 as v, work54
PROFILE=Path(__file__).resolve().parents[1]/"examples/Vision57/map.json"
APP,ICONS,EDGES,SIG=v.load(PROFILE)
def quiet(*a,**kw):pass

class Port:
    identity=["CanvasLab",1]
    def __init__(self,*args):
        self.state="Старт"
        self.sent=[]
    def guard(self):pass
    def frame(self):
        im=Image.new("RGB",(280,145),"white")
        im.paste(ICONS[self.state],(23+len(self.sent)*29,14))
        return im
    def menu(self):return {e[1]:i for i,e in enumerate(EDGES)}
    def send(self,cmd,i):
        self.sent.append(cmd)
        self.state=EDGES[i][2]

@pytest.fixture(autouse=True)
def fast(monkeypatch):
    ticks=iter(range(1000))
    monkeypatch.setattr(v,"time",N(sleep=quiet,monotonic=lambda:next(ticks)))

@pytest.mark.parametrize("scale",[1,1.25,1.5,2,.8])
def test_match(scale):
    ref=ICONS["Старт"]
    frame=Image.new("RGB",(300,140),"white")
    frame.paste(ref.resize(tuple(round(x*scale) for x in ref.size)),(112,23))
    assert v.find(frame,ref)[:2]==(112,23)

def test_ambiguous():
    im=Port().frame()
    im.paste(ICONS["Старт"],(140,32))
    with pytest.raises(v.Clarify):v.observe(im,ICONS)

def test_memory(tmp_path,monkeypatch):
    p=Port()
    monkeypatch.setattr(v,"Port",lambda *a:p)
    def run(op):return v.run(op,tmp_path,lambda:True,quiet,str(PROFILE),"Просмотр")
    assert "Tools" in run("план") and not p.sent
    run("цель")
    assert p.sent==["View/Tools","View/Preview"]
    assert json.loads(next(tmp_path.rglob("*.json")).read_text())=={"0":1,"1":1}
    run("цель")
    assert len(p.sent)==2
    run("забыть")
    assert not list(tmp_path.rglob("*.json"))

def test_replan():
    p=Port()
    edges=EDGES+[["Старт","Shortcut","Просмотр"]]
    p.menu=lambda:{**Port.menu(p),"Shortcut":4}
    def send(cmd,i):
        p.sent.append(cmd)
        p.state="Инструменты" if i==4 else "Просмотр"
    p.send=send
    v.execute(p,ICONS,edges,"Просмотр","цель",{},quiet,quiet)
    assert p.sent==["Shortcut","View/Preview"]

def test_no_repeat():
    p=Port()
    p.send=lambda cmd,i:p.sent.append(cmd)
    p.frame=lambda:Port().frame()
    with pytest.raises(v.Clarify):v.execute(p,ICONS,EDGES,"Просмотр","цель",{},quiet,quiet)
    assert len(p.sent)==1

def test_block():
    p=Port()
    def guard():
        if p.sent:raise v.Clarify("focus")
    p.guard=guard
    with pytest.raises(v.Clarify):v.execute(p,ICONS,EDGES,"Просмотр","цель",{},quiet,quiet)
    assert len(p.sent)==1

def test_regions():
    im=Image.new("RGB",(400,140),"white")
    d=ImageDraw.Draw(im)
    for x,w in [(10,20),(50,70),(150,210)]:d.rectangle((x,25,x+w,47),outline="black")
    assert {k for k,_ in v.regions(im)}=={"поле","инструмент","кнопка"}

def test_routes():
    got={}
    s=N(office=N(seq=1,dispatch_group=got.update))
    assert work54.handle(s,f'Зрение "{PROFILE}" цель Просмотр')
    assert "Интерфейс/canvaslab.exe" in got
    assert work54.handle(s,"Зрение demo.exe контуры")
    assert "Интерфейс/demo.exe" in got

def test_native_menu(monkeypatch):
    def getmenu(h):return 10
    def sub(h,i):return 11 if h.value==10 else None
    def label(h,i,buf,count,flags):
        buf.value="&View" if h.value==10 else ["Tools","Preview","Reset"][i]
        return len(buf.value)
    fake=N(GetMenu=getmenu,GetSubMenu=sub,GetMenuStringW=label,
           GetMenuItemCount=lambda h:1 if h.value==10 else 3,
           GetMenuItemID=lambda h,i:101+i,
           GetMenuState=lambda h,i,f:0x310 if h.value==10 else (3 if i==2 else 0))
    monkeypatch.setattr(v.ctypes,"WinDLL",lambda *_:fake,raising=False)
    port=v.Port.__new__(v.Port)
    port.guard=quiet
    port.h=12
    assert port.menu()=={"View/Tools":101,"View/Preview":102}

def test_prefer_learned():
    edges=[["a","One","b"],["a","Two","b"]]
    assert v.route(["a"],"b",edges,{"One","Two"},{"1":2},set())==[1]
    assert v.route(["a"],"b",edges,{"One"},{"1":2},set())==[0]
