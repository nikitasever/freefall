"""Map discovery tests, with no global user input."""
import json
from types import SimpleNamespace
import pytest
from PIL import Image, ImageDraw

from freefall import map58 as m, work54
from freefall.visual56 import Node


class Reader:
    def __init__(self):
        self.label = "Создать"
        self.live = True

    def identity(self):
        return ["example", 42]

    def guard(self):
        if not self.live:
            raise InterruptedError

    def menu(self):
        return {"Файл/Новый": 45, "Меню/Пароль": 50}

    def snapshot(self):
        image = Image.new("RGB", (380, 175), "white")
        ImageDraw.Draw(image).rectangle((180, 90, 260, 120), outline="black", width=2)
        return [Node(self.label, "new", 50000, (0,0,90,25), True, None),
                Node("private value", "field", 50004, (5,40,120,70), True, None),
                Node("Пароль", "pw", 50000, (30,60,55,80), True, None),
                Node("Invisible", "hidden", 50000, (0,0,60,40), False, None)], image

    def patterns(self, node):
        return ["Value"] if node.role == 50004 else ["Invoke"]


def test_dispatch_and_reuse(tmp_path, monkeypatch):
    jobs = {}
    session = SimpleNamespace(office=SimpleNamespace(seq=0,dispatch_group=jobs.update))
    assert work54.handle(session, "Изучи программу Блокнот.")
    spec = jobs["Интерфейс/notepad.exe"]["work54"]
    assert spec == dict(map58=dict(app="notepad.exe", op="scan", seconds=0))
    reader = Reader()
    monkeypatch.setattr(m, "Reader", lambda *args: reader)
    monkeypatch.setitem(__import__("sys").modules, "pythoncom",
                        SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None))
    for _ in range(2):
        result = work54.run(lambda: True, lambda *args: None, root=tmp_path, **spec)
    assert "Создать" in result
    assert result == work54.run(lambda: True, lambda *args: None, root=tmp_path, **m.parse("карта notepad.exe"))
    path, = tmp_path.rglob("*.json")
    text = path.read_text("utf8")
    assert all(word not in text for word in ["Пароль","private value","Invisible"])
    data = json.loads(text)
    assert len(data["states"]) == 1
    view = data["states"][data["current"]]
    assert view["menu"] == ["Файл/Новый"] and len(view["controls"]) == 2
    assert view["hints"] and all(not hint["verified"] for hint in view["hints"])
    assert not list(tmp_path.rglob("*.png"))


def test_cancel_before_commit_keeps_previous(tmp_path):
    r = Reader()
    m.learn(r,"demo.exe",tmp_path,0,lambda *_: None)
    file, = tmp_path.glob("*.json")
    old = file.read_bytes()
    r.label = "Закрыть"
    with pytest.raises(InterruptedError):
        m.learn(r,"demo.exe",tmp_path,0,lambda *_: setattr(r,"live",False))
    assert file.read_bytes() == old and not list(tmp_path.glob("*.tmp"))


def test_states_without_invented_actions(tmp_path,monkeypatch):
    r = Reader()
    ticks = iter([0, .1, .2, 2])
    monkeypatch.setattr(m,"time",SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None))
    m.learn(r,"demo.exe",tmp_path,1,lambda *_: setattr(r,"label","Открыть"))
    data = json.loads(next(tmp_path.glob("*.json")).read_text("utf8"))
    assert len(data["states"]) == 2
    assert data["observations"] == [list(data["states"])]
    assert "actions" not in data


@pytest.mark.parametrize("text", ["изучи cmd.exe", "изучи программу bitwarden", "изучи app.exe 61 секунд"])
def test_blocked(text):
    with pytest.raises(m.Clarify):
        m.parse(text)


def test_no_unintended_scan():
    assert not m.parse("не изучи Paint")
    assert not m.parse("изучи Paint и открой файл")
    assert m.parse("изучи Paint 15 секунд")["map58"]["seconds"] == 15


def test_find_refresh_and_history(tmp_path, monkeypatch):
    r = Reader()
    monkeypatch.setattr(m, "Reader", lambda *args: r)
    monkeypatch.setitem(__import__("sys").modules, "pythoncom",
                        SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None))
    def ask(text):
        return work54.run(lambda: True, lambda *_: None, root=tmp_path, **m.parse(text))
    assert "слева вверху" in ask("Где кнопка «создать» в Paint")
    r.label = "Готово"
    assert "раньше" in ask("найди кнопку Создать в Paint")
    assert "Файл → Новый" in ask("где пункт Новый в Paint")
    assert "не найден" in ask("где кнопка Новый в Paint")
    assert "не найден" in ask("найди элемент Пароль в Paint")
    assert not m.parse("найди файл в Paint")


def test_find_duplicate_and_long_list():
    view = m.describe(Reader())[1]
    c = view["controls"][0]
    view["controls"] = [dict(c,label=str(i)) for i in range(10)] + [c]
    data = dict(current="a",states={"a":view})
    assert "слева" in m.locate(data,"Создать")
    view["controls"].append(dict(c,box=[300,130,350,160]))
    answer = m.locate(data,"Создать")
    assert "Совпадений 2" in answer and "справа внизу" in answer
