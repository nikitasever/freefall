import asyncio
import json
from pathlib import Path
import shutil

import pytest

from freefall.isolated import Pool, calculate, check, plan
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


def job(app="notes", text="тест", after=None, query=""):
    return dict(app=app, text=text, after=after or [], query=query)


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import isolated_worker
    return isolated_worker


def test_six_running_cancellation_priority_and_dependencies():
    async def case():
        started, events = [], []
        gates = [asyncio.Event() for i in range(12)]
        async def execute(j, inputs):
            n = int(j["text"].split()[-1])
            started.append((n, inputs))
            await gates[n].wait()
            return str(n), "OK"
        pool = Pool(execute, lambda _, **kw: events.append(kw))
        pool.submit([job(text=str(i)) for i in range(1, 8)] + [
                    job(text="10", after=[1]), job(text="9", after=[2])])
        pool.submit([job(text="срочно 8")])
        await asyncio.sleep(.02)
        assert [x[0] for x in started] == list(range(1, 7))
        pool.cancel(1)
        await asyncio.sleep(.02)
        assert started[-1][0] == 8
        assert any(e["number"] == 8 and e["state"] == "cancelled" for e in events)
        for g in gates:
            g.set()
        await asyncio.sleep(.05)
        assert (9, ["2"]) in started and not pool.entries
    asyncio.run(case())


def test_error_blocks_only_dependents():
    async def case():
        async def execute(j, inputs):
            if j["text"] == "bad":
                raise ValueError()
            return "ok", "OK"
        events = {}
        def emit(_, **kw):
            events[kw["number"]] = kw["state"]
        pool = Pool(execute, emit)
        pool.submit([job(text="bad"), job(after=[1]), job(after=[2]), job()])
        await asyncio.sleep(.03)
        assert events == {1:"failed", 2:"cancelled", 3:"cancelled", 4:"done"}
    asyncio.run(case())


@pytest.mark.parametrize("bad", [job("powershell"), job(after=[1]), job(after=[True]),
    job("browser", "запиши чай", query="чай"), job("browser", "найди чай", query="кофе"),
    job("edge", "найди в Chrome чай", query="чай"), job("browser", "найди пароль", query="пароль")])
def test_reject_bad_routes(bad):
    with pytest.raises(Clarify):
        check([bad])


def test_plan_provenance():
    jobs = [job("browser", "Найди чай", query="чай"), job("spreadsheet", "составь таблицу", [1])]
    raw = json.dumps(dict(jobs=jobs))
    assert asyncio.run(plan(FakeProvider(script=raw), "Найди чай, затем составь таблицу")) == jobs
    with pytest.raises(Clarify):
        asyncio.run(plan(FakeProvider(script=raw), "Найди чай, затем составь таблицу и отправь"))


def test_calculate():
    assert calculate("Посчитай 125 умножить на 37").endswith("4625")
    for expr in ("1/0", "2**100", "open('test')", "2 плюс 3 процента"):
        with pytest.raises(Clarify):
            calculate(expr)


def test_native_command(worker, tmp_path):
    exe = tmp_path / "Microsoft Office/root/Office16/EXCEL.EXE"
    exe.parent.mkdir(parents=True)
    exe.touch()
    output = tmp_path / "my file.xlsx"
    assert worker.native_command(output, {"ProgramFiles":str(tmp_path)}) == [str(exe), "/x", str(output)]
    assert worker.native_command(tmp_path / "test.exe", {}) is None


def test_real_files(worker, tmp_path):
    pytest.importorskip("docx")
    pytest.importorskip("openpyxl")
    from docx import Document
    from openpyxl import load_workbook
    async def case():
        await asyncio.gather(*(worker.execute(FakeProvider(script=s), job(a), [], tmp_path)
            for a,s in [("notes","Заметка"), ("document","# Тест\nПривет"), ("spreadsheet",'[["Имя","Число"],["=1+1",42]]')]))
    asyncio.run(case())
    assert next(tmp_path.glob("*.txt")).read_text("utf-8-sig") == "Заметка"
    assert Document(next(tmp_path.glob("*.docx"))).paragraphs[-1].text == "Привет"
    sheet = load_workbook(next(tmp_path.glob("*.xlsx"))).active
    assert sheet["A2"].data_type == "s" and sheet["B2"].value == 42


@pytest.mark.skipif(not shutil.which("chromium"), reason="no system chromium")
def test_sandbox_browser_offline(worker, monkeypatch):
    pytest.importorskip("playwright")
    html = '<div class="result"><a class="result__a" href="https://example.org/">Example</a></div>'
    from playwright.async_api import BrowserType, Route
    launch = BrowserType.launch
    async def local_launch(self, **opts):
        assert opts["headless"] and opts["chromium_sandbox"]
        opts.pop("channel")
        return await launch(self, executable_path=shutil.which("chromium"), **opts)
    async def fixture_response(self):
        assert self.request.url == "https://html.duckduckgo.com/html/?q=example"
        await self.fulfill(status=200, content_type="text/html", body=html)
    monkeypatch.setattr(BrowserType, "launch", local_launch)
    monkeypatch.setattr(Route, "continue_", fixture_response)
    result = asyncio.run(worker.search("browser", "example"))
    assert "Example" in result and "https://example.org/" in result


def test_voice_cancel(worker, capsys):
    import voice_auto
    asyncio.run(voice_auto.route(dict(privatePool=True, text="отмени задачу номер три"), None, None))
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == dict(type="cancel", number=3)
