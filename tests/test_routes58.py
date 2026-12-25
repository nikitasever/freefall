from types import SimpleNamespace
import pytest
from freefall import routes58 as r, map58


class Demo:
    def __init__(self):
        self.current = "one"
        self.calls = []
        self.win = SimpleNamespace(guard=lambda write: None)
        self.live = True
        self.mode = ""

    def guard(self):
        if not self.live:
            raise InterruptedError

    def identity(self):
        return ["example", 53]

    def snapshot(self):
        names = ["one", "two", "three"]
        if self.mode == "duplicate":
            names.append("two")
        if self.mode == "changed" and self.current == "two":
            return [SimpleNamespace(role=50019,visible=True,aid="changed",name=n) for n in names], None
        return [SimpleNamespace(role=50019,visible=True,aid=n,name=n) for n in names], None

    def satisfied(self,n,*args):
        return n.name == self.current

    def perform(self,n,op,value):
        assert op == "select"
        self.calls.append(n.name)
        if self.mode == "cancel":
            self.live = False
        elif self.mode != "noop":
            self.current = n.name


@pytest.fixture
def run(tmp_path,monkeypatch):
    demo = Demo()
    ticks = iter(range(100))
    monkeypatch.setattr(r,"time",SimpleNamespace(sleep=lambda _:None, monotonic=lambda:next(ticks)))
    monkeypatch.setattr(r,"describe",lambda *_: ("id",{}))
    def call(op="explore", confirmed=True):
        return r.navigate(demo,tmp_path,op,"three",confirmed,lambda *_:None)
    return demo,call


def test_verified_round_trip(run):
    demo,call = run
    call()
    assert demo.calls == ["two","three","one"]
    assert call("plan",False).endswith("one → two → three")
    assert len(demo.calls)==3
    assert call("go").endswith("three")
    assert demo.current=="three"


@pytest.mark.parametrize("mode",["cancel","noop","duplicate"])
def test_failed_exploration(run,tmp_path,mode):
    demo,call = run
    demo.mode = mode
    with pytest.raises(InterruptedError if mode=="cancel" else r.Clarify):
        call()
    assert len(demo.calls)<=1 and not list(tmp_path.iterdir())


def test_confirmation(run):
    demo,call = run
    with pytest.raises(r.Clarify):
        map58.parse("исследуй разделы Paint")
    with pytest.raises(r.Clarify):
        call(confirmed=False)
    assert not demo.calls


def test_graph():
    assert r.shortest([("a","b"),("b","a"),("a","c"),("b","c")],"a","c")==["a","c"]
    with pytest.raises(r.Clarify):
        r.shortest([("a","b")],"b","a")


def test_wrong_content_stops_next_step(run):
    demo,call = run
    call()
    demo.calls.clear()
    demo.mode = "changed"
    with pytest.raises(r.Clarify, match="Переход не подтверждён"):
        call("go")
    assert demo.calls == ["two"]


def test_plain_speech():
    spec = map58.parse("перейди в раздел Вид в Paint подтверждаю")["map58"]
    assert spec["destination"]=="Вид" and spec["confirmed"]
    assert map58.parse("маршрут к разделу «Вид» в Paint")["map58"]["op"]=="plan"
