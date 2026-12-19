import asyncio
import sys
from types import SimpleNamespace as NS
import pytest
from PIL import Image
from freefall import everyday30 as e, project25 as base, desktop10 as d, marker27, autostart11 as auto
from freefall.voice_auto import Clarify
from test_tasks26 import make


def test_three_jobs():
    assert base.parse("Нарисуй пейзаж, подготовь презентацию и параллельно составь текст выступления")==dict(art="пейзаж",deck="",speech="пейзаж")
    assert base.parse("Подготовь презентацию о лесе и напиши речь")["speech"]=="о лесе"


def test_revise_while_talking(make,monkeypatch,tmp_path):
    async def case():
        s=make()
        stop=asyncio.Event()
        async def hold(provider,topic,*args):
            await stop.wait()
            return {"drawing.svg":topic.encode()}
        async def script(provider,topic):
            return "Вступление "+topic
        monkeypatch.setattr(base,"artwork",hold)
        monkeypatch.setattr(e,"speech",script)
        await s.command("Нарисуй горы и напиши речь")
        await asyncio.sleep(.02)
        old=s.project.work["art"]
        s.accept("Измени речь, добавь вступление")
        assert old is s.project.work["art"]
        s.accept("Обсудим речь, о чём она?")
        await s.project.chats["speech"].task
        s.accept("А почему?")
        await s.project.chats["speech"].task
        assert "Ответ один" in str(s.provider.calls[-1]["messages"])
        assert not stop.is_set()
        stop.set()
        await s.project.task
        assert "добавь вступление" in next(tmp_path.glob("project-*/speech.txt")).read_text("utf-8-sig")
        await s.close(True)
    asyncio.run(case())


def test_independent_windows(make):
    async def case():
        s=make()
        s.desktop.catalog=lambda:[d.Target(4,5,1,"krita","Lake"),d.Target(9,8,2,"mspaint","Canvas")]
        await s.command("Нарисуй маяк в Paint и параллельно нарисуй лодку в Krita")
        assert len(s.dialog.draft.parts)==2 and not s.office.active
        await s.command("Найди раздел Слои в Krita")
        assert s.dialog.draft.parts[0][1]["desktop"]["op"]=="visual16"
        await s.close(True)
    asyncio.run(case())


def test_chat_command(make):
    async def run():
        s=make()
        s.accept("Давай поговорим")
        s.accept("Нарисуй горы и подготовь презентацию")
        assert s.talk.chat and not s.pending.empty()
        await s.close(True)
    asyncio.run(run())


def test_pin():
    pin={"path":"demo.exe"}
    key,spec=auto.parse("открой демо и найди вкладку Май",{"демо":pin},"fake")
    assert spec["pin"]==pin and spec["action"]==("visual16","","автономно найди вкладку Май")
    with pytest.raises(Clarify):
        auto.parse("открой демо и найди вкладку удали",{"демо":pin},"fake")


def test_numbered_cursor(monkeypatch):
    monkeypatch.setattr(marker27,"number",10001)
    first=marker27.sprite(44)
    monkeypatch.setattr(marker27,"number",10007)
    assert marker27.sprite(44).tobytes()!=first.tobytes()


@pytest.mark.parametrize("kind",range(3))
def test_extra(kind):
    box=(50,100,650,600)
    blank=Image.new("RGB",(600,500),"white")
    paths=e.extra(kind,box,[],blank)
    assert paths and all(50<x<650 and 100<y<600 for path in paths for x,y in path)
    assert paths!=e.extra(kind,box,paths,blank)
    assert not e.extra(kind,box,[],Image.new("RGB",blank.size,"blue"))


def test_signal(make,monkeypatch):
    sent=[]
    s=make()
    monkeypatch.setitem(sys.modules,"win32event",NS(SetEvent=sent.append))
    s.office.details30={10001:[1,2,3],10002:[4,5,6]}
    with pytest.raises(Clarify):s.accept("Добавь к рисунку солнце")
    s.accept("Добавь к рисунку 10002 солнце")
    assert sent==[5]


@pytest.mark.parametrize("accepted",[True,False])
def test_preflight(monkeypatch,accepted):
    from freefall import paint,quality
    topics=[]
    async def generate(provider,topic):
        topics.append(topic)
        return topic
    async def review(*args):
        return "" if accepted and len(topics)==2 else "Нет солнца"
    monkeypatch.setattr(paint,"generate",generate)
    monkeypatch.setattr(paint,"finish_plan",lambda raw,topic:raw)
    monkeypatch.setattr(quality,"review",review)
    job=e.checked_plan(NS(supports_images=True),"Горы",lambda _:Image.new("RGB",(64,64)),lambda *_:None)
    if accepted:
        assert "Нет солнца" in asyncio.run(job)
    else:
        with pytest.raises(Clarify):asyncio.run(job)
        assert len(topics)==3
