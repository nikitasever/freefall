import json,shutil
from types import SimpleNamespace as NS
from pathlib import Path
import pytest
from PIL import Image,ImageDraw
from freefall import work54 as w
from freefall.act import motion54 as m

@pytest.mark.parametrize("count",[2,4,6,8])
def test_windows(count):
    assert m.parse(f"Прокручивай {count} окна Edge вниз до остановки")==("start",count,1)
    f=m.Fleet(NS(notify=lambda *a,**k:None))
    f.active={80000+i:(i,m.Motion(),None) for i in range(1,count+1)}
    assert f.handle("ещё быстрее")
    assert f.handle("приостанови задачу 80002")
    assert f.handle("максимально быстро окно 1")
    a,b=list(f.active.values())[:2]
    assert b[1].paused and not a[1].paused and a[1].delay<b[1].delay<.35
    assert f.handle("продолжи окно 2") and not b[1].paused
    assert f.handle("останови окно 2") and b[1].is_set() and not a[1].is_set()
    assert f.handle("останови прокрутку") and all(v[1].is_set() for v in f.active.values())

def test_feedback():
    c=m.Motion()
    win=NS(hwnd=1,ready=lambda:True)
    ui=NS(ScrollAmount_NoAmount=0,ScrollAmount_SmallIncrement=1)
    scroll=NS(CurrentVerticalScrollPercent=1)
    scroll.Scroll=lambda x,y:setattr(scroll,"CurrentVerticalScrollPercent",30)
    c.notice=lambda *a:c.change("stop")
    image=lambda h:Image.new("L",(90,90),scroll.CurrentVerticalScrollPercent)
    m.cycle(win,scroll,ui,1,c,image,lambda:2)
    assert c.steps==1 and c.first
    c=m.Motion()
    assert not m.cycle(win,scroll,ui,1,c,image,lambda:1)[0] and not c.steps

def test_missing_line():
    canvas=Image.new("RGB",(120,100),"white")
    calls=[];log=[]
    def draw(c,line):
        calls.append(line)
        if len(calls)>1:ImageDraw.Draw(canvas).line(line,c)
    result=w.render(canvas.copy,draw,lambda:True,lambda _,s:log.append(s))
    assert result.tobytes()==list(w.scene())[-1][1].tobytes()
    assert log.count("Локальная коррекция")==1
    assert calls.count(calls[0])==2

def test_batch(tmp_path,monkeypatch):
    from freefall import content48
    monkeypatch.setattr(content48,"office",lambda:None)
    base=Path(__file__).resolve().parents[1]/"examples/Content48"
    shutil.copy(base/"project.json",tmp_path)
    (tmp_path/"bad.json").write_text("{}")
    manifest=tmp_path/"series.json"
    manifest.write_text(json.dumps(dict(jobs=[dict(mode="slides",source="bad.json",alternative="project.json"),dict(mode="xlsx",source="project.json")])))
    logs=[]
    def run():return w.batch(str(manifest),tmp_path,lambda:True,lambda _,s:logs.append(s))
    run()
    assert any("резервный" in l for l in logs)
    deck=next(tmp_path.rglob("pitch.pptx"))
    next(tmp_path.rglob("dashboard.xlsx")).write_bytes(b"bad")
    run()
    assert len(list(tmp_path.rglob("dashboard.xlsx")))==2 and list(tmp_path.rglob("pitch.pptx"))==[deck]
    assert sum("уже проверен" in l for l in logs)==1

def test_offline_dispatcher(tmp_path,monkeypatch):
    import asyncio,offline54
    original=w.run
    monkeypatch.setattr(w,"run",lambda *a,**kw:original(*a,root=tmp_path,**kw))
    async def test():
        local=offline54.Local()
        assert w.handle(local,"Цветной дом в PNG")
        await asyncio.gather(*(task for _,task in local.active.values()))
        assert not local.active
        await local.close()
    asyncio.run(test())
    assert len(list(tmp_path.glob("House*.png")))==1
