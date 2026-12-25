import os,sys,asyncio
from pathlib import Path
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from freefall.ide38 import exchange
from docx import Document
from pptx import Presentation
from openpyxl import load_workbook
from freefall.voice_auto import Clarify
import pytest
ROOT=Path(__file__).resolve().parents[1]

def test_roundtrip(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    key=exchange("send","codex",text="Проверь проект")
    assert not exchange("list","claude")
    with pytest.raises(Clarify):exchange("answer","claude",key,"Нет")
    async def run():
        env = dict(os.environ)
        extra = [str(ROOT / "src")]
        bundled_sp = ROOT / "runtime" / "Lib" / "site-packages"
        if sys.platform=="win32" and bundled_sp.is_dir():
            extra.append(str(bundled_sp))
        env["PYTHONPATH"] = os.pathsep.join(extra + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        params=StdioServerParameters(command=sys.executable,args=[str(ROOT/"scripts/mcp38.py"),"codex"],env=env)
        async with stdio_client(params) as (r,w),ClientSession(r,w) as c:
            await c.initialize()
            assert len((await c.list_tools()).tools)==6
            assert "Проверь" in str((await c.call_tool("freefall_inbox",{})).content)
            assert not (await c.call_tool("freefall_reply",dict(id=key,summary="Готово"))).isError
            for tool,args in [
                ("word",dict(markdown="# План\nВведение\n## Сроки\n- Этап\n|Роль|Дата|\n|---|---|\n|Автор|Май|")),
                ("slides",dict(slides=[dict(title=str(i),text="Обзор") for i in range(3)])),
                ("sheet",dict(rows=[["Доходы","Расходы","Остаток"],[125,25,"=A2-B2"]],formulas=True))]:
                response=await c.call_tool("freefall_"+tool,args)
                assert not response.isError,response.content
                p=Path(response.content[0].text)
                assert p.parent==ROOT/"Results" and p.name.startswith("codex-")
                try:
                    if tool=="word":assert len(Document(p).tables)==1
                    if tool=="slides":assert len(Presentation(p).slides)==3
                    if tool=="sheet":assert load_workbook(p,data_only=True).active["C2"].value==100
                finally:p.unlink()
    asyncio.run(run())
    assert "Готово" in exchange("status",number=key)
    assert not exchange("list","codex")

def test_project(tmp_path):
    import json
    from freefall.file36 import create
    from freefall.providers.fake import FakeProvider
    data=dict(title="Проект школы",summary="План подготовки",decision="Выбрать площадку",steps=[dict(title=x,action="Согласовать",owner="Куратор",result="Одобрение",risk="Задержка") for x in ["Заявка","Разработка","Запуск"]])
    asyncio.run(create(FakeProvider(script=json.dumps(data,ensure_ascii=False)),"Создай пакет проекта про школу",tmp_path))
    folder=next(tmp_path.glob("office-*"))
    assert Document(folder/"brief.docx").tables[0].cell(2,0).text=="Разработка"
    assert len(Presentation(folder/"pitch.pptx").slides)==5
    assert load_workbook(folder/"plan.xlsx").active["A3"].value=="Разработка"
