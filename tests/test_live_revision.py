import asyncio
from functools import wraps
import json
from pathlib import Path

import pytest

from freefall.isolated import Pool
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


def run_async(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 5))
    return run


def job(text, app="notes", after=()):
    return dict(text=text, app=app, after=list(after), query="")


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import voice_auto
    return voice_auto


@run_async
async def test_live_stop_preempts_plan(bridge, monkeypatch, capsys):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def capture(queue):
        queue.put_nowait((b"a", 16000))
        await started.wait()
        queue.put_nowait((b"b", 16000))
        await asyncio.Event().wait()

    class STT:
        async def transcribe(self, clip, rate):
            return "запиши чай" if clip == b"a" else "Стоп!"

    class Slow:
        async def stream(self, *args, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
            yield ""

    monkeypatch.setattr(bridge, "capture", capture)
    monkeypatch.setattr(bridge, "get_provider", lambda *_: Slow())
    monkeypatch.setattr(bridge, "make_stt", lambda *_: STT())
    await asyncio.wait_for(bridge.run(dict(type="live", privatePool=True, provider="", stt="")), 2)
    assert cancelled.is_set()
    assert [json.loads(x)["type"] for x in capsys.readouterr().out.splitlines()] == ["listening", "heard", "stop"]


@run_async
async def test_controls(bridge, capsys):
    jobs = [job("запиши кофе")]
    provider = FakeProvider(script=json.dumps(dict(jobs=jobs)))
    for text, vm in [("измени задачу номер два: запиши кофе", False),
                     ("повтори задачу 2.", False), ("повтори задачу 2", True),
                     ("измени задачу", False)]:
        await bridge.route(dict(privatePool=True, text=text, vmOnly=vm), provider, None)
    events = [json.loads(x) for x in capsys.readouterr().out.splitlines()][1::2]
    assert events[:2] == [dict(type="revise", jobs=jobs, number=2), dict(type="retry", number=2)]
    assert [e["type"] for e in events[2:]] == ["error", "error"]
    assert len(provider.calls) == 1


@run_async
async def test_replace_running_and_queued():
    started = asyncio.Event()
    done = asyncio.Event()
    seen = []

    async def execute(j, inputs):
        seen.append((j["text"], inputs))
        if j["text"] == "old":
            started.set()
            await asyncio.Event().wait()
        if j["text"] == "final":
            done.set()
        return j["text"], "ok"

    pool = Pool(execute, lambda *a, **k: None)
    pool.submit([job("old"), job("next", after=[1]), job("final", after=[2])])
    await started.wait()
    with pytest.raises(Clarify):
        pool.revise(1, [job("2+2", "calculator")])
    pool.revise(2, [job("updated")])
    pool.revise(1, [job("new")])
    await asyncio.wait_for(done.wait(), 1)
    assert seen == [("old", []), ("new", []), ("updated", ["new"]), ("final", ["updated"])]


@run_async
async def test_cancel_wins():
    seen = []
    async def execute(j, inputs):
        seen.append(j)
        await asyncio.Event().wait()
    pool = Pool(execute, lambda *a, **k: None)
    pool.submit([job("old")])
    entry = pool.entries[1]
    pool.revise(1, [job("new")])
    pool.cancel()
    await asyncio.gather(entry.task, return_exceptions=True)
    assert not pool.entries and not seen


@run_async
async def test_retry_restores_inputs_once():
    seen = []
    async def execute(j, inputs):
        seen.append(inputs)
        if len(seen) == 2:
            raise TimeoutError
        return "source", "ok"
    pool = Pool(execute, lambda *a, **k: None)
    pool.submit([job("first"), job("second", after=[1])])
    while pool.entries:
        await asyncio.sleep(0)
    pool.retry(2)
    with pytest.raises(Clarify):
        pool.retry(2)
    while pool.entries:
        await asyncio.sleep(0)
    assert seen == [[], ["source"], ["source"]]


@run_async
@pytest.mark.parametrize("valid", [True, False])
async def test_sheet_repair_is_bounded(bridge, tmp_path, valid):
    import isolated_worker
    from openpyxl import load_workbook
    provider = FakeProvider(script=["invalid", '[["Name"],["Tea"]]' if valid else "invalid"])
    task = isolated_worker.execute(provider, job("table", "spreadsheet"), [], tmp_path)
    if valid:
        await task
        assert load_workbook(next(tmp_path.glob("*.xlsx"))).active["A2"].value == "Tea"
    else:
        with pytest.raises(ValueError):
            await task
        assert not list(tmp_path.iterdir())
    assert len(provider.calls) == 2
