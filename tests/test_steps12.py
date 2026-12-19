import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from freefall import desktop10 as d, steps12 as steps, autostart11 as auto
from freefall.voice_auto import Clarify
from freefall.providers.fake import FakeProvider

UI=NS(IUIAutomationValuePattern=None,IUIAutomationSelectionItemPattern=None,
      IUIAutomationExpandCollapsePattern=None,IUIAutomationScrollPattern=None)


class Element:
    CurrentIsSelected=CurrentIsReadOnly=CurrentIsPassword=CurrentIsOffscreen=False
    CurrentIsEnabled=True
    CurrentExpandCollapseState=0
    CurrentValue=""
    writes=0
    def __init__(self,name,kind=50004):
        self.CurrentName=name
        self.CurrentControlType=kind
        self.row=d.Control(kind,name,self)
    def GetCurrentPattern(self,n):
        return self
    def QueryInterface(self,i):
        return self
    def SetValue(self,v):
        self.writes+=1
        self.CurrentValue=v
    def Select(self):
        self.CurrentIsSelected=True
    def Expand(self):
        self.CurrentExpandCollapseState=1
    def Collapse(self):
        self.CurrentExpandCollapseState=0


def run(text,scan,guard=lambda:None):
    return steps.execute(steps.parse(text),scan,UI,guard,lambda *_:None)


def test_adapt_after_tab_and_reorder():
    tab=Element("Адрес",50019)
    city,street=Element("Город"),Element("Улица")
    def scan():
        if not tab.CurrentIsSelected:
            return [tab.row]
        return [city.row,street.row] if street.writes else [street.row]
    result=run("выбери вкладку Адрес, затем заполни форму Город: Казань; Улица: Мира, затем прочитай поле Город",scan)
    assert city.CurrentValue=="Казань" and street.CurrentValue=="Мира"
    assert result.index("Улица")<result.index("Город") and result.endswith("Казань")


def test_wait():
    x=Element("Имя")
    scans=iter([[],[x.row]])
    assert "найдено" in run("дождись поля Имя",lambda:next(scans))


def test_tree_and_list():
    branch,item=Element("Проекты",50024),Element("Май",50007)
    run("раскрой узел Проекты, потом выбери пункт списка Май, затем сверни узел Проекты",
        lambda:[branch.row]+([item.row] if branch.CurrentExpandCollapseState else []))
    assert item.CurrentIsSelected and not branch.CurrentExpandCollapseState


@pytest.mark.parametrize("text",["найди поле Имя","заполни форму Имя равно Анна"])
def test_scrolling(text):
    x=Element("Имя")
    sc=Element("Данные",50033)
    sc.CurrentVerticalScrollPercent=0
    sc.CurrentVerticallyScrollable=True
    sc.Scroll=lambda a,b:setattr(sc,"CurrentVerticalScrollPercent",30)
    run(text,lambda:[sc.row] if not sc.CurrentVerticalScrollPercent else [x.row])
    assert sc.CurrentVerticalScrollPercent==30
    assert x.writes==int(text.startswith("заполни"))


@pytest.mark.parametrize("cause",["ambiguous","focus","occupied","failed_verification"])
def test_stop(cause):
    x,y=Element("Имя"),Element("Город")
    if cause=="occupied":
        x.CurrentValue="Мария"
    if cause=="failed_verification":
        x.SetValue=lambda v:setattr(x,"writes",x.writes+1)
    def guard():
        if cause=="focus" and x.writes:
            raise Clarify(d.CHANGED)
    with pytest.raises(Clarify,match="шаге 1"):
        run("заполни форму Имя: Анна; Город: Омск",lambda:[x.row,y.row]+[x.row]*(cause=="ambiguous"),guard)
    assert x.writes<=1 and not y.writes


def test_skip_already_correct():
    x=Element("Город")
    x.CurrentValue="Омск"
    assert "совпадает" in run("заполни форму Город: Омск",lambda:[x.row])
    assert x.writes==0


@pytest.mark.parametrize("bad",["заполни форму Имя: Анна; Имя: Лена","выбери вкладку Адрес, потом отправь",
    "дождись поля Пароль","заполни форму Город: Омск; нажми ОК",";".join(["покажи элементы"]*11)])
def test_bad_plan(bad):
    with pytest.raises(Clarify):
        steps.parse(bad)


def test_registered_app():
    _,s=auto.parse("Открой Редактор и выбери вкладку Адрес, потом заполни форму Город равно Омск",
                   {"редактор":{"path":"demo.exe"}},"fake")
    assert s["action"][0]=="steps" and len(s["action"][2])==2


def test_parallel_session(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    events,jobs=[],[]
    def report(kind,**kwargs):
        events.append(kwargs.get("message",""))
    async def hold(app,commands,notify):
        jobs.append(commands["desktop"])
        await asyncio.Event().wait()
    s=u.Session(FakeProvider(),u.Journal(tmp_path,"fake",tmp_path),report,office=u.DirectPool(hold,report))
    s.desktop.catalog=lambda:[d.Target(n,n,10,f"App{n}","Title") for n in (1,2)]
    async def case():
        try:
            await s.command("покажи окна")
            await s.command("В окне один выбери вкладку Адрес, затем заполни форму Город равно Омск параллельно в окне два раскрой узел Проекты, затем покажи элементы")
            assert "Омск" in events[-1] and "Проекты" in events[-1] and not jobs
            await s.command("подтверждаю")
            await asyncio.sleep(.02)
            assert len(jobs)==2 and all(j["op"]=="steps" and len(j["value"])==2 for j in jobs)
            assert not s.provider.calls
        finally:
            await s.close(True)
    asyncio.run(case())
