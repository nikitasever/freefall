from types import SimpleNamespace as N
import pytest
from PIL import Image,ImageDraw
from freefall import visual56 as v, work54

def parse(body):return v.parse("Интерфейс demo.exe "+body)["visual"]
def quiet(*a,**k):pass
@pytest.fixture(autouse=True)
def fast(monkeypatch):monkeypatch.setattr(v,"time",N(sleep=quiet))

class Mock:
    def __init__(self):
        self.items=[v.Node("Подпись","tag",1,(2,2,24,24),True,None)]
        self.value={}
        self.events=[]
        self.image=Image.new("RGB",(64,64),"white")
    def snapshot(self):return self.items,self.image.copy()
    def guard(self):pass
    def satisfied(self,n,op,x):return n.visible if op=="show" else self.value.get((n.aid,op))==x and op!="invoke"
    def perform(self,n,op,x):
        self.events.append(op)
        self.value[n.aid,op]=x
        if op=="show":n.visible=True
        if op=="invoke":self.items.append(v.Node("Готово","done",2,(2,2,24,24),True,None))
        ImageDraw.Draw(self.image).rectangle(n.box,fill="red" if len(self.events)%2 else "blue")

@pytest.mark.parametrize("body",['заполни "Пароль" = "abc"','нажми "Сохранить"','установи "a" = "inf"','выбери "a"; команда "b"','заполни "a"'])
def test_bad(body):
    with pytest.raises(v.Clarify):parse(body)

def test_chain():
    ui=Mock()
    ui.items[0].visible=False
    goals=parse('включи "#tag"; заполни "Подпись" = "Обзор"; установи "#tag" = "7,5"; нажми "#tag" -> "Готово"')
    v.execute(ui,goals,quiet)
    assert ui.events==["show","toggle","text","range","invoke"]
    v.execute(ui,goals,quiet)
    assert len(ui.events)==5

def test_parent():
    ui=Mock()
    ui.items[0].visible=False
    ui.items.append(v.Node("Параметры","box",50026,(30,30,50,50),True,None))
    ui.ancestor=lambda n,rows:rows[1] if not ui.events else None
    v.execute(ui,parse('выбери "#tag"'),quiet)
    assert ui.events==["expand","show","select"]

def test_image(tmp_path):
    ui=Mock()
    ImageDraw.Draw(ui.image).rectangle((5,5,14,14),fill="black")
    path=tmp_path/"icon.png"
    ui.image.crop(ui.items[0].box).save(path)
    v.execute(ui,parse(f'выбери "png:{path}"'),quiet)
    assert ui.events==["select"]

@pytest.mark.parametrize("case",["duplicate","focus","unchanged","unrelated"])
def test_no_repeat(case):
    ui=Mock()
    if case=="duplicate":ui.items*=2
    if case=="focus":ui.guard=lambda:(_ for _ in ()).throw(v.Clarify("focus"))
    def act(n,op,x):
        ui.events.append(op)
        ui.value[n.aid,op]=x
        if case=="unrelated":ImageDraw.Draw(ui.image).rectangle((31,31,60,60),fill="black")
    ui.perform=act
    with pytest.raises(v.Clarify):v.execute(ui,parse('включи "#tag"'),quiet)
    assert len(ui.events)==(0 if case in ("duplicate","focus") else 1)

def test_dispatch():
    received={}
    assert work54.handle(N(office=N(seq=1,dispatch_group=received.update)),'Интерфейс demo.exe обзор')
    assert received["Интерфейс/demo.exe"]["work54"]==dict(target="demo.exe",visual=[])

def test_range_guard():
    ui=v.UI.__new__(v.UI)
    ui.pattern=lambda *a:N(CurrentIsReadOnly=False,CurrentMinimum=0,CurrentMaximum=10)
    with pytest.raises(v.Clarify):ui.perform(None,"range",11)
