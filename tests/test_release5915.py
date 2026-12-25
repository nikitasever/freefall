from types import SimpleNamespace as NS
import time
import pytest
from freefall import universal59 as u, vector59 as v
from freefall.voice_auto import Clarify


def test_binding(monkeypatch):
    item=NS(hwnd=7,pid=8,born=9,title="Документ 5915",app="notepad")
    items=[item]
    monkeypatch.setattr(u.desktop10,"catalog",lambda:items)
    assert u.resolve("В окне «Документ 5915» найди меню")[1]==[7,8,9]
    with pytest.raises(Clarify):
        u.resolve("В окне notepad удали файл")
    items.append(item)
    with pytest.raises(Clarify):
        u.resolve("В окне notepad найди меню")


@pytest.mark.parametrize("raw",['[]','[[true,"find",""]]','[[0,"on",""]]','[[0,"text","X"]]','[[0,"find",""]]'])
def test_bad_plan(raw):
    with pytest.raises(Clarify):
        u.decode(raw,[("Поле",["text","find"],"id")],"напиши «A»")


def test_exact():
    rows=[("Документ",["text","find"],"id")]
    req="напиши «Проверка»"
    assert u.decode(u.exact(req,rows),rows,req)==[["text","Документ","Проверка","id"]]
    assert u.exact(req,rows*2) is None


def test_group():
    calls=[]
    office=NS(active={},windows={"busy":2},dispatch_group=calls.append)
    plans=[("editor.exe",[i,3,4],[["find","Меню","","id"]],"stamp","") for i in (1,2)]
    def perform(command):
        u.handle(NS(office=office),"",command,(time.monotonic()+10,"uia",None,None,plans),lambda s:None)
    with pytest.raises(Clarify):
        perform("разрешаю анализ окна")
    with pytest.raises(Clarify):
        perform("выполняй план")
    assert not calls
    office.windows.clear()
    perform("выполняй план")
    assert len(calls)==1 and len(calls[0])==2


def test_changed_window():
    ui=NS(win=NS(h=2,gui=NS(GetWindowText=lambda h:"новое окно")))
    with pytest.raises(Clarify):
        u.execute(ui,[["find","Меню","","id"]],"old",True,None)


def test_layers():
    canvas=v.render("box #ed1c24 150 250 270 330 20\nmirror\noval #fff200 480 380 55 25 15")
    assert canvas.getpixel((210,290))==canvas.getpixel((750,290))==(237,28,36)


@pytest.mark.parametrize("first",["eye 300 300 20","mirror","oval #ed1c24 0 0 120 80 0","run x"])
def test_invalid_image(first):
    with pytest.raises(Clarify):
        v.render(first+"\nmirror\nbox #ed1c24 200 200 800 500 0")
