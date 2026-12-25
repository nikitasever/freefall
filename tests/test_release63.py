import asyncio
from types import SimpleNamespace
import pytest
from PIL import Image,ImageDraw
from freefall import atelier63 as a,conductor63 as c,studio62 as s,art62,desktop10,route60
from freefall.voice_auto import Clarify
from direct_worker import DirectPool

cmd="Студия, нарисуй ночной маяк в Paint, напиши в Word статью про ветер, заполни Excel примером бюджета и прокручивай сайт в браузере"
def ignore(*a,**k):pass

@pytest.mark.parametrize("subject",["ночной маяк","дом в горах","снеговика","зимний пейзаж"])
def test_reference(subject):
    image=art62.compose(a.scene(subject),ignore,ignore)
    assert image.size==(1920,1080) and image.getcolors(256) is None
    from freefall.paint import COLORS
    palette=a.available([SimpleNamespace(name=v[0],enabled=True) for v in COLORS.values()])
    assert len(palette)==20
    goal=a.projection(image,[320,180],palette)
    assert len(goal.getcolors())>6
    assert all(color in palette for _,color in goal.getcolors())

def test_three_pass():
    im=Image.new("RGB",(32,32),"white")
    goal=im.copy()
    for y,width in enumerate((16,8,1)):
        ImageDraw.Draw(goal).line((0,y,width-1,y),(y,78,207))
    assert [stage for stage,_,_ in a.vectors(goal,im)]==[0,1,2]
    calls=[]
    def draw(color,line):
        calls.append(line)
        if len(calls)!=2:ImageDraw.Draw(im).line(line,color)
    a.transfer(goal,im.copy,draw,ignore,ignore)
    assert calls[1]==calls[2] and len(calls)==4 and im.tobytes()==goal.tobytes()

def test_stop_on_damage():
    im=Image.new("RGB",(24,24),"white")
    def draw(c,line):im.putpixel((0,0),(1,2,3))
    with pytest.raises(Clarify):a.transfer(Image.new("RGB",im.size,"black"),im.copy,draw,ignore,ignore)

def test_preserve_exact():
    im=Image.new("RGB",(32,32),(117,31,42))
    assert a.projection(im,[32,32],{(117,31,42):1}).tobytes()==im.tobytes()

def test_parallel(monkeypatch):
    windows=[desktop10.Target(i,i,1,k,k) for i,k in enumerate(("mspaint","winword","excel","msedge"),1)]
    monkeypatch.setattr(desktop10,"catalog",lambda:windows)
    monkeypatch.setattr(s,"position",ignore)
    async def case():
        end=asyncio.Event()
        async def execute(name,commands,report):
            await end.wait()
            report("done","ok")
        session=SimpleNamespace(office=DirectPool(execute,ignore),notify=ignore)
        assert route60.handle(session,cmd)
        assert len(session.office.active)==4
        jobs=session.jobs62
        assert route60.handle(session,"Студия пауза рисунок")
        assert jobs[1]["command"]["pause"]
        assert route60.handle(session,"Студия добавь в Word Дополнение")
        assert route60.handle(session,"Студия добавь в Excel Ручки 3 40")
        assert route60.handle(session,"Студия вверх браузер")
        assert jobs[2]["command"]["add"]==["Дополнение"]
        assert jobs[3]["command"]["add"]==[["Ручки",3,40,120]]
        assert jobs[4]["command"]["direction"]=="up"
        assert route60.handle(session,"Студия продолжи рисунок")
        assert not jobs[1]["command"]["pause"]
        end.set()
        await asyncio.gather(*(r["task"] for r in jobs.values()))
    asyncio.run(case())

@pytest.mark.parametrize("text",["нарисуй маяк; удали файлы","заполни Excel","напиши статью про планеты","нарисуй тигра"])
def test_unknown(text):
    with pytest.raises(Clarify):c.plan(text)
