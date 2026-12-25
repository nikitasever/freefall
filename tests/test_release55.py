from freefall import studio55 as s,work54 as w
from freefall.act.motion54 import Fleet,Motion
from types import SimpleNamespace as N
import pytest
from PIL import Image,ImageDraw
from pathlib import Path

def quiet(*a,**kw):pass
def test_speed():
    f=Fleet(N(notify=quiet))
    f.active={i:(i,Motion(),None) for i in range(1,9)}
    assert f.handle("скорость окна 3 10") and f.active[3][1].delay<f.active[1][1].delay
    assert f.handle("статус прокрутки")

def test_scene(tmp_path):
    p=Path(__file__).resolve().parents[1]/"examples/Studio55/boat.json"
    data=s.parse(f'Нарисуй "{p}" в PNG')
    w.run(lambda:True,quiet,root=tmp_path,**data)
    assert Image.open(next(tmp_path.glob("*.png"))).tobytes()==s.compose(p).tobytes()

@pytest.mark.parametrize("ext",["png","jpg","bmp"])
def test_continue(tmp_path,ext):
    p=tmp_path/("i."+ext)
    Image.new("RGB",(48,48),"red").save(p)
    goal=s.compose(p)
    assert goal.getpixel((60,50))==s.COLORS["красный"]
    im=Image.new("RGB",s.SIZE,"white")
    im.paste(goal.crop((0,0,120,40)),(0,0))
    def draw(c,line):
        assert line[1]>=40
        ImageDraw.Draw(im).line(line,c)
    assert s.transfer(goal,im.copy,draw,lambda:True,quiet,True).tobytes()==goal.tobytes()
    im.putpixel((0,0),(0,0,0))
    with pytest.raises(s.Clarify):s.transfer(goal,im.copy,draw,lambda:True,quiet,True)

class Area:
    CurrentVerticalScrollPercent=0
    CurrentHorizontalScrollPercent=-1
    def SetScrollPercent(self,h,v):self.CurrentVerticalScrollPercent=v

def test_learn():
    assert s.parse("Запомни действия novel.exe 12")["seconds"]==12
    a,b=Area(),Area()
    data=dict(initial={"a":[-1,0],"b":[-1,0]},steps=[["a",[-1,20]],["b",[-1,50]]])
    a.CurrentVerticalScrollPercent=20
    a.SetScrollPercent=lambda *x:pytest.fail("repeated")
    s.replay(data,lambda:{"a":a,"b":b},lambda:Image.new("L",(10,10),b.CurrentVerticalScrollPercent),quiet,quiet)
    assert b.CurrentVerticalScrollPercent==50
    with pytest.raises(s.Clarify):s.replay(data,lambda:{"a":a},None,quiet,quiet)

def test_focus_guard():
    a=Area()
    def stop():raise s.Clarify("focus")
    with pytest.raises(s.Clarify):s.replay(dict(initial={"a":[-1,0]},steps=[["a",[-1,20]]]),lambda:{"a":a},None,stop,quiet)
    assert a.CurrentVerticalScrollPercent==0

def test_missing_source(tmp_path,monkeypatch):
    from freefall import content48
    import shutil
    monkeypatch.setattr(content48,"office",lambda:None)
    shutil.copy(Path(__file__).resolve().parents[1]/"examples/Content48/project.json",tmp_path)
    f=tmp_path/"jobs.json"
    f.write_text('{"jobs":[{"source":"missing.json","alternative":"project.json","mode":"slides"}]}')
    w.batch(str(f),tmp_path,lambda:True,quiet)
    assert next(tmp_path.rglob("pitch.pptx")).stat().st_size>0
