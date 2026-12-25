from types import SimpleNamespace as NS
from PIL import Image
import pytest
from freefall import sight59 as s


@pytest.mark.parametrize("request_text",["визуально нажми «Справка»","визуально нажми «Удалить», проверь «Готово»","визуально нажми «Да», проверь «Готово»","визуально нажми «Дом», проверь «дом»","визуально найди «Пароль»"])
def test_refuse(request_text):
    with pytest.raises(s.Clarify):
        s.parse(request_text)


def test_location():
    line=dict(words=[dict(s="Набор",x=2,y=2,w=20,h=10),dict(s="символов:",x=26,y=2,w=30,h=10)])
    assert s.locate([line],2,"Набор символов")== (6,3)
    assert s.locate([line],2,"Наб") is None
    with pytest.raises(s.Clarify):
        s.locate([line,line],2,"Набор")


def test_rescale(monkeypatch):
    def read(frame,lang,scale):
        return ([dict(words=[dict(s="Поиск",x=6,y=6,w=12,h=12)])] if scale==3 else [],scale)
    monkeypatch.setattr(s,"read",read)
    assert s.search(None,"Поиск",lambda *a:None)==(4,4)


@pytest.mark.parametrize("mode",["ok","already","unstable","missing","cancel","relocate","background","wrong_title"])
def test_guarded_click(monkeypatch,mode):
    calls=[]
    gui=NS(GetWindowText=lambda h:"Тест",GetWindowRect=lambda h:(0,0,20,20),GetForegroundWindow=lambda:1)
    ui=NS(guard=lambda:None,focus=2 if mode=="background" else 1,win=NS(gui=gui,h=1),bounds=(0,0,20,20))
    frames=iter([1,2,3,4] if mode=="unstable" else [1,2,2,2,3,3] if mode=="relocate" else [1,1,3,3])
    monkeypatch.setattr(s,"capture",lambda ui: Image.new("RGB",(20,20),next(frames)))
    monkeypatch.setattr(s.time,"sleep",lambda t:None)
    monkeypatch.setattr(s,"click",lambda ui,p:calls.append(p))
    def search(frame,label,report):
        n=frame.getpixel((0,0))[0]
        if label=="Панель" or mode=="already" or (n==3 and mode not in ("missing","unstable")):
            return (n,n)
    monkeypatch.setattr(s,"search",search)
    def run():
        return s.execute(ui,["Панель","Список"],s.apps59.digest("X" if mode=="wrong_title" else "Тест"),mode!="cancel",lambda *a:None)
    if mode in ("ok","already","relocate"):
        assert run()
    else:
        with pytest.raises(s.Clarify):
            run()
    assert calls==([(2,2)] if mode=="relocate" else [(1,1)] if mode in ("ok","missing") else [])
