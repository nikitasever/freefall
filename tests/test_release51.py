import json,asyncio
import pytest
from freefall.adapt51 import Adaptive,style
from freefall.learn20 import Library
from freefall.voice_auto import Clarify
from freefall import content48

def test51_tally(tmp_path):
    a=Adaptive(Library(tmp_path))
    for _ in range(2):a.observe({"notes.style":"кратко"})
    assert not a.get("notes.style")
    a.observe({"notes.style":"кратко"})
    b=Adaptive(Library(tmp_path))
    assert b.get("notes.style")=="кратко"
    b.observe({"notes.style":"подробно"})
    assert not a.get("notes.style")
    a.handle("закрепи правило notes.style списком")
    b.observe({"notes.style":"подробно"})
    assert b.get("notes.style")=="списком"
    b.handle("удали правило notes.style")
    assert a.rows()==[]

def test51_reset(tmp_path):
    a=Adaptive(Library(tmp_path))
    a.event("calls")
    a.observe({"notes.style":"кратко"})
    a.lib.reset("off")
    a.event("calls")
    assert not a.rows() and not a.stats()
    a.lib.reset("on")
    assert a.stats()=={"calls":1}
    a.lib.reset("clear")
    assert not a.rows() and not a.stats()

def test51_privacy(tmp_path):
    a=Adaptive(Library(tmp_path))
    a.observe({"notes.style":"password 123","command":"start"})
    assert a.rows()==[]
    with pytest.raises(Clarify):a.edit("notes.style","запусти команду")
    assert style("Напиши кратко\nУточнение пользователя: по пунктам")=="списком"
    assert style("не кратко") is None

def test51_design(tmp_path,monkeypatch):
    from docx import Document
    from pptx import Presentation
    from openpyxl import load_workbook
    from freefall.art48 import PALETTES
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    monkeypatch.setattr(content48,"office",lambda:None)
    a=Adaptive()
    data=dict(title="Бюджет отдела",sections=[dict(title="Итог",text="Текст")],rows=[["Май","А",2,3]],theme="культура",rules=dict(font="Arial",size=12))
    file=tmp_path/"doc.json"
    file.write_text(json.dumps(data))
    for i in range(3):content48.generate("all",file,tmp_path)
    data.pop("theme")
    data.pop("rules")
    data["title"]="Бюджет компании"
    file.write_text(json.dumps(data))
    out=content48.generate("all",file,tmp_path)
    assert Document(out/"brief.docx").styles["Normal"].font.size.pt==12
    ink=PALETTES["культура"][0]
    assert str(Presentation(out/"pitch.pptx").slides[0].background.fill.fore_color.rgb)==ink
    assert load_workbook(out/"dashboard.xlsx").active["A1"].fill.fgColor.rgb.endswith(ink)
    assert all(r[-1]==1 for r in a.rows())
    d,r=content48.prepare(dict(data,theme="природа",rules=dict(size=14)),"all")
    a.project(d,r,"all")
    assert d["theme"]=="природа" and r["size"]==14
    d,r=content48.prepare(dict(data,title="Энергия ветра"),"all")
    a.project(d,r,"all")
    assert d["theme"]=="природа" and r["size"]==14

@pytest.mark.asyncio
async def test51_economy(tmp_path):
    import unified_worker as u
    text="Напиши кратко отчёт"
    class Stub:
        count=0
        async def stream(self,*args,**kw):
            self.count+=1
            yield json.dumps({"jobs":[dict(app="document",text=text,after=[],query="")]})
    async def execute(*args,**kw):return "ok","ok"
    provider=Stub()
    def start():return u.Session(provider,u.Journal(tmp_path,"test",tmp_path),lambda *a,**kw:None,execute)
    s=start()
    for i in range(3):
        if i==2:
            await s.close(True)
            s=start()
        jobs=await s.make_plan(text)
        s.files.submit(jobs)
        s.track(text,jobs)
        for _ in range(40):
            if not s.files.entries:break
            await asyncio.sleep(.01)
    stats=s.adaptive.stats()
    assert stats["calls"]==provider.count==1 and stats["skipped"]==2
    assert stats["cache.ok"]==stats["saved.ok"]==stats["fresh.ok"]==1
    assert s.adaptive.get("document.style")=="кратко"
    await s.close(True)

def test51_bridge(tmp_path,monkeypatch):
    from freefall import design39
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    a=Adaptive()
    for _ in range(3):a.observe({"office.финансы.theme":"природа"})
    assert design39.theme("Бюджет отдела")=="студийная"
    design39.preference().write_text("деловая","utf8")
    assert design39.theme("Бюджет отдела")=="деловая"

@pytest.mark.asyncio
async def test51_chat(tmp_path):
    import unified_worker as u
    class Stub:
        async def stream(self,messages,**kwargs):
            self.prompt=messages[0].content
            yield "Готово."
    p=Stub()
    s=u.Session(p,u.Journal(tmp_path,"test",tmp_path),lambda *a,**kw:None)
    for _ in range(3):await s.talk.answer("Объясни подробно",s.talk.serial)
    assert s.adaptive.get("chat.style")=="подробно"
    await s.talk.answer("Почему?",s.talk.serial)
    assert "подробно" in p.prompt
    await s.close(True)
