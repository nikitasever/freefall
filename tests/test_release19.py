import asyncio
from types import SimpleNamespace
import pytest
from PIL import Image
from freefall import visual16 as v, studio19 as s
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


class Canvas:
    size=(100,100)
    def __init__(self):
        self.steps=[]
    def check(self):
        pass
    def perform(self,points):
        self.steps.append(points)
    def snapshot(self):
        return Image.new("RGB",self.size,("blue","green","red")[len(self.steps)]),[]


def test_autonomy():
    canvas=Canvas()
    p=FakeProvider(script=[
        '{"gesture":"click","target":"Вкладка"}',
        '{"safe":true,"points":[[500,200]]}',
        '{"ok":true,"evidence":"Открыта вкладка"}',
        '{"gesture":"drag","target":"Блок в центре"}',
        '{"safe":true,"points":[[100,200],[500,500]]}',
        '{"ok":true,"evidence":"Блок перемещён"}',
        '{"done":"Блок в центре"}','{"ok":true}'])
    assert asyncio.run(v.cycle("Расположи блок в центре",p,canvas.snapshot,None,canvas.check,lambda *a:None,canvas))=="Блок в центре"
    assert canvas.steps==[[(50,20)],[(10,20),(50,50)]]


def test_denied():
    canvas=Canvas()
    p=FakeProvider(script=['{"gesture":"click","target":"Вкладка"}','{"safe":false}'])
    with pytest.raises(Clarify):
        asyncio.run(v.cycle("Открой вкладку",p,canvas.snapshot,None,canvas.check,lambda *a:None,canvas))
    assert not canvas.steps


def test_plan():
    from freefall.desktop10 import Target
    import inspect
    t=Target(**{k:1 for k in inspect.signature(Target).parameters})
    s=SimpleNamespace(provider_name="fake",provider=SimpleNamespace(supports_images=True),
                      desktop=SimpleNamespace(catalog=lambda:[t],choose=lambda *args:t))
    _,bindings=v.plan(s,"в окне один автономно расположи блок в центре")
    assert bindings[1]["visual"].startswith("автономно")


def test_gallery(tmp_path,monkeypatch):
    folder=tmp_path/"in"
    folder.mkdir()
    for i in range(2):
        Image.new("RGB",(80,100),"blue").save(folder/f"{i}.jpg")
    monkeypatch.setattr(s,"model",lambda:None)
    def mock(_,path,dest):
        Image.open(path).save(dest)
        return dest
    monkeypatch.setattr(s,"process",mock)
    s.gallery(folder,tmp_path,lambda:None,lambda *a:None)
    from pptx import Presentation
    assert len(Presentation(tmp_path/"gallery.pptx").slides)==2


def test_private():
    with pytest.raises(Clarify):
        asyncio.run(s.web("https://127.0.0.1 foo",None))


def test_voice(tmp_path,monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    tasks=[]
    session=u.Session(None,u.Journal(tmp_path,"test",tmp_path),office=SimpleNamespace(dispatch=tasks.append))
    try:
        asyncio.run(session.command("Обработай фотографии и подготовь презентацию"))
        assert tasks[0]["Photos"]["studio"]==("photos",str(u.ROOT.parent/"Photos"))
    finally:
        session.journal.close()
