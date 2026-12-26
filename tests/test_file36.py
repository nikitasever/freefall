import asyncio
import pytest
from unittest.mock import AsyncMock
from types import SimpleNamespace as NS
from freefall import file36,project25
from freefall.live import intent36
from freefall.voice_auto import Clarify

REQUEST="создание полноценной презентации про вайб-кодинг"

@pytest.mark.parametrize("text,kind",[(REQUEST,"deck"),("Составь таблицу расходов","spreadsheet"),
    ("Подготовь отчёт про производство","document"),("Создай PDF о чае","pdf"),("Напиши заметку про чай","notes")])
def test_file_goal(text,kind):
    assert file36.classify(text)[0]==kind
    assert intent36.route(text)==("file",text)


@pytest.mark.parametrize("text",["Открой PowerPoint","Не создавай презентацию","Удали документ","Новый документ","Создай новый документ"])
def test_other_goals(text):
    assert file36.classify(text) is None


def test_background_and_live():
    assert project25.parse(REQUEST)=={"deck":"про вайб-кодинг"}
    a=NS(tool_task=AsyncMock(return_value={"ok":True}),s=NS())
    asyncio.run(intent36.perform(a,intent36.route(REQUEST),REQUEST))
    a.tool_task.assert_awaited_once_with("delegate",REQUEST)


@pytest.mark.parametrize("text",["Создай презентацию","Сделай презентацию про спорт и отправь всем"])
def test_no_side_effects(tmp_path,text):
    with pytest.raises(Clarify):
        asyncio.run(file36.create(None,text,tmp_path))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("text", [
    "Открой PowerPoint и создай презентацию по Санкт-Петербургу.",
    "В PowerPoint создай презентацию по Санкт-Петербургу.",
    "Используй все возможности PowerPoint и создай презентацию про космос",
    "Создай полную презентацию по Санкт-Петербургу",
    "Создай большую презентацию по Санкт-Петербургу",
])
def test_classify_with_powerpoint_prefix(text):
    assert file36.classify(text)[0] == "deck"
    assert intent36.route(text) == ("file", text)


def test_clarify_unknown_open_ignores_multisentence_phrases():
    assert intent36.clarify_unknown_open("Открой новую презентацию, создай её там. Всё это.") == (
        "Не знаю приложение «новую презентацию». Уточните название программы или сайта?"
    )
    assert intent36.clarify_unknown_open("Открой какую то непонятную длинную штуку прямо сейчас") is None


def test_blank_deck_creates_without_llm_and_routes_inverted_verb(tmp_path):
    assert file36.classify("Создай пустую презентацию")[0] == "deck"
    assert file36.classify("Ну, пустую презентацию создай.")[0] == "deck"
    note = asyncio.run(file36.create(None, "Создай пустую презентацию", tmp_path, live_ppt=False))
    assert "Создана пустая презентация" in note
    files = list(tmp_path.glob("presentation-*.pptx"))
    assert len(files) == 1 and files[0].stat().st_size > 0



def test_run_queue_awaits_file_job_instead_of_none_s_job():
    from freefall.live.agent import LiveAgent

    async def case():
        notes = {}
        state = {"done": False}
        sent = []
        task_obj = NS(id=7, title="Создай презентацию по Санкт-Петербургу", status="queued")

        async def fake_file_job():
            await asyncio.sleep(0.02)
            notes[7] = ["Создано слайдов 5. Файл Results/presentation-test.pptx"]
            task_obj.status = "done"
            state["done"] = True

        s = NS(
            mode="drive",
            consent=True,
            stopping=False,
            target_app=None,
            local=False,
            job=None,
            file_jobs={},
            stopped=set(),
            tasks=NS(
                get=lambda k: task_obj,
                done=lambda k: setattr(task_obj, "status", "done"),
                note=lambda msg, k: notes.setdefault(k, []).append(msg),
            ),
            clock=NS(now=lambda: 1.0),
            guard_tripped=lambda: False,
            publish_tasks=AsyncMock(),
            describe=lambda t: {"state": t.status, "notes": notes.get(t.id, [])},
        )

        async def fake_start(title, key=None, queued=False, prepared=None):
            s.file_jobs[key] = asyncio.create_task(fake_file_job())

        s.start = fake_start

        async def fake_send_text(msg):
            sent.append(msg)

        backend = NS(name="gemini-live:gemini-4-live", max_fps=1.0, prefers_crops=False, send_text=fake_send_text)
        agent = LiveAgent(s, backend, NS(), None)
        agent.pending_jobs[7] = None
        await agent._run_queue()

        assert state["done"] is True
        assert 7 not in s.stopped
        assert sent and "presentation-test.pptx" in sent[-1]
        assert "done" in sent[-1]

    asyncio.run(case())

