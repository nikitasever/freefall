import os,sys,subprocess,asyncio,json,shutil
from types import SimpleNamespace as NS
from pathlib import Path
import pytest
from freefall import agents39 as a, design39 as d, report38
from freefall.voice_auto import Clarify
from test_tasks26 import make

def repo(tmp_path,monkeypatch):
    folder=tmp_path/"repo"
    folder.mkdir()
    def git(*args):
        subprocess.run(["git","-C",str(folder),*args],check=True)
    git("init","-q")
    (folder/"test_math.py").write_text("import unittest\nclass Test(unittest.TestCase):\n def test_sum(self): self.assertEqual(2+2,4)\n")
    git("add",".")
    git("-c","user.name=Test","-c","user.email=test@example.com","commit","-qm","init")
    config=tmp_path/"cfg.json"
    cfg=dict(repo=str(folder),python=sys.executable)
    for client in ("codex","claude"):
        path=tmp_path/client
        path.write_text("""#!/usr/bin/env python3
import sys,time,json
from pathlib import Path
goal=sys.stdin.read()
print(json.dumps({"type":"start"}),flush=True)
time.sleep(.12)
Path("app.py").write_text("broken !" if "invalid" in goal else "print(1)")
if "failtest" in goal: Path("test_math.py").write_text("raise ValueError()")
if "exec" in sys.argv: print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"done"}}))
else:print(json.dumps({"type":"result","result":"ok"}))
""")
        path.chmod(0o700)
        cfg[client]=str(path)
    config.write_text(json.dumps(cfg))
    monkeypatch.setattr(a,"CONFIG",config)
    return folder

@pytest.mark.skipif(os.name=="nt" or not shutil.which("git"),reason="POSIX CLI fixture")
def test_parallel(tmp_path,monkeypatch,make):
    folder=repo(tmp_path,monkeypatch)
    async def case():
        session=make()
        events=[]
        session.office.notify=lambda *args,**data:events.append(data)
        real=a.execute
        async def run(spec,report):return await real(spec,report,tmp_path/"output")
        monkeypatch.setattr(a,"execute",run)
        await session.command("Запусти агентов проверь тесты параллельно добавь модуль")
        assert not session.office.active
        await session.command("Подтверждаю")
        workers=[t for _,t in session.office.active.values()]
        assert len(workers)==2
        assert all(await asyncio.gather(*workers)),events
        assert len(list(tmp_path.glob("output/*/project/app.py")))==2
        assert not (folder/"app.py").exists()
        assert len(list(tmp_path.glob("output/*/tests.txt")))==2
        assert any("событий" in e.get("message","") for e in events)
        await session.close(True)
    asyncio.run(case())

@pytest.mark.parametrize("goal",["invalid","failtest"])
@pytest.mark.skipif(os.name=="nt" or not shutil.which("git"),reason="POSIX CLI fixture")
def test_failure(tmp_path,monkeypatch,goal):
    repo(tmp_path,monkeypatch)
    rows=[]
    assert not asyncio.run(a.execute(dict(cfg=a.profile(),client="codex",goal=goal),lambda *m:rows.append(m),tmp_path))
    assert rows[-1][0]=="failed"

def test_theme(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    s=NS(dialog=NS(say=lambda _:None))
    assert d.handle(s,"Тема документов студийная")
    assert d.theme()=="студийная"
    assert d.theme("Дипломная работа")=="академическая"
    assert report38.document("# Отчёт","академическая").styles["Normal"].font.size.pt==14
    assert len({d.image(k,d.theme()) for k in ("Школа","Сад","Финансы")})==3

def test_chart(tmp_path):
    import isolated_worker as w
    from openpyxl import load_workbook
    path=tmp_path/"book.xlsx"
    w.write_office(path,json.dumps([["Month","Revenue"],["A",30],["B",50],["C",60]]))
    assert len(load_workbook(path).active._charts)==1
