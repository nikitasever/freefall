import asyncio
import json
from pathlib import Path
import sys
import pytest
from freefall import goals13 as g
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


def step(tool,task,after=(),**kwargs):
    return dict(tool=tool,task=task,after=list(after),**kwargs)


def plan(*rows):
    return g.validate({"steps":list(rows)})


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    import goal_worker as w
    return u,w


@pytest.mark.parametrize("bad",[
    step("vm","app"),step("desktop","click"),step("shell","test"),step("analysis","x"),
    step("notes","x",[1]),step("notes","x",[True]),step("notes","x",path="C:/demo"),
    step("search","user@example.net"),step("search","topic",alternate="password"),
    step("calculator","bad"),step("notes","x",alternate="remote")])
def test_bad_plan(bad):
    with pytest.raises(Clarify):
        plan(bad)


def test_dependency_limits():
    with pytest.raises(Clarify):
        plan(*[step("search",str(n)) for n in range(5)])
    with pytest.raises(Clarify):
        plan(*[step("notes",str(n)) for n in range(11)])


def test_review_changes_branch(tmp_path,modules):
    _,w=modules
    rows=plan(step("search","A",alternate="B"),step("document","report",[1]),step("calculator","3*7"))
    provider=FakeProvider(script=["First",'{"fix":1,"reason":"irrelevant"}',"Updated",'{"fix":0}'])
    store=w.Store(tmp_path)
    calls=[]
    async def search(q):
        calls.append(q)
        return "https://example.net/"+q
    store.search=search
    m=g.Mission(provider,"compare",rows,store,lambda _:None)
    asyncio.run(m.run())
    assert calls==["A","B"] and m.attempts=={1:2,2:2,3:1}
    from docx import Document
    assert Document(store.files[2]).paragraphs[0].text=="Updated"
    assert "example.net/B" in provider.calls[2]["messages"][1].content
    assert len(list(tmp_path.glob("*.docx")))==1


def test_repair_insert_analysis(tmp_path,modules):
    _,w=modules
    rows=plan(step("spreadsheet","budget"))
    provider=FakeProvider(script=["bad json",'{"task":"make two columns","prepare":"sum amounts"}',
        "17",'[["Sum"],[17]]','{"fix":0}'])
    m=g.Mission(provider,"budget",rows,w.Store(tmp_path),lambda _:None)
    asyncio.run(m.run())
    from openpyxl import load_workbook
    assert load_workbook(m.store.files[1]).active["A2"].value==17
    assert '"analysis": "17"' in provider.calls[3]["messages"][1].content
    assert m.attempts[1]==2


def test_failed_parent_and_independent_result(tmp_path,modules):
    _,w=modules
    rows=plan(step("search","topic"),step("document","dependent",[1]),step("calculator","4+5"))
    store=w.Store(tmp_path)
    async def fail(q):
        raise TimeoutError
    store.search=fail
    m=g.Mission(FakeProvider(),"test",rows,store,lambda _:None)
    with pytest.raises(Clarify,match="Заблокированы"):
        asyncio.run(m.run())
    assert m.attempts=={1:3,2:0,3:1} and list(store.files)==[3]


def test_six_workers(tmp_path,modules):
    _,w=modules
    rows=plan(*[step("notes",str(i)) for i in range(8)])
    state=[0,0]
    class Provider:
        async def stream(self,messages,**kwargs):
            if messages[0].content==g.REVIEW:
                yield '{"fix":0}'
                return
            state[0]+=1
            state[1]=max(state)
            await asyncio.sleep(.01)
            state[0]-=1
            yield "ok"
    m=g.Mission(Provider(),"test",rows,w.Store(tmp_path),lambda _:None)
    asyncio.run(m.run())
    assert state==[0,6] and len(m.done)==8


def test_voice_to_files(tmp_path,modules,monkeypatch):
    u,w=modules
    import voice_auto
    rows=[step("search","video cards"),step("analysis","compare",[1]),
          step("spreadsheet","Excel",[2]),step("document","Word",[2])]
    events=[]
    class Provider:
        async def stream(self,messages,**kwargs):
            prompt=messages[0].content
            data=json.loads(messages[1].content)
            if prompt==g.PLAN:
                yield json.dumps({"steps":rows})
            elif prompt==g.REVIEW:
                assert len(data["outputs"])==4
                yield '{"fix":0}'
            elif data["task"]=="compare":
                assert "https://" in data["inputs"]["1"]
                yield "shared evidence"
            else:
                assert data["inputs"]["2"]=="shared evidence"
                yield '[["Model"],["test"]]' if data["task"]=="Excel" else "report"
    async def search(app,q):
        assert app=="browser" and q=="video cards"
        return "https://example.net"
    monkeypatch.setattr(w,"search",search)
    s=u.Session(Provider(),u.Journal(tmp_path,"fake",tmp_path),lambda k,**kw:events.append(kw))
    s.goals.root=tmp_path
    phrases=iter(["Фрифол, моя цель — сравни видеокарты, подготовь Excel и Word","Подтверждаю"])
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
            for n in range(2):
                await voice_auto.route({"unified":True},None,STT(),(b"pcm",16000))
                await s.pending.join()
                if not n:
                    assert "video cards" in events[-1]["message"] and not s.goals.active()
            await s.goals.task
            assert events[-1]["state"]=="done",events
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            await s.close(True)
    asyncio.run(case())
    path=next(tmp_path.glob("goal-*"))
    assert {f.suffix for f in path.iterdir()}=={".xlsx",".docx",".json",".txt"}
    assert json.loads((path/"plan.json").read_text())["state"]=="done"


@pytest.mark.parametrize("mode",["planning","stale","cancel","running"])
def test_stop(tmp_path,modules,mode):
    u,w=modules
    p=FakeProvider(script=json.dumps({"steps":[step("notes","test")]}))
    s=u.Session(p,u.Journal(tmp_path,"fake",tmp_path),lambda *a,**kw:None)
    s.goals.root=tmp_path
    async def case():
        try:
            if mode=="planning":
                p.delay_s=2
                t=asyncio.create_task(s.command("моя цель — тест"))
                await asyncio.sleep(.01)
                s.accept("останови цель")
                await asyncio.wait_for(t,.5)
                assert not s.dialog.draft
                return
            await s.command("/goal test")
            if mode=="stale":
                s.dialog.draft.until=0
                with pytest.raises(Clarify):
                    await s.command("подтверждаю")
            elif mode=="cancel":
                s.accept("отмена")
            else:
                p.delay_s=2
                await s.command("подтверждаю")
                await asyncio.sleep(.01)
                s.accept("статус")
                s.accept("останови цель")
                await s.goals.close()
            assert not s.goals.active() and not s.dialog.draft
        finally:
            await s.close(True)
    asyncio.run(case())


def test_changed_file_preserved(tmp_path,modules):
    _,w=modules
    store=w.Store(tmp_path)
    store.verify(1,"notes","initial")
    store.check_file(1)
    store.files[1].write_text("edited")
    with pytest.raises(Clarify):
        store.discard(1)
    assert store.files[1].read_text()=="edited"


def test_invalid_plan_rebuilt(tmp_path,modules):
    u,_=modules
    p=FakeProvider(script=['{"steps":[]}',json.dumps({"steps":[step("notes","test")]})])
    s=u.Session(p,u.Journal(tmp_path,"fake",tmp_path),lambda *a,**kw:None)
    async def case():
        try:
            await s.command("спланируй и выполни подготовку заметки")
            assert len(p.calls)==2 and s.dialog.draft.mode=="goal13"
        finally:
            await s.close(True)
    asyncio.run(case())
