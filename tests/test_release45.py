from types import SimpleNamespace as NS
from pathlib import Path
import pytest,asyncio
from PIL import Image
from freefall import studio45 as s, resume42 as j
from freefall.voice_auto import Clarify

@pytest.fixture(autouse=True)
def config(monkeypatch,tmp_path):
    monkeypatch.setattr(j,"BASE",tmp_path/"queue")
    j.BASE.mkdir()
    s.service.marker().write_text("a"*32)

def scene(tmp_path):
    p=tmp_path/"scene.blend"
    p.write_bytes(b"fixture")
    return p

def png(kind,item,out,connected):
    assert connected()
    dest=out/"export.png"
    Image.new("RGB",(4,3),"green").save(dest)
    return [dest]

class Crash(BaseException):pass

@pytest.mark.parametrize("kind",["blender","photoshop","chrome","edge","libreoffice"])
def test_resume(kind,tmp_path):
    if kind in s.WEB:args="https://example.org one; https://example.org two"
    elif kind=="blender":args=f'"{scene(tmp_path)}" кадры 1-2'
    else:
        p=tmp_path/("image.psd" if kind=="photoshop" else "note.docx")
        p.touch()
        args=f'"{p}"; "{p}"'
    events=[]
    session=NS(notify=lambda *a,**kw:events.append(kw["message"]))
    assert j.command(session,f"Студия {kind} {args}")
    key=events[-1].split()[-1]
    calls=[]
    def interrupt(*args):
        calls.append(1)
        if len(calls)>1:raise Crash()
        return png(*args)
    with pytest.raises(Crash):s.execute(key,interrupt)
    assert len(s.read(key)["done"])==1
    def again(*args):
        calls.append(2)
        return png(*args)
    s.execute(key,again)
    s.execute(key,again)
    assert calls==[1,1,2]
    assert s.read(key)["state"]=="done"
    assert j.command(session,"задачи студии") and key in events[-1]

def test_commit_crash(monkeypatch,tmp_path):
    k=s.enqueue("blender",f'"{scene(tmp_path)}"')
    save=s.save
    def crash(d):
        if d["done"]:raise Crash()
        save(d)
    monkeypatch.setattr(s,"save",crash)
    with pytest.raises(Crash):s.execute(k,png)
    monkeypatch.setattr(s,"save",save)
    s.execute(k,lambda *a:pytest.fail())
    assert s.read(k)["state"]=="done"

def test_changed(tmp_path):
    p=scene(tmp_path)
    k=s.enqueue("blender",f'"{p}"')
    p.write_bytes(b"other")
    s.execute(k)
    assert s.read(k)["state"]=="paused"

@pytest.mark.parametrize("args",["http://example.org a","https://example.org?q=x text","file:///tmp/x a","https://example.org","https://user@example.org a"])
def test_urls(args):
    with pytest.raises(Clarify):s.enqueue("edge",args)

def test_cancel(tmp_path):
    k=s.enqueue("blender",f'"{scene(tmp_path)}"')
    ui=NS(notify=lambda *a,**kw:None)
    assert j.command(ui,"останови студию "+k)
    s.execute(k,lambda *a:pytest.fail())
    assert not s.read(k)["done"]
    assert j.command(ui,"продолжи студию "+k)
    s.execute(k,png)
    assert s.read(k)["state"]=="done"

def test_ps_busy(monkeypatch,tmp_path):
    p=tmp_path/"photo.psd"
    p.touch()
    k=s.enqueue("photoshop",f'"{p}"')
    monkeypatch.setattr(s,"photoshop_busy",lambda:True)
    monkeypatch.setattr(asyncio,"create_subprocess_exec",lambda *a,**k:pytest.fail())
    async def end(seconds):s.service.marker().unlink()
    monkeypatch.setattr(asyncio,"sleep",end)
    asyncio.run(s.supervise(s.service.generation()))
    assert not s.read(k)["done"]

def test_no_input(tmp_path):
    script=s.jsx(tmp_path/"рисунок.psd",tmp_path/"result.png","fixed")
    assert 'FREEFALL_JOB45' in script and 'DONOTSAVECHANGES' in script and script.isascii()
    src=Path(s.__file__).read_text("utf8")
    assert "startup.lpDesktop=name" in src and "CreateProcess" in src
    assert not any(name in src for name in ("SwitchDesktop","SetFocus","SetForegroundWindow","SendInput","SetCursorPos"))

def test_empty_result(tmp_path):
    k=s.enqueue("blender",f'"{scene(tmp_path)}"')
    s.execute(k,lambda *a:[])
    assert s.read(k)["state"]=="paused" and not s.read(k)["done"]
