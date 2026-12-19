import asyncio
import json
from pathlib import Path
import shutil
from types import SimpleNamespace as NS
import pytest
from freefall import goals13 as g, desktop10 as desk
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    import apps15 as apps
    import goal_worker as worker
    monkeypatch.setattr(apps.autostart11,"registered",lambda:{})
    events=[]
    s=u.Session(FakeProvider(),u.Journal(tmp_path,"fake",tmp_path),lambda k,**kw:events.append(kw))
    s.goals.root=tmp_path
    windows=[desk.Target(i,i,1.0,"Demo"+str(i),"Local title") for i in [1,2]]
    s.desktop.catalog=lambda:list(windows)
    return s,apps,worker,events,windows


def row(tool,task,after=()):
    return dict(tool=tool,task=task,after=list(after))


def model(*rows):
    return json.dumps({"steps":rows})


def test_parallel_windows_to_report(env,monkeypatch):
    s,apps,w,events,windows=env
    seen=[]
    async def launch(app,cmd,report):
        assert cmd["desktop"]["op"]=="steps"
        seen.append(app)
        await asyncio.sleep(.02)
        assert len(seen)==2
        report("done","Итог "+str(app))
    monkeypatch.setattr(apps,"launch",launch)
    s.provider=FakeProvider(script=[model(row("window","1 | прочитай поле Итог"),
        row("window","2 | прочитай поле Итог"),row("notes","сравни",[1,2])),
        "отчёт",'{"fix":0}'])
    async def case():
        await s.command("покажи окна")
        await s.command("моя цель в приложениях — в окне 1 прочитай поле Итог, в окне 2 прочитай поле Итог, сравни в заметке")
        assert "Local title" in events[-1]["message"] and not seen
        assert "Local title" not in s.provider.calls[0]["messages"][1].content
        await s.command("подтверждаю")
        await s.goals.task
        assert events[-1]["state"]=="done",events
        assert json.loads(s.provider.calls[1]["messages"][1].content)["inputs"]=={"1":"Итог 1","2":"Итог 2"}
        await s.close(True)
    asyncio.run(case())


def test_launch_registered_selected_by_role(env,monkeypatch):
    s,apps,_,events,_=env
    pin={"path":"editor.exe","digest":"x"}
    monkeypatch.setattr(apps.autostart11,"registered",lambda:{"редактор":pin})
    s.provider=FakeProvider(script=[model(row("window","редактор | покажи элементы")),'{"fix":0}'])
    seen=[]
    async def launch(app,cmd,report):
        seen.append(cmd)
        report("done","Имя")
    monkeypatch.setattr(apps,"launch",launch)
    async def case():
        await s.command("агент, покажи элементы текстового редактора")
        assert "editor.exe" in events[-1]["message"] and not seen
        await s.command("подтверждаю")
        await s.goals.task
        assert seen[0]["autostart"]["pin"]==pin
        assert events[-1]["state"]=="done"
        await s.close(True)
    asyncio.run(case())


def test_stale(env):
    s,apps,w,events,windows=env
    s.provider=FakeProvider(script=model(row("window","1 | прочитай поле Имя")))
    async def case():
        await s.command("покажи окна")
        await s.command("/agent в окне 1 прочитай поле Имя")
        windows.clear()
        with pytest.raises(Clarify):
            await s.command("подтверждаю")
        assert not s.goals.active()
        await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("reason",["error","review","secret"])
def test_no_repeat_on_failure(env,monkeypatch,reason):
    s,apps,w,events,_=env
    s.provider=FakeProvider(script=[model(row("window","1 | заполни поле Город текст Омск")),
                                   '{"fix":1,"reason":"repeat"}'])
    calls=[]
    async def launch(app,cmd,report):
        calls.append(app)
        report("failed" if reason=="error" else "done","пароль" if reason=="secret" else "готово")
    monkeypatch.setattr(apps,"launch",launch)
    async def case():
        await s.command("покажи окна")
        await s.command("/agent в окне 1 заполни поле Город текст Омск")
        await s.command("подтверждаю")
        await s.goals.task
        assert len(calls)==1 and events[-1]["state"]=="failed"
        await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("task",["1 | нажми кнопку Да","1 | прочитай поле Пароль",
    "1 | заполни поле Город текст Пермь","2 | покажи элементы","unknown | выбери вкладку Итог",
    "1 | прочитай поле Город","1 | выбери вкладку Другая"])
def test_reject(env,task):
    _,apps,_,_,_=env
    data=json.loads(model(row("window",task)))
    with pytest.raises(Clarify):
        g.validate(data)
    with pytest.raises(Clarify):
        apps.bind(g.validate(data,native=True),{"1":{"target":{"pid":11}}},"в окне 1 заполни поле Город текст Омск")


def test_office_parallel(env,monkeypatch,tmp_path):
    s,apps,w,events,_=env
    seen=[]
    monkeypatch.setattr(apps,"ROOT",tmp_path)
    async def launch(app,cmd,report):
        spec=cmd["autostart"]
        assert spec["kind"]=="prepared"
        seen.append(app)
        await asyncio.sleep(.05)
        assert len(seen)==2
        name=app+"-"+"a"*32+(".xlsx" if app=="Excel" else ".docx")
        apps.write_office(tmp_path/name,spec["text"])
        report("done","Results/"+name)
    monkeypatch.setattr(apps,"launch",launch)
    class Provider:
        async def stream(self,messages,**kwargs):
            if messages[0].content==g.REVIEW:
                yield '{"fix":0}'
            elif "plan background" in messages[0].content:
                yield model(row("document","Word"),row("spreadsheet","Excel"))
            elif "array of 1-500" in messages[0].content:
                yield '[["A"],[1]]'
            else:
                yield "hello"
    s.provider=Provider()
    async def case():
        await s.command("моя цель в приложениях — подготовь Word и Excel")
        await s.command("подтверждаю")
        await s.goals.task
        assert events[-1]["state"]=="done",events
        assert set(seen)=={"Excel","Word"}
        assert not any("напрямую" in x.get("message","") for x in events if x.get("state")=="running")
        await s.close(True)
    asyncio.run(case())


def test_strict_fallback(env,tmp_path,monkeypatch):
    _,apps,w,_,_=env
    monkeypatch.setattr(apps,"libreoffice",lambda:"demo")
    async def fail(*args):
        raise OSError
    monkeypatch.setattr(apps,"convert",fail)
    monkeypatch.setattr(apps,"child",lambda *a:pytest.fail("unexpected visible launch"))
    st=w.Store(tmp_path)
    logs=[]
    asyncio.run(st.publish(1,"document","Hello",logs.append))
    assert apps.content(st.files[1])==["Hello"] and "напрямую" in logs[-1]


def test_slides(env,tmp_path):
    _,apps,w,_,_=env
    st=w.Store(tmp_path)
    asyncio.run(st.publish(1,"slides",'[["Май","Итоги"],["Июнь","Планы"]]',print))
    assert st.files[1].suffix==".pptx"
    st.check_file(1)
    with pytest.raises(Clarify):
        apps.slides('[["title"]]',tmp_path/"invalid.pptx")


@pytest.mark.skipif(not shutil.which("chromium"),reason="Linux Chromium required")
def test_real_pdf(env,tmp_path):
    _,apps,w,_,_=env
    st=w.Store(tmp_path)
    asyncio.run(st.publish(1,"pdf","Пример <test> & 42\nВторая строка",print))
    assert st.files[1].read_bytes().startswith(b"%PDF")
    st.check_file(1)


def test_reuse_matching_process(env,monkeypatch):
    s,apps,_,_,windows=env
    import psutil
    from types import SimpleNamespace
    pin={"path":str(Path("Demo1.exe").resolve()),"digest":"a"}
    monkeypatch.setattr(psutil,"Process",lambda pid:SimpleNamespace(exe=lambda:pin["path"]))
    monkeypatch.setattr(apps.autostart11,"pin",lambda p:pin)
    bindings={1:dict(pin=pin)}
    apps.resolve(bindings,s)
    assert bindings[1]["target"]["pid"]==1
    windows.append(desk.Target(20,1,1.0,"Demo1","Second"))
    with pytest.raises(Clarify):
        apps.resolve({1:dict(pin=pin)},s)


def test_no_negated_write(env):
    s,apps,_,_,_=env
    steps=g.validate({"steps":[row("window","1 | заполни поле Город текст Омск")]},native=True)
    with pytest.raises(Clarify):
        apps.bind(steps,{"1":{"target":{"pid":11}}},"в окне 1 не заполни поле Город текст Омск")
