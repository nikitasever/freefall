import json
from types import SimpleNamespace
import pytest
from PIL import Image
from freefall import control49 as c,canvas49 as a

class Win:
    def __init__(self):
        self.v=10
        self.front=False
        self.calls=[]
        self.sig=["app","region"]
    def guard(self,write):
        if write and self.front:raise c.Clarify("active")
    def inspect(self):return dict(signature=self.sig,identity=["app"],controls={"region":1})
    def frame(self):return Image.new("RGB",(100,90),(int(self.v),100,150))
    def pos(self):return self.v
    def move(self,v):
        self.calls.append(v)
        self.v=v
    def cursor(self):return (30,30)

def task(w,mode,tmp,alive=lambda:True):
    c.monitor(w,mode,.01,tmp,tmp/"profile",alive,lambda *a:None)

def teach(w,tmp,monkeypatch):
    with monkeypatch.context() as m:
        clock=iter([0,0,1])
        m.setattr(c,"time",SimpleNamespace(monotonic=lambda:next(clock),sleep=lambda _:setattr(w,"v",70)))
        task(w,"learn",tmp)
    assert not w.calls

def test49_replay(tmp_path,monkeypatch):
    w=Win()
    teach(w,tmp_path,monkeypatch)
    task(w,"play",tmp_path)
    assert w.calls==[10,70]
    assert json.loads((tmp_path/"status.json").read_text())["changes"]==1

@pytest.mark.parametrize("reason",["focus","signature","cancel","ambiguous"])
def test49_stop(tmp_path,monkeypatch,reason):
    w=Win()
    teach(w,tmp_path,monkeypatch)
    if reason=="focus":w.front=True
    if reason=="signature":w.sig=["different"]
    if reason=="ambiguous":w.sig=None
    with pytest.raises((c.Clarify,InterruptedError)):task(w,"play",tmp_path,lambda:reason!="cancel")
    assert not w.calls

def test49_map(tmp_path):
    w=Win()
    task(w,"scan",tmp_path)
    task(w,"scan",tmp_path)
    assert json.loads((tmp_path/"controls.json").read_text())["new"]==[]
    task(w,"watch",tmp_path)
    assert len(list(tmp_path.glob("*.png")))==1

def test49_router():
    assert c.choose("inspect",{"visual"})["route"]=="visual"
    assert c.choose("smooth",{"API"})["route"]=="API"
    with pytest.raises(c.Clarify):c.choose("scroll",{"visual"})

def test49_parallel(tmp_path):
    lesson=json.loads((c.ROOT/"examples/Control49/lesson.json").read_text())
    out=a.paint(lesson,tmp_path)
    assert max(x["start"] for x in out.values())<min(x["end"] for x in out.values())
    assert json.loads((tmp_path/"complete.json").read_text())["preprocess"]["route"]=="MCP"
    assert Image.open(tmp_path/"drawing.png").getpixel((450,250))==(249,202,114)
    assert (tmp_path/"drawing.svg").read_text().count("polyline")==3
    assert (tmp_path/"raster-live.png").read_bytes()!=(tmp_path/"vector-live.png").read_bytes()

def test49_bad_points():
    with pytest.raises(c.Clarify):a.validate(dict(strokes=[dict(color="#000000",width=4,points=[[1,1],[900,60]])]))

def test49_dispatch():
    received={}
    session=SimpleNamespace(office=SimpleNamespace(dispatch_group=received.update,seq=0))
    assert c.handle(session,"Фон наблюдай app.exe 20")
    assert received["Фон/app.exe"]["control49"]["seconds"]==20
    assert not c.handle(session,"Снимок Chrome")

def test49_no_input():
    for path in [c.__file__,a.__file__,c.ROOT/"scripts/background49.py",c.ROOT/"scripts/brush49.py"]:
        text=c.Path(path).read_text("utf8")
        for forbidden in ("SendInput","SetCursorPos","SetForegroundWindow","SetFocus(","keybd_event","mouse_event","pyautogui","PostMessage","SendKeys"):
            assert forbidden not in text
