import asyncio
from unittest.mock import AsyncMock

from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.server.session import Session
from test_brain import make


def test_description_does_not_need_a_changed_frame():
    brain, provider, backend, judge = make(
        ['say "Проводник открыт"\nclick 10 10\ndone "ok"\n'],
        decider=FakeDecider({"step_done": 0.14}),
    )
    result = asyncio.run(brain.run("Опиши, что сейчас видно на экране, не выполняя действий"))
    assert (result.status, result.summary) == ("answered", "Проводник открыт")
    assert not backend.posted and not result.simulated and len(provider.calls) == 1
    assert not any("step_done" in c["questions"] for c in judge.calls)


def test_dry_run_verifies_simulation_without_claiming_screen_effect():
    brain, _, _, judge = make(['click 10 10\ndone "opened"\n'],
                              decider=FakeDecider({"risk": 0, "step_done": 0.14}))
    result = asyncio.run(brain.run("Открой меню"))
    assert result.simulated and result.verified_p is None
    assert not any("step_done" in c["questions"] for c in judge.calls)


def test_no_stale_or_premature_terminal_update():
    async def case():
        s = Session(Config(provider="fake:demo", decider="fake"))
        s.emit = AsyncMock()
        try:
            old = s.tasks.add("old", activate=True)
            s.tasks.done(old.id)
            await s.publish_tasks()
            s.emit.reset_mock()
            t = s.tasks.add("current", activate=True)
            s.current = t.id
            source, provider, *_ = make([f'task done {t.id}\ndone "ok"\n'])
            s.ring = source.ring
            b = s.brain()
            b.provider = provider
            b.decider = FakeDecider({"step_done": 0.14})
            await s.plan(b, t)
            await s.publish_tasks()
            end = [(c.kwargs["task_id"], c.kwargs["state"]) for c in s.emit.await_args_list
                   if c.args[0] == "task.updated" and c.kwargs["state"] in ("done", "stopped")]
            assert end == [(t.id, "stopped")]
        finally:
            s.tasks.close()
    asyncio.run(case())


def test_missing_windows_app_is_not_a_successful_simulation(monkeypatch):
    import sys
    import pytest

    if sys.platform != "win32":
        pytest.skip("Windows app resolver")
    monkeypatch.setattr("freefall.act.open_win.resolve_open", lambda name: None)
    brain, *_ = make(['open "Missing app"\ndone "opened"\n'], app_response_timeout_s=0.05)
    result = asyncio.run(brain.run("Открой Missing app"))
    assert result.status == "unverified"
    assert not result.simulated


def test_grid_preview_never_completes_partial_layout(monkeypatch):
    import sys
    import pytest
    if sys.platform != "win32":
        pytest.skip("Windows grid")
    async def case():
        s = Session(Config(provider="fake:demo", decider="fake"))
        s.emit = AsyncMock()
        try:
            for n in (1, 4):
                def tile(spec, *, dry_run):
                    assert dry_run
                    return dict(ok=True, requested=4, placed=n, grid="2x2", elapsed_ms=1, dry_run=True)
                monkeypatch.setattr("freefall.act.window_grid.tile_windows", tile)
                event = await s.start("раздели на 4 окна")
                assert event["state"] == ("done" if n == 4 else "stopped")
                assert event["notes"][-1].startswith("[simulation] ") == (n == 4)
                await asyncio.sleep(0)
        finally:
            s.tasks.close()
    asyncio.run(case())
