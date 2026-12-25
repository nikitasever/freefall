"""Background outcomes must distinguish a reply from an executed action."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from freefall.act.executor import ExecResult
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.server.session import Session
from test_brain import make


def run_case(task, script, probability=0.99, error=None):
    async def case():
        session = Session(Config(provider="fake:demo", decider="fake"))
        session.mode = "background"
        session.emit = AsyncMock()
        t = session.tasks.add(task, activate=True)
        session.current = t.id
        decider = FakeDecider({"risk": 0, "step_done": probability})
        b, provider, backend, _ = make([script] * 3, decider=decider, background=True,
                                        dry_run=False, app_response_timeout_s=0.01)
        if error:
            session.ring = b.ring
            b = session.brain()
            b.provider = provider
            b.decider = decider
            b.executor.execute = AsyncMock(side_effect=lambda cmd, frame: ExecResult(cmd, error=error))
        try:
            await session.plan(b, t)
            assert len(b.said) <= 1, "a single response was repeated"
            if error:
                b.executor.execute.assert_awaited_once()
            messages = [c.kwargs for c in session.emit.await_args_list if c.args[0]=="error"]
            return session.describe(session.tasks.get(t.id)), messages, provider.calls, backend.posted, decider.calls
        finally:
            session.tasks.close()
    return asyncio.run(case())


@pytest.mark.parametrize("line",['say "нет scroll action"', 'done "no scroll action"',
                                'say "no scroll action"\ndone "completed"', 'done "прокручено"', 'say "нет scroll action"\npress down\ndone "ok"'])
def test_scroll_without_action_never_completes(line):
    state, errors, calls, posted, _ = run_case("Прокрути страницу", line+"\n")
    assert state["state"] == "stopped" and errors
    assert len(calls)==1 and not posted


@pytest.mark.parametrize("line", ['say "1152×648"', 'done "1152×648"', 'say "1152×648"\ndone "1152×648"'])
def test_read_only_one_answer(line):
    state, errors, calls, posted, checks = run_case("Какой размер холста?", line+"\n", 0.01)
    assert state["state"]=="done" and state["notes"][-1]=="[answer] 1152×648"
    assert not errors and len(calls)==1 and not posted
    assert all("step_done" not in check["questions"] for check in checks)


def test_confirmed_scroll_still_needs_verification():
    state, errors, _, posted, checks = run_case("Прокрути страницу", 'scroll 10 10 0 -1\ndone "scrolled"\n')
    assert posted and state["state"]=="done" and not errors
    assert any("step_done" in check["questions"] for check in checks)


def test_keyboard_focus_refusal_is_terminal():
    reason="background: refusing to move keyboard focus"
    state, errors, calls, _, _ = run_case("Прокрути страницу", 'press down\ndone "scrolled"\n',error=reason)
    assert state["state"]=="stopped" and len(calls)==1
    assert reason in errors[0]["message"]


def test_explicit_read_only_cannot_dispatch_or_repeat():
    script = 'click 10 10\nsay "Итог тест 2468"\nsay "Итог тест 2468"\npress down\n'
    state, errors, calls, posted, _ = run_case("Только прочитай текст окна", script, 0.1)
    assert not posted and not errors and len(calls) == 1
    assert state["notes"] == ["[answer] Итог тест 2468"]


@pytest.mark.parametrize("task,answer", [
    ("Какой размер холста?", "1152×648"),
    ("Что написано в окне?", "Нет scroll action"),
    ("Где полоса прокрутки?", "Справа"),
])
def test_read_only_answer_is_data_even_when_it_mentions_scrolling(task, answer):
    script = f'say "{answer}"\nsay "{answer}"\npress down\ndone "ok"\n'
    state, errors, calls, posted, _ = run_case(task, script)
    assert not posted and not errors and len(calls) == 1
    assert state["notes"] == ["[answer] " + answer]


def test_refusal_after_incidental_click_cannot_verify_scroll():
    state, errors, calls, _, _ = run_case(
        "Прокрути страницу", 'click 10 10\ndone "Нет возможности прокрутить страницу"\n')
    assert state["state"] == "stopped" and errors and len(calls) == 1


def test_worker_missing_module_does_not_expose_exception_details():
    from freefall.voice_auto import worker_error

    assert worker_error(ModuleNotFoundError("private", name="docx.api")) == "ModuleNotFoundError: docx.api"
    assert worker_error(ModuleNotFoundError("private", name="/private")) == "ModuleNotFoundError"
    assert worker_error(RuntimeError("private")) == "RuntimeError"
