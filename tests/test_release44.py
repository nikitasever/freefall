from types import SimpleNamespace as NS
from pathlib import Path
import pytest,zipfile
from docx import Document
from openpyxl import Workbook,load_workbook
from pptx import Presentation
from freefall import office44 as o, resume42 as j, restart43 as svc
from freefall.voice_auto import Clarify

@pytest.fixture(autouse=True)
def env(tmp_path,monkeypatch):
    monkeypatch.setattr(j,"BASE",tmp_path/"queue")
    j.BASE.mkdir()
    svc.marker().write_text("a"*32)
    (j.BASE/"office44.enabled").touch()

class Crash(BaseException):pass
def prepare(tmp_path,ext):
    p=tmp_path/("my document"+ext)
    if ext==".docx":
        Document().save(p)
        tasks="Word: One; Word: Two"
    elif ext==".xlsx":
        Workbook().save(p)
        tasks="Excel B2: One; Excel B3: Two"
    else:
        d=Presentation()
        for i in range(2):d.slides.add_slide(d.slide_layouts[0])
        d.save(p)
        tasks="PowerPoint 1: One; PowerPoint 2: Two"
    return p,tasks

def edit(app,p,cmd,guard):
    assert guard()
    if app=="Word":
        d=Document(p)
        d.add_paragraph(cmd[2])
    elif app=="Excel":
        d=load_workbook(p)
        d.active[cmd[1]]=cmd[2]
    else:
        d=Presentation(p)
        d.slides[cmd[1]-1].shapes.title.text=cmd[2]
    d.save(p)

def submit(p,tasks):
    events=[]
    s=NS(notify=lambda *a,**kw:events.append(kw["message"]))
    assert j.command(s,f'Офис в фоне "{p}" {tasks}')
    return s,events[-1].split()[-1]

@pytest.mark.parametrize("ext",[".docx",".xlsx",".pptx"])
def test_restart(tmp_path,ext):
    p,tasks=prepare(tmp_path,ext)
    original=p.read_bytes()
    s,key=submit(p,tasks)
    def interrupted(*a):
        edit(*a)
        if a[2][2]=="Two":raise Crash()
    with pytest.raises(Crash):o.execute(key,interrupted)
    assert o.read(key)["index"]==1
    calls=[]
    def again(*a):
        calls.append(a[2][2])
        edit(*a)
    o.execute(key,again)
    o.execute(key,again)
    assert calls==["Two"]
    d=o.read(key)
    assert d["state"]=="done"
    dest=o.output(d)
    if ext==".docx":values=[x.text for x in Document(dest).paragraphs]
    if ext==".xlsx":values=[load_workbook(dest).active[k].value for k in ("B2","B3")]
    if ext==".pptx":values=[s.shapes.title.text for s in Presentation(dest).slides]
    assert values==["One","Two"] and original==p.read_bytes()
    assert j.command(s,"Задачи Office")

def test_cancel(tmp_path):
    p,t=prepare(tmp_path,".docx")
    s,k=submit(p,t)
    j.command(s,"останови office "+k)
    o.execute(k,edit)
    assert o.read(k)["index"]==0
    j.command(s,"продолжи office "+k)
    o.execute(k,edit)
    assert o.read(k)["state"]=="done"

def test_changed(tmp_path):
    p,t=prepare(tmp_path,".xlsx")
    s,k=submit(p,t)
    p.write_bytes(b"changed")
    o.execute(k,lambda *a:pytest.fail())
    assert o.read(k)["state"]=="paused"

def test_external(tmp_path):
    p,t=prepare(tmp_path,".xlsx")
    with zipfile.ZipFile(p,"a") as z:
        z.writestr("other.rels",'<Relationships><Relationship TargetMode="External"/></Relationships>')
    with pytest.raises(Clarify):submit(p,t)

def test_live(tmp_path,monkeypatch):
    p,t=prepare(tmp_path,".docx")
    d=o.track("Word",NS(FullName=str(p),Saved=True,ReadOnly=False),o.direct.parse(t)["Word"],lambda *a:None)
    assert not o.ready(d)
    monkeypatch.setattr(o,"boot",lambda:d["boot"]+20)
    assert o.ready(d)
    o.execute(d["key"],edit)
    assert o.read(d["key"])["state"]=="done"

def test_disable(tmp_path):
    p,t=prepare(tmp_path,".docx")
    s,k=submit(p,t)
    svc.marker().unlink()
    o.execute(k,lambda *a:pytest.fail())
    assert o.read(k)["state"]=="ready"

def test_no_input():
    import ast
    tree=ast.parse(Path(o.__file__).read_text("utf8"))
    forbidden={"SetCursorPos","SendInput","mouse_event","keybd_event","SetFocus","SetForegroundWindow","AttachThreadInput","SetActiveWindow","Activate","Select"}
    assert not any(isinstance(n,ast.Attribute) and n.attr in forbidden for n in ast.walk(tree))

@pytest.mark.parametrize("ext",[".docx",".xlsx",".pptx"])
def test_silent_failure(tmp_path,ext):
    p,t=prepare(tmp_path,ext)
    s,k=submit(p,t)
    o.execute(k,lambda *a:None)
    assert o.read(k)["state"]=="paused" and o.read(k)["index"]==0
    assert not o.output(o.read(k)).exists()

def test_office_busy(tmp_path,monkeypatch):
    import asyncio
    p,t=prepare(tmp_path,".docx")
    s,k=submit(p,t)
    monkeypatch.setattr(o,"busy",lambda app:True)
    monkeypatch.setattr(asyncio,"create_subprocess_exec",lambda *a,**kw:pytest.fail())
    async def end(seconds):svc.marker().unlink()
    monkeypatch.setattr(asyncio,"sleep",end)
    asyncio.run(o.supervise(svc.generation()))
    assert o.read(k)["index"]==0

@pytest.mark.parametrize("ext,collection", [(".docx","Documents"),(".xlsx","Workbooks"),(".pptx","Presentations")])
def test_hidden_office(tmp_path,monkeypatch,ext,collection):
    import sys
    path,t=prepare(tmp_path,ext)
    app=o.APPS[ext][0]
    calls=[]
    docs=NS(Count=0)
    server=NS(Visible=False,Quit=lambda:calls.append("quit"))
    setattr(server,collection,docs)
    def close(*a):
        calls.append("close")
        docs.Count=0
    def load(name,**kw):
        assert name==str(path) and server.AutomationSecurity==3 and not server.Visible
        if app=="Word":assert kw["Visible"] is False
        if app=="PowerPoint":assert kw["WithWindow"]==0
        if app=="Excel":assert kw["UpdateLinks"]==0 and not server.EnableEvents
        docs.Count=1
        calls.append("open")
        return NS(FullName=name,Save=lambda:calls.append("save"),Close=close,Saved=True)
    docs.Open=load
    client=NS(DispatchEx=lambda n:server)
    monkeypatch.setitem(sys.modules,"win32com",NS(client=client))
    monkeypatch.setitem(sys.modules,"win32com.client",client)
    monkeypatch.setitem(sys.modules,"pythoncom",NS(CoInitialize=lambda:None,CoUninitialize=lambda:None))
    monkeypatch.setattr(o,"busy",lambda a:False)
    monkeypatch.setattr(o.direct,"update",lambda a,d,c,guard:guard())
    o.edit(app,path,None,lambda:True)
    assert calls==["open","save","close","quit"]
