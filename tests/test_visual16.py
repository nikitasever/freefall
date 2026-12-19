import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS
from PIL import Image
import pytest
from freefall import visual16 as v,desktop10 as d
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


class Element:
    CurrentIsSelected=CurrentIsPassword=CurrentIsOffscreen=CurrentIsReadOnly=False
    CurrentIsEnabled=True
    CurrentValue=""
    CurrentToggleState=0
    CurrentExpandCollapseState=0
    CurrentVerticalScrollPercent=0
    CurrentVerticallyScrollable=True
    calls=0
    def __init__(self,kind,name,uid=1):
        self.CurrentName=name
        self.CurrentControlType=kind
        self.row=d.Control(kind,name,self)
        self.uid=uid
    def GetRuntimeId(self):
        return [self.uid]
    def GetCurrentPattern(self,idx):
        return self
    def QueryInterface(self,api):
        return self
    def Select(self):
        self.calls+=1
        self.CurrentIsSelected=True
    def SetValue(self,value):
        self.calls+=1
        self.CurrentValue=value
    def Toggle(self):
        self.calls+=1
        self.CurrentToggleState=1-self.CurrentToggleState
    def Expand(self):
        self.calls+=1
        self.CurrentExpandCollapseState=1
    def Scroll(self,x,y):
        self.calls+=1
        self.CurrentVerticalScrollPercent=10


UI=NS(IUIAutomationValuePattern=None,IUIAutomationTogglePattern=None,
      IUIAutomationSelectionItemPattern=None,IUIAutomationExpandCollapsePattern=None,
      IUIAutomationScrollPattern=None)
IMAGE=Image.new("RGB",(100,90),"blue")


def run(goal,provider,snapshot,guard=lambda:None):
    return asyncio.run(v.cycle(goal,provider,snapshot,UI,guard,lambda *_:None))


def test_unfamiliar_tab_then_new_field():
    tab=Element(50019,"Справочник")
    field=Element(50004,"Город")
    def snapshot():
        return IMAGE,[field.row] if tab.calls else [tab.row]
    p=FakeProvider(script=['{"id":1}','{"id":1}','{"done":"Поле заполнено"}'])
    assert "заполнено" in run("заполни поле Город текст Омск",p,snapshot)
    assert tab.calls==field.calls==1 and field.CurrentValue=="Омск"
    assert all(c["images"]==1 for c in p.calls)
    assert not json.loads(p.calls[-1]["messages"][1].content)["pending"]


@pytest.mark.parametrize("kind,name,goal",[(50024,"Май","найди доход"),(50002,"Сетка","включи флажок Сетка"),
    (50033,"Данные","найди итог"),(50004,"Фирма","прочитай поле Фирма")])
def test_dynamic_actions(kind,name,goal):
    item=Element(kind,name)
    p=FakeProvider(script=['{"id":1}','{"done":"Готово"}'])
    run(goal,p,lambda:(IMAGE,[item.row]))
    data=json.loads(p.calls[-1]["messages"][1].content)
    assert len(data["history"])==1
    assert item.calls==(0 if kind==50004 else 1)


@pytest.mark.parametrize("change",["runtime","pixels","label"])
def test_discard_stale(change):
    item=Element(50019,"Демо")
    other=Element(50019,"Другая" if change=="label" else "Демо",2 if change=="runtime" else 1)
    img=Image.new("RGB",IMAGE.size,"red") if change=="pixels" else IMAGE
    frames=iter([(IMAGE,[item.row])]+[(img,[other.row])]*3)
    p=FakeProvider(script=['{"id":1}','{"done":"Найдено"}'])
    assert run("найди итог",p,lambda:next(frames))=="Найдено"
    assert not item.calls and not other.calls


@pytest.mark.parametrize("decision",['{"id":true}','{"id":20}','{"id":1,"value":"X"}','{"x":5,"y":4}',
    '{"done":"готово"}','{"blocked":"нет доступа"}','invalid'])
def test_bad_proposal(decision):
    field=Element(50004,"Имя")
    with pytest.raises(Clarify):
        run("заполни поле Имя текст Ира",FakeProvider(script=decision),lambda:(IMAGE,[field.row]))
    assert not field.calls


def test_focus_during_inference():
    tab=Element(50019,"Данные")
    p=FakeProvider(script='{"id":1}')
    def guard():
        if p.calls:
            raise Clarify("focus")
    with pytest.raises(Clarify,match="focus"):
        run("найди результат",p,lambda:(IMAGE,[tab.row]),guard)
    assert tab.calls==0


def test_no_arbitrary_invoke_or_duplicate():
    rows=[Element(50000,"Оплатить").row,Element(50019,"Итог").row,Element(50019,"Итог").row]
    assert v.options(rows,UI,[],set())==[]


def test_protected_window():
    obj=Element(50004,"Имя")
    obj.CurrentIsPassword=True
    root=NS(FindAll=lambda *_:NS(Length=1,GetElement=lambda i:obj))
    with pytest.raises(Clarify,match="защищённый"):
        d.elements(root,NS(CreateTrueCondition=lambda:None),1,lambda:None,visual=True)


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    import apps15
    events=[]
    s=u.Session(FakeProvider(script=['[["Результат"],[42]]','{"fix":0}']),
                u.Journal(tmp_path,"fake",tmp_path),lambda k,**kw:events.append(kw))
    s.goals.root=tmp_path
    windows=[d.Target(i,i,1.0,"Demo"+str(i),"Title") for i in [1,2]]
    s.desktop.catalog=lambda:list(windows)
    monkeypatch.setattr(apps15,"libreoffice",lambda:None)
    return s,apps15,events,windows


def test_voice_to_two_windows_and_excel(env,monkeypatch):
    s,apps,events,windows=env
    import voice_auto
    jobs=[]
    async def launch(app,cmd,report):
        spec=cmd["desktop"]
        assert spec["op"]=="visual16" and spec["provider"]==s.provider_name
        jobs.append(spec)
        await asyncio.sleep(.03)
        assert len(jobs)==2
        report("done","Итого "+str(spec["target"]["pid"]))
    monkeypatch.setattr(apps,"launch",launch)
    phrases=iter(["Покажи окна","Визуально в окне один найди доход параллельно в окне два найди расходы, затем сведи в Excel.","Подтверждаю"])
    class STT:
        async def transcribe(self,*args):
            return next(phrases)
    def forward(k,**kw):
        if k=="unified":
            s.accept(kw["text"])
    monkeypatch.setattr(voice_auto,"emit",forward)
    async def case():
        task=asyncio.create_task(s.consume())
        try:
            for n in range(3):
                await voice_auto.route({"unified":True},None,STT(),(b"pcm",16000))
                await s.pending.join()
                if n==1:
                    assert not jobs and "снимки" in events[-1]["message"] and not s.provider.calls
            await s.goals.task
            assert events[-1]["state"]=="done",events
            assert s.goals.mission.store.files[3].suffix==".xlsx"
            assert len(jobs)==2 and not s.goals.mission.store.native
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("cause",["changed","cancel","unsupported","duplicate"])
def test_refuse(env,cause):
    s,apps,events,windows=env
    async def case():
        try:
            await s.command("покажи окна")
            cmd="/visual в окне 1 найди сумму"
            if cause=="unsupported":
                s.provider.supports_images=False
            if cause=="duplicate":
                cmd+=" параллельно в окне 1 найди итог"
            if cause in ("unsupported","duplicate"):
                with pytest.raises(Clarify):
                    await s.command(cmd)
            else:
                await s.command(cmd)
                if cause=="cancel":
                    s.accept("отмена")
                else:
                    windows.clear()
                    with pytest.raises(Clarify):
                        await s.command("подтверждаю")
            assert not s.goals.active() and not s.provider.calls
        finally:
            await s.close(True)
    asyncio.run(case())


def test_expansion_only_no_button_invoke():
    item=Element(50000,"Фильтры")
    p=FakeProvider(script=['{"id":1}','{"done":"Фильтры раскрыты"}'])
    run("найди фильтры",p,lambda:(IMAGE,[item.row]))
    assert item.CurrentExpandCollapseState==1
    item.GetCurrentPattern=lambda idx:None
    assert not v.options([item.row],UI,[],set())


def test_prior_value_no_repeat():
    item=Element(50004,"Город")
    item.CurrentValue="Омск"
    p=FakeProvider(script=['{"id":1}','{"done":"Омск"}'])
    run("заполни поле Город текст Омск",p,lambda:(IMAGE,[item.row]))
    assert item.calls==0


def test_never_overwrite():
    item=Element(50004,"Город")
    item.CurrentValue="Казань"
    with pytest.raises(Clarify,match="пустое"):
        run("заполни поле Город текст Омск",FakeProvider(script='{"id":1}'),lambda:(IMAGE,[item.row]))
    assert item.calls==0
