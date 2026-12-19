import asyncio,json,shutil,sys
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from freefall import build47 as b,pipeline40 as p
from freefall.voice_auto import Clarify

@pytest.mark.parametrize("goal,expected",[("сайт","javascript"),("сайт на React","react"),("Калькулятор TypeScript","typescript"),("консоль на C#","dotnet"),("десктопное приложение .NET","winforms"),("бюджет на Python","python")])
def test_kind(goal,expected):
    assert b.profile(goal)==expected
    assert b.contract(expected,goal)

def test_confirm(monkeypatch):
    cfg=dict(codex="fixture",repo="repo",commit="12345")
    monkeypatch.setattr(p.a,"profile",lambda:cfg)
    msgs=[]
    calls=[]
    s=NS(dialog=NS(draft=None,say=msgs.append),office=NS(dispatch_group=calls.append))
    assert p.handle(s,"Создай сайт на React")
    assert not calls and "react" in msgs[-1]
    assert p.handle(s,"подтверждаю") and calls[0]["Freefall40"]["pipeline40"]["goal"]=="сайт на React"
    with pytest.raises(Clarify):p.handle(s,"собери сайт на React в EXE")

@pytest.mark.parametrize("name",["test_ui.json","TestApp.cs","test_run.py"])
def test_locked(name):
    with pytest.raises(Clarify):p.changes({name:"v1"},{name:"v2"},True)

def test_steps(tmp_path):
    path=tmp_path/"test_ui.json"
    for steps in [[],[{},{}],[dict(selector="h1",expect="A")]*2,[dict(selector="a",click=True),dict(selector="p",expect="")]]:
        path.write_text(json.dumps(steps))
        with pytest.raises(Clarify):b.checks(path)
    path.write_text(json.dumps([dict(selector="button",click=True),dict(selector="h1",expect="It works")]))
    assert len(b.checks(path))==2

def test_pinned():
    lock=json.loads((b.TOOLS/"package-lock.json").read_text())
    for name,row in lock["packages"].items():
        if name:
            assert row["resolved"].startswith("https://registry.npmjs.org/")
            assert row["integrity"].startswith("sha512-")

def test_python_env(tmp_path):
    src=tmp_path/"src";src.mkdir()
    cfg={"python":sys.executable}
    (src/"requirements47.txt").write_text("--extra-index-url")
    with pytest.raises(Clarify,match="зависимость"):asyncio.run(b.python_env(cfg,src,tmp_path,False))

def test_empty(tmp_path):
    from PIL import Image
    path=tmp_path/"empty.png"
    Image.new("RGB",(300,300),"white").save(path)
    with pytest.raises(Clarify):b.verify_image(path)

def test_app_types():
    assert b.validates("react",["main.tsx","test_ui.json","style.css"])
    assert not b.validates("typescript",["main.tsx","test_ui.json","style.css"])
    assert b.validates("dotnet",["TestApp.cs","Program.cs"])
    assert not b.validates("python",["test_a.py"])

def test_cli_build_script(tmp_path,monkeypatch):
    monkeypatch.setattr(shutil,"which",lambda tool:"fixture")
    async def command(args,cwd,timeout):
        text=(cwd/"setup.nsi").read_text()
        assert "RequestExecutionLevel user" in text
        assert 'File /r "app' in text
        assert "App-abcdef123456" in text
    monkeypatch.setattr(b.agents,"process",command)
    with pytest.raises(Clarify,match="EXE"):
        asyncio.run(b.installer(tmp_path,tmp_path/"app-abcdef123456"))
