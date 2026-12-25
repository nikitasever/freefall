from pathlib import Path
from types import SimpleNamespace as N
import sys
import pytest
from PIL import Image,ImageOps,ImageDraw
from freefall import route60 as r,glyph60 as g,visual56 as v,work54
ROOT=Path(__file__).resolve().parents[1]/"examples/Vision57"
def quiet(*a,**kw):pass
@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(r,"time",N(sleep=quiet,monotonic=lambda:1))

@pytest.mark.parametrize("kind",g.KINDS)
@pytest.mark.parametrize("size",[16,24,32,48])
def test_icons(kind,size):
    im=Image.new("L",(140,130))
    im.paste(g.template(kind).resize((size,size)),(12,13))
    assert g.find(im,kind)==g.find(ImageOps.invert(im),kind)==(11+size//2,12+size//2)
    im.paste(g.template(kind),(80,70))
    with pytest.raises(r.Clarify):g.find(im,kind)

class Demo:
    def __init__(self):
        self.commands=[]
        self.state=0
        self.mode="normal"
    def guard(self):
        if self.mode=="focus" and self.commands:raise r.Clarify("focus")
    def snap(self,need):
        self.guard()
        frame=Image.new("RGB",(270,140),"white")
        with Image.open(ROOT/(["start","tools","preview"][self.state]+".png")) as src:
            frame.paste(src,(30+50*self.state,28))
        return [],frame
    def menu_id(self,cmd):return {"View/Tools":101,"View/Preview":102}[cmd]
    def act(self,item):
        self.commands.append(item[2])
        if self.mode!="stale":self.state=item[2]-100

def route():
    return r.steps(f'визуально нажми «png:{ROOT}/start.png» через меню «View/Tools», проверь «png:{ROOT}/tools.png»; нажми «png:{ROOT}/tools.png» через меню «View/Preview», проверь «png:{ROOT}/preview.png»')

def test_route():
    ui=Demo()
    assert "2" in r.execute(ui,route(),quiet)
    assert ui.commands==[101,102]

@pytest.mark.parametrize("mode",["focus","stale"])
def test_no_repeat(mode):
    ui=Demo()
    ui.mode=mode
    with pytest.raises(r.Clarify):r.execute(ui,route(),quiet)
    assert ui.commands==[101]

def test_changed_template(tmp_path):
    p=tmp_path/"icon.png"
    p.write_bytes((ROOT/"start.png").read_bytes())
    plan=r.steps(f'визуально найди «png:{p}»')
    p.write_bytes((ROOT/"tools.png").read_bytes())
    with pytest.raises(r.Clarify):r.execute(Demo(),plan,quiet)

def test_confirm(monkeypatch):
    sent={}
    office=N(active={},dispatch_group=sent.update)
    s=N(office=office,notify=quiet)
    monkeypatch.setitem(sys.modules,"win32gui",N(GetWindowText=lambda h:"Demo"))
    monkeypatch.setattr(r.desktop10,"catalog",lambda:[N(app="CanvasLab",title="Demo",hwnd=11,pid=22,born=33)])
    line=f'В окне CanvasLab визуально найди «png:{ROOT}/start.png»'
    assert r.handle(s,line) and not sent
    assert r.handle(s,"Отмена") and not sent
    assert r.handle(s,line) and r.handle(s,"Выполняй маршрут")
    assert next(iter(sent.values()))["work54"]["route60"]["binding"]==[11,22,33]
    assert not r.handle(s,"Выполняй маршрут")

def test_ocr(monkeypatch):
    ui=Demo()
    def read(frame,lang,scale):
        label="Настройки" if ui.state==0 else "Параметры"
        return [dict(words=[dict(s=label,x=40*scale,y=40*scale,w=10*scale,h=10*scale)])],scale
    monkeypatch.setattr(r.sight59,"read",read)
    snap=ui.snap
    def capture(need):
        _,im=snap(need)
        return [v.Node("Настройки","id",50000,(30,28,78,64),True,None)],im
    ui.snap=capture
    def act(item):
        assert item[1]=="invoke"
        ui.commands.append(1)
        ui.state=1
    ui.act=act
    r.execute(ui,r.steps('визуально нажми «Настройки», проверь «Параметры»'),quiet)
    assert ui.commands==[1]

@pytest.mark.parametrize("text",["нажми «Сохранить», проверь «Итог»","нажми «Дом»","нажми «Дом», проверь «дом»","найди «Пароль»","найди «значок:неизвестный»","найди «Дом»; нажми «Удалить», проверь «Итог»"])
def test_refuse(text):
    with pytest.raises(r.Clarify):r.steps(text)

def test_duplicate():
    n=v.Node("Настройки","id",50000,(0,0,20,20),True,None)
    with pytest.raises(r.Clarify):r.choose([n,n],(3,3))

def test_work_dispatch(monkeypatch):
    monkeypatch.setattr(r,"run",lambda spec,alive,report:spec["title"])
    assert work54.run(lambda:True,quiet,route60={"title":"Test"})=="Test"

def test_stop():
    stopped=[]
    session=N(office=N(active={"Маршрут/demo.exe":(11,None)},cancel=stopped.append),notify=quiet)
    assert r.handle(session,"Останови маршрут demo")
    assert stopped==[11]

def test_busy():
    s=N(office=N(active={},windows={"job":25}),preview60=(40,dict(binding=[25,2,3],app="demo.exe")))
    with pytest.raises(r.Clarify):r.handle(s,"Выполняй маршрут")
    assert s.preview60 is None

def test_active_refused():
    with pytest.raises(r.Clarify):r.handle(N(),"В активном окне визуально найди «Справка»")
