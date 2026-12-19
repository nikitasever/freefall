import asyncio
import json
import sys
import subprocess
from pathlib import Path
import os

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def u(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import unified_worker
    return unified_worker


@pytest.mark.parametrize("text,app,op", [
    ("запиши в ячейку B2 в Excel 42", "Excel", ("cell", "B2", "42")),
    ("Excel B2 текст 42", "Excel", ("cell", "B2", "42")),
    ("добавь в Word текст Добрый день", "Word", ("append", None, "Добрый день")),
    ("впиши заголовок слайда 2 в PowerPoint План", "PowerPoint", ("title", 2, "План")),
])
def test_literal(u, text, app, op):
    from freefall.direct import parse
    assert parse(u.office_command(text)) == {app:[op]}


@pytest.mark.parametrize("text", ["PowerPoint 1: Сделай диаграмму столбчатой",
    "Excel B2: 42", "Word текст x; PowerPoint 1: foo", "добавь в Word текст X; Excel B2: 42"])
def test_ambiguous(u, text):
    with pytest.raises(u.Clarify):
        u.office_command(text)


def test_merge_voice_and_text(u, monkeypatch):
    import voice_auto
    events = []
    monkeypatch.setattr(voice_auto, "emit", lambda k, **kw: events.append((k, kw)))
    class Speech:
        async def transcribe(self, *args):
            return "Лучше в евро"
    async def run():
        opts = dict(unified=True, privatePool=True, type="text", text="Создай таблицу")
        await voice_auto.run(opts)
        await voice_auto.route(opts, None, Speech(), (b"x",16000))
        await voice_auto.run(dict(opts,text="стоп"))
    asyncio.run(run())
    assert [kw["text"] for k,kw in events if k=="unified"] == ["Создай таблицу","Лучше в евро"]
    assert events[-1][0] == "stop"


def test_revise_restore_cancel(u, tmp_path):
    async def run():
        async def hold(*a, **k):
            assert k.get("open_apps") is False
            await asyncio.Event().wait()
        def create():
            return u.Session(None, u.Journal(tmp_path,"fake:demo",tmp_path), lambda *a, **k:None, hold)
        s = create()
        def job(app):
            return dict(app=app, text="Бюджет", query="", after=[])
        s.files.submit([job("spreadsheet"), job("document")])
        await asyncio.sleep(.01)
        with pytest.raises(u.Clarify):
            await s.command("Лучше в евро")
        await s.command("Измени таблицу на валюту евро")
        await asyncio.sleep(.02)
        assert "евро" in s.files.entries[1].job["text"]
        assert s.files.entries[2].job["text"] == "Бюджет"
        s.accept("Останови документ")
        await asyncio.sleep(.01)
        await s.close(False)
        s = create()
        await s.command("/restore")
        assert list(s.files.entries) == [1]
        assert "евро" in s.files.entries[1].job["text"]
        await s.command("Лучше в рублях")
        await asyncio.sleep(.02)
        assert "рублях" in s.files.entries[1].job["text"]
        await s.close(True)
        assert not s.journal.path.exists()
    asyncio.run(run())


def test_parallel_and_interrupt(u, tmp_path, monkeypatch):
    async def run():
        started = asyncio.Event()
        async def slow(*args):
            started.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(u, "plan", slow)
        silent = lambda *a, **k:None
        office = u.DirectPool(slow, silent)
        s = u.Session(None, u.Journal(tmp_path,"test",tmp_path), silent, office=office)
        await s.command("Word текст Ок; Excel B2 текст 42")
        assert set(office.active) == {"Excel","Word"}
        await asyncio.sleep(.01)
        started.clear()
        worker = asyncio.create_task(s.consume())
        s.accept("Создай отчёт")
        await asyncio.wait_for(started.wait(),1)
        s.accept("отмени задачу 10001")
        await asyncio.sleep(.01)
        assert set(office.active) == {"Excel"}
        worker.cancel()
        await asyncio.gather(worker,return_exceptions=True)
        await s.close(True)
    asyncio.run(run())


def test_process(tmp_path):
    import shutil
    folder = tmp_path / "scripts"
    shutil.copytree(ROOT/"scripts",folder,ignore=shutil.ignore_patterns("__pycache__"))
    proc = subprocess.Popen([sys.executable,"-X","utf8",str(folder/"unified_worker.py")],
        env=dict(os.environ,PYTHONPATH=str(ROOT/"src"), LOCALAPPDATA=str(tmp_path)),
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding="utf-8")
    try:
        proc.stdin.write(json.dumps(dict(type="unified",provider="fake:demo",text="посчитай 21*2"))+"\n")
        proc.stdin.flush()
        for _ in range(3):
            data = json.loads(proc.stdout.readline())
            assert data["type"]=="progress", data
        assert data["state"]=="done" and "42" in data["message"]
        proc.communicate('{"type":"stop"}\n',timeout=6)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_new_version_is_independent_and_recoverable(u,tmp_path):
    async def run():
        events = []
        calls = []
        async def generate(provider, job, context, **options):
            calls.append((job,context,options["output_id"]))
            if context:
                await asyncio.Event().wait()
            return "Проверенный исходный текст", "done"
        def create():
            return u.Session(None,u.Journal(tmp_path,"test",tmp_path),lambda kind,**kw:events.append(kw),generate)
        session = create()
        session.files.submit([dict(app="document",text="Отчёт",after=[],query="")])
        await asyncio.sleep(.02)
        await session.command("Новая версия задачи 1, сократи вдвое")
        session.accept("Что сейчас делаешь?")
        assert "#2 document" in events[-1]["message"]
        await asyncio.sleep(.02)
        await session.close(False)
        s = create()
        await s.command("/restore")
        await asyncio.sleep(.02)
        assert calls[0][2] != calls[1][2] == calls[2][2]
        assert calls[2][1] == ["Проверенный исходный текст"]
        assert "сократи" in calls[2][0]["text"]
        await s.close(True)
    asyncio.run(run())


@pytest.mark.parametrize("text",["Открои мне YouTube.", "Полистай ленту"])
def test_drive_hint(u,text):
    with pytest.raises(u.Clarify, match="Управление"):
        asyncio.run(u.Session.command(None,text))
