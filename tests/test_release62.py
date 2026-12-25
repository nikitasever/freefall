import asyncio,json,threading
from pathlib import Path
import pytest
from PIL import Image,ImageDraw
from freefall import art62 as a, studio62 as s,desktop10 as d,route60,work54
from freefall.voice_auto import Clarify
from direct_worker import DirectPool

examples=Path(__file__).resolve().parents[1]/"examples"/"Studio62"
targets=[d.Target(n,n,1,app,app) for n,app in enumerate(["mspaint","winword","excel","msedge"],1)]
def ignore(*args,**kw):pass

def test_poster(tmp_path):
    specs,tile=s.prepare(examples/"poster.json")
    spec=specs[0]
    spec.update(channel=str(tmp_path))
    s.atomic(tmp_path/"command",dict(stop=False,pause=False,rev=0))
    work54.run(lambda:True,ignore,studio62=spec,root=tmp_path)
    with Image.open(next(tmp_path.glob("*.png"))) as im:
        assert im.size==(3840,2160) and im.getcolors(256) is None
        projected=a.project(im,[240,135])
        assert all(c in (*work54.PALETTE,work54.WHITE) for _,c in projected.getcolors())

@pytest.mark.parametrize("style",["photo","ink","paint"])
def test_photo(style,tmp_path):
    p=tmp_path/"p.jpg"
    Image.linear_gradient("L").save(p)
    im=a.photo(p,(90,100),style)
    assert im.size==(90,90) and im.getextrema()[0][0]<im.getextrema()[0][1]

def test_repair():
    goal=Image.new("RGB",(32,32),(237,28,36))
    painted=Image.new("RGB",goal.size,"white")
    missed=[True]
    def draw(c,line):
        if missed:
            missed.pop()
            return
        ImageDraw.Draw(painted).line(line,fill=c)
    a.transfer(goal,painted.copy,draw,ignore,ignore)
    assert painted.tobytes()==goal.tobytes()
    with pytest.raises(Clarify):a.transfer(goal,painted.copy,draw,ignore,ignore)

@pytest.mark.parametrize("row",[["=D2"],[" +cmd"],["@SUM"],[float("nan")]])
def test_excel(row):
    with pytest.raises(Clarify):s.validate("excel",[row])

def test_group(monkeypatch):
    monkeypatch.setattr(d,"catalog",lambda:targets)
    monkeypatch.setattr(s,"position",lambda specs,tile,pool:None)
    async def case():
        started=set()
        writes={}
        barrier=asyncio.Event()
        async def execute(name,commands,report):
            spec=commands["work54"]["studio62"]
            g=s.Gate(spec,lambda:True,report)
            kind=g.job["kind"]
            started.add(kind)
            await barrier.wait()
            g.delay=.05
            if kind in ("word","excel"):
                rows=writes[kind]=[]
                def verify(done):assert done==rows
                await asyncio.to_thread(s.write_items,g,ignore,lambda i,row:rows.append(row),verify)
            else:await asyncio.to_thread(g.check)
            report("done","ok")
        class Session:
            office=DirectPool(execute,ignore)
            notify=staticmethod(ignore)
        session=Session()
        def cmd(t):assert route60.handle(session,t)
        cmd(f'Студия "{examples/"control.json"}"')
        cmd("Запусти студию")
        await asyncio.sleep(.02)
        assert started=={"paint","word","excel","browser"}
        assert len(set(session.office.windows.values()))==4
        cmd("Студия 2 пауза")
        cmd("Студия 2 добавь Завершение.")
        cmd("Студия 4 отмени")
        tasks=[t for _,t in session.office.active.values()]
        barrier.set()
        await asyncio.wait_for(asyncio.shield(tasks[2]),3)
        assert not writes["word"] and len(writes["excel"])==6
        cmd("Студия 2 продолжи")
        await asyncio.wait_for(asyncio.gather(*tasks,return_exceptions=True),3)
        assert writes["word"][-1]=="Завершение."
        assert s.dashboard(session).count("Проверено")==3
        assert "Отменено" in s.dashboard(session)
    asyncio.run(case())

@pytest.mark.parametrize("n",[2,4,6,8])
def test_scroll_windows(n,tmp_path):
    p=tmp_path/"config.json"
    jobs=[dict(kind="browser",title=str(i)) for i in range(n)]
    p.write_text(json.dumps(dict(jobs=jobs)))
    windows=[d.Target(i+1,1,1,"msedge",str(i)) for i in range(n)]
    group,tile=s.prepare(p,windows)
    assert tile and len(group)==n
    with pytest.raises(Clarify):s.prepare(p,windows[:-1])

def test_mismatch():
    class Fake:
        job={"items":["data"]}
        add=[]
        check=staticmethod(ignore)
    def verify(rows):
        if rows:raise Clarify("wrong")
    with pytest.raises(Clarify):s.write_items(Fake(),ignore,ignore,verify)

def test_simultaneous_scroll(monkeypatch,tmp_path):
    from freefall.act import motion54,window_group as w
    from types import SimpleNamespace
    from concurrent.futures import ThreadPoolExecutor
    both=threading.Barrier(2)
    positions={}
    monkeypatch.setattr(w.Window,"pin",staticmethod(lambda h:SimpleNamespace(hwnd=h,ready=lambda:True)))
    def fake(window,direction,steps,control):
        class Pattern:
            CurrentVerticalScrollPercent=50
            def Scroll(self,x,y):
                both.wait(timeout=2)
                self.CurrentVerticalScrollPercent+=20*y
                positions[window.hwnd]=self.CurrentVerticalScrollPercent
        obj=Pattern()
        ui=SimpleNamespace(ScrollAmount_NoAmount=0,ScrollAmount_SmallIncrement=1,ScrollAmount_SmallDecrement=-1)
        return motion54.cycle(window,obj,ui,direction,control,lambda h:Image.new("L",(10,10),obj.CurrentVerticalScrollPercent),lambda:3)
    monkeypatch.setattr(w,"_scroll",fake)
    def worker(n):
        folder=tmp_path/str(n)
        folder.mkdir()
        s.atomic(folder/"command",dict(stop=False,pause=False,rev=1,direction="down" if n==1 else "up"))
        gate=s.Gate(dict(channel=str(folder),binding=[n],job=dict(kind="browser",steps=2,delay=.05)),lambda:True,ignore)
        s.scroll(gate,ignore)
    with ThreadPoolExecutor(2) as pool:list(pool.map(worker,[1,2]))
    assert positions=={1:90,2:10}
