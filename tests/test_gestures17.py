import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from PIL import Image
from freefall import gestures17 as g, desktop10 as d
from freefall.voice_auto import Clarify
from freefall.providers.fake import FakeProvider


@pytest.mark.parametrize("text,answer",[
    ("нажми 120 90",(False,[(120,90)])),
    ("кликни 12, 42",(False,[(12,42)])),
    ("перетащи из 10 20 в 100 200",(True,[(10,20),(100,200)])),
    ("перетащи красный квадрат в центр",(True,None)),
    ("нажми на вкладку Отчёты",(False,None)),
    ("найди сумму",None)])
def test_parse(text,answer):
    assert g.parse(text)==answer


@pytest.mark.parametrize("text",["перетащи 1 1","нажми -1 40","нажми 100000 2","нажми Отправить",
                                  "нажми А затем нажми Б","кликни password","перетащи 1 2 в 4"])
def test_invalid(text):
    with pytest.raises(Clarify):
        g.parse(text)


@pytest.mark.parametrize("pts",[[[1,True]],[[2,1001]],[[2,3],[2,3]],[],[[0,-1]],"yes"])
def test_bad_locations(pts):
    with pytest.raises(Clarify):
        g.decode({"points":pts},(800,600),False)


def test_drag():
    events=[]
    g.deliver([(20,10),(140,90)],lambda m,p:events.append((m,p)),lambda:None,lambda _:None)
    assert events[0]==(g.DOWN,(20,10)) and events[-1]==(g.UP,(140,90))
    assert all(m==g.MOVE for m,_ in events[1:-1])
    assert len(events)>=10


def test_emergency_release():
    events=[]
    def guard():
        if len(events)>2:
            raise Clarify("changed")
    with pytest.raises(Clarify):
        g.deliver([(20,10),(140,90)],lambda m,p:events.append((m,p)),guard,lambda _:None)
    assert events[-1][0]==g.UP and events[-1][1]==events[-2][1]


def test_visual_execution():
    frames=iter([Image.new("RGB",(100,90),c) for c in ("red","red","blue")])
    p=FakeProvider(script=['{"points":[[500,500],[1000,1000]]}','{"ok":true,"evidence":"Объект перенесён"}'])
    sent=[]
    client=NS(size=(801,601),check=lambda:None,perform=sent.append)
    answer=asyncio.run(g.execute("перетащи объект вправо",p,lambda:next(frames),client,lambda *_:None))
    assert sent==[[(400,300),(800,600)]] and answer=="Объект перенесён"
    assert [c["images"] for c in p.calls]==[1,2]


@pytest.mark.parametrize("failure",["bounds","stale","unverified"])
def test_no_repeat(failure):
    frames=iter([Image.new("RGB",(100,90),c) for c in ("red","blue" if failure=="stale" else "red","blue")])
    sent=[]
    client=NS(size=(100,90),check=lambda:None,perform=sent.append)
    with pytest.raises(Clarify):
        asyncio.run(g.execute("нажми 100 10" if failure=="bounds" else "нажми 50 40",
                              FakeProvider(script='{"ok":false}'),lambda:next(frames),client,lambda *_:None))
    assert len(sent)==int(failure=="unverified")


def test_parallel_and_launch(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    import apps15
    pin={"path":"editor.exe","digest":"test"}
    monkeypatch.setattr(apps15.autostart11,"registered",lambda:{"редактор":pin})
    events=[]
    s=u.Session(FakeProvider(script='{"fix":0}'),u.Journal(tmp_path,"fake",tmp_path),lambda k,**kw:events.append(kw))
    s.goals.root=tmp_path
    s.desktop.catalog=lambda:[d.Target(15,102,1,"Demo","Title")]
    jobs={}
    async def launch(app,cmd,report):
        jobs[app]=cmd
        await asyncio.sleep(.02)
        assert len(jobs)==2
        report("done","Изменение проверено")
    monkeypatch.setattr(apps15,"launch",launch)
    async def case():
        await s.command("покажи окна")
        await s.command("Визуально в окне один перетащи 10 20 в 30 40 параллельно открой Редактор и нажми на вкладку Формат")
        assert not jobs and "editor.exe" in events[-1]["message"]
        assert "перетащи" in events[-1]["message"] and "Автоповтора" in events[-1]["message"]
        await s.command("подтверждаю")
        await s.goals.task
        assert jobs["один"]["desktop"]["op"]=="visual16"
        assert jobs["редактор"]["autostart"]["action"]==["visual16","","нажми на вкладку Формат"]
        assert events[-1]["state"]=="done"
        await s.close(True)
    asyncio.run(case())
