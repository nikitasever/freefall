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
