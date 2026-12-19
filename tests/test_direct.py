import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS
import sys

import pytest

from freefall.direct import parse, update, office
from freefall.voice_auto import Clarify

SAMPLE = "Word: Привет; Excel B2: 42; PowerPoint 1: План"


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import direct_worker
    return direct_worker


@pytest.mark.parametrize("text", ["Excel A1: =SUM(B2)", "Excel A2: +1", "Excel A1:A2: foo",
    "Excel XFE1: text","Excel A1048577: text", "Word: aaa; click button", "Word:", "PowerPoint 0: a",
    "PowerPoint 1: a; Excel A2: @note", "Word: foo; " * 13, "Excel: data"])
def test_parse_rejects_entire_bad_batch(text):
    with pytest.raises(Clarify):
        parse(text)


def test_router_direct_offline(worker, monkeypatch, capsys):
    import voice_auto
    monkeypatch.setattr(voice_auto, "get_provider", lambda *_: pytest.fail("No LLM"))
    for text, kind in [(SAMPLE, "direct"), ("Отмени задачу номер три", "cancel"),
                        ("стоп","stop"), ("/restore","error")]:
        asyncio.run(voice_auto.run(dict(type="text", direct=True, privatePool=True, text=text)))
        assert json.loads(capsys.readouterr().out.splitlines()[-1])["type"] == kind
    assert parse("Ворд текст Да параллельно Эксель A1 текст 12")["Excel"][0] == ("cell","A1","12")


def test_concurrent_lanes_and_cancel(worker):
    async def case():
        started = set()
        ready = asyncio.Event()
        unblock = asyncio.Event()
        events = []
        async def execute(app, commands, report):
            started.add(app)
            if len(started)==3:
                ready.set()
            await unblock.wait()
            report("done",app)
        pool = worker.DirectPool(execute, lambda kind, **kw: events.append(kw))
        pool.submit(SAMPLE)
        await asyncio.wait_for(ready.wait(), 2)
        assert len(pool.active)==3
        pool.submit("Word: second")
        assert pool.seq==3
        pool.cancel(2)
        await asyncio.gather(pool.active["Excel"][1], return_exceptions=True)
        assert set(pool.active)=={"Word","PowerPoint"}
        unblock.set()
        await asyncio.gather(*(t for n,t in pool.active.values()))
        assert not pool.active
        assert {e["app"] for e in events if e.get("state")=="done"}=={"Word","PowerPoint"}
        assert [e["app"] for e in events if e.get("state")=="cancelled"]==["Excel"]
    asyncio.run(case())


class Document:
    ReadOnly=False
    ProtectionType=-1
    text="Old"
    @property
    def Content(self):
        return NS(End=len(self.text)+1)
    def Range(self, start, end):
        def append(value):
            assert start==end==len(self.text)
            self.text+=value
        return NS(InsertAfter=append,Text=self.text[start:end])


def fixtures():
    word = Document()
    cell = NS(Value2=None, MergeCells=False, HasFormula=False)
    sheet = NS(Visible=-1,ProtectContents=False,Range=lambda address:cell)
    excel = NS(ReadOnly=False,Worksheets=NS(Item=lambda i:sheet))
    title = NS(Text="")
    slide = NS(Shapes=NS(HasTitle=True,Title=NS(TextFrame=NS(TextRange=title))))
    ppt = NS(ReadOnly=False,Slides=NS(Count=1,Item=lambda i:slide))
    return dict(Word=word,Excel=excel,PowerPoint=ppt),cell,title


def test_updates_no_overwrite():
    docs,cell,title = fixtures()
    for app,commands in parse(SAMPLE).items():
        update(app,docs[app],commands[0],lambda **kwargs:None)
    assert docs["Word"].text=="Old\rПривет" and cell.Value2==42 and title.Text=="План"
    for app in ("Excel","PowerPoint"):
        with pytest.raises(Clarify):
            update(app,docs[app],parse(SAMPLE)[app][0],lambda **kwargs:None)


def test_user_takeover_before_commit():
    docs,cell,title = fixtures()
    def refuse(after=False):
        if after:
            raise Clarify("changed")
    for app,commands in parse(SAMPLE).items():
        with pytest.raises(Clarify):
            update(app,docs[app],commands[0],refuse)
    assert docs["Word"].text=="Old" and cell.Value2 is None and not title.Text


def test_office_busy_foreground_and_binding(monkeypatch):
    import time
    doc=Document()
    doc._oleobj_=object()
    server = NS(Documents=NS(Count=1,Item=lambda i:doc),
                Windows=NS(Count=1, Item=lambda i:NS(Hwnd=123)),Visible=True)
    front = [123]
    def switch(delay):
        front[0] = 456
    monkeypatch.setattr(time,"sleep",switch)
    proc=NS(pid=123,name=lambda:"WINWORD.EXE",is_running=lambda:True,username=lambda:"u",
            info=dict(name="WINWORD.EXE",username="u"))
    modules = dict(pythoncom=NS(CoInitialize=lambda:None,CoUninitialize=lambda:None),
        win32gui=NS(GetForegroundWindow=lambda:front[0],IsWindow=lambda h:True,IsWindowEnabled=lambda h:True),
        win32process=NS(GetWindowThreadProcessId=lambda h:(0,h)),
        psutil=NS(Process=lambda pid:proc,process_iter=lambda args:[proc]))
    modules["win32com.client"]=NS(GetActiveObject=lambda app:server)
    modules["win32com"]=NS(client=modules["win32com.client"])
    for mod,obj in modules.items():
        monkeypatch.setitem(sys.modules,mod,obj)
    events=[]
    office("Word", parse(SAMPLE)["Word"], lambda state,msg:events.append(state))
    assert "waiting" in events and doc.text=="Old\rПривет"
    server.Documents.Count=2
    with pytest.raises(Clarify):
        office("Word",parse(SAMPLE)["Word"],lambda *a:None)
    assert doc.text=="Old\rПривет"


def test_three_independent_os_processes(worker, tmp_path, monkeypatch):
    # Every child waits for the others. A serialized worker would time out.
    script = tmp_path / "fake_office.py"
    script.write_text("""
import json, os, sys, time
from pathlib import Path
request = json.loads(sys.stdin.readline())
base = Path(__file__).parent
(base / (request['app']+'.ready')).write_text(str(os.getpid()))
while len(list(base.glob('*.ready'))) < 3:
    time.sleep(.01)
if request['app']=='Word':
    time.sleep(20)
print(json.dumps(dict(state='done',message='ok')),flush=True)
""")
    monkeypatch.setattr(worker, "__file__", str(script))
    async def case():
        pool = worker.DirectPool(notify=lambda *a,**k:None)
        pool.submit(SAMPLE)
        try:
            others = [pool.active[name][1] for name in ("Excel","PowerPoint")]
            await asyncio.wait_for(asyncio.gather(*others), 8)
            assert list(pool.active) == ["Word"]
            assert len({f.read_text() for f in tmp_path.glob("*.ready")}) == 3
        finally:
            await pool.close()
        assert not pool.active
    asyncio.run(case())
