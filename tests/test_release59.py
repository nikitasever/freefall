from types import SimpleNamespace
import pytest
from PIL import Image
from freefall import executor59 as e, map58, work54


def test_dispatch():
    jobs = {}
    session = SimpleNamespace(office=SimpleNamespace(seq=1,dispatch_group=jobs.update))
    assert work54.handle(session,"Цель в Demo.exe открой раздел Архив затем найди Вид, подтверждаю.")
    job = jobs["Интерфейс/demo.exe"]["work54"]["map58"]
    assert job["goals"]==[["section","Архив",""],["find","Вид",""]]
    assert job["confirmed"]


@pytest.mark.parametrize("body",["открой раздел Вид","выполни команду Удалить, подтверждаю",
    "найди Пароль","найди A затем включи флажок B","не открывай раздел X, подтверждаю",
    "найди X;"*6+"найди Y"])
def test_validate(body):
    with pytest.raises(e.Clarify):
        map58.parse("цель в demo.exe "+body)


class Fake:
    def __init__(self):
        self.win=SimpleNamespace(guard=lambda write:None)
        self.live=True
        self.toggled=False
        self.paint=True
        self.calls=0
        self.duplicate=False

    def guard(self):
        if not self.live:
            raise InterruptedError

    def identity(self):
        return ["example",100]

    def snapshot(self):
        n=SimpleNamespace(visible=True,name="Grid",role=50002,box=(0,0,20,20))
        return [n]*(1+self.duplicate), Image.new("RGB",(50,50),"black" if self.toggled and self.paint else "white")

    def satisfied(self,n,op,value):
        return self.toggled==value

    def perform(self,node,op,value):
        self.calls+=1
        self.toggled=value

    def menu(self):
        return {"File/New":12}


@pytest.fixture
def ui(monkeypatch):
    monkeypatch.setattr(e.sec,"paths",lambda *_: ({},{}))
    monkeypatch.setattr(e,"time",SimpleNamespace(monotonic=lambda:0,sleep=lambda _:None))
    return Fake()


def run(ui,folder,goals):
    return e.execute(ui,folder,goals,True,lambda *_:None)


def test_read_only_and_idempotent(ui,tmp_path):
    assert "File/New" in run(ui,tmp_path,[["find","New",""]])
    assert not ui.calls
    assert "действий 1" in run(ui,tmp_path,[["on","Grid",""]]*2)
    assert ui.calls==1


def test_screenshot_mismatch_blocks_next_goal(ui,tmp_path):
    ui.paint=False
    with pytest.raises(e.Clarify,match="изображение"):
        run(ui,tmp_path,[["on","Grid",""],["off","Grid",""]])
    assert ui.calls==1


def test_duplicate_blocks_input(ui,tmp_path):
    ui.duplicate=True
    with pytest.raises(e.Clarify,match="Несколько"):
        run(ui,tmp_path,[["on","Grid",""]])
    assert not ui.calls


def test_cancel_before_write(ui,tmp_path):
    def report(_,message):
        if "Шаг" in message:
            ui.live=False
    with pytest.raises(InterruptedError):
        e.execute(ui,tmp_path,[["on","Grid",""]],True,report)
    assert not ui.calls


def test_direct_unconfirmed(ui,tmp_path):
    with pytest.raises(e.Clarify):
        e.execute(ui,tmp_path,[["on","Grid",""]],False,lambda *_:None)
    assert not ui.calls
