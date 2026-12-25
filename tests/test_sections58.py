from types import SimpleNamespace
import pytest
from freefall import map58, sections58 as s


def test_parse():
    cmd = "поручение в Demo.exe раскрой Проект/Вид затем проверь Масштаб, подтверждаю"
    spec = map58.parse(cmd)["map58"]
    assert spec["confirmed"] and len(spec["steps"])==2
    assert map58.parse("структура Demo.exe")["map58"]["steps"]==[]
    assert not map58.parse("не поручение в Demo.exe проверь Вид")


@pytest.mark.parametrize("body",["раскрой Вид","панель Вид, подтверждаю",
    "меню Файл/Открыть, подтверждаю","проверь Пароль","проверь X;"*13+"проверь Y"])
def test_invalid(body):
    with pytest.raises(s.Clarify):
        map58.parse("поручение в demo.exe "+body)


def test_duplicate():
    with pytest.raises(s.Clarify):
        s.one({"Вид":[1],"вид":[2]},"Вид")


@pytest.fixture
def ui(monkeypatch):
    ui = SimpleNamespace(guard=lambda:None,win=SimpleNamespace(guard=lambda _:None),
                         identity=lambda:["demo"],calls=[],visible=[])
    ui.perform = lambda n,op,value:ui.calls.append((n,op))
    ui.state = lambda: ({},{"Показать":[1]}, {}, ui.visible)
    ticks = iter(range(50))
    monkeypatch.setattr(s,"time",SimpleNamespace(sleep=lambda _:None,monotonic=lambda:next(ticks)))
    monkeypatch.setattr(s,"read",lambda _:ui.state())
    return ui


def test_toolbar(ui):
    def invoke(n,op,value):
        ui.calls.append((n,op))
        ui.visible.append("Панель поиска")
    ui.perform=invoke
    s.change(ui,ui.state(),"панель","Показать","Панель поиска")
    with pytest.raises(s.Clarify):
        s.change(ui,ui.state(),"панель","Показать","Панель поиска")
    assert ui.calls==[(1,"invoke")]


def test_no_repeat_and_no_next(ui,tmp_path):
    with pytest.raises(s.Clarify,match="не подтверждён"):
        s.execute(ui,tmp_path,[["панель","Показать","Результат"]]*2,True,lambda *_:None)
    assert ui.calls==[(1,"invoke")] and not list(tmp_path.iterdir())


def test_no_write_without_confirmation(ui,tmp_path):
    with pytest.raises(s.Clarify):
        s.execute(ui,tmp_path,[["панель","Показать","Результат"]],False,lambda *_:None)
    assert not ui.calls


def test_cancel_after_action(ui):
    def guard():
        if ui.calls:
            raise InterruptedError
    ui.guard=guard
    with pytest.raises(InterruptedError):
        s.change(ui,ui.state(),"панель","Показать","Результат")
    assert len(ui.calls)==1
