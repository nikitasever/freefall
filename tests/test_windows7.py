from types import SimpleNamespace as N
import asyncio
from PIL import Image
import pytest
from freefall import windows7 as w


@pytest.mark.parametrize("text,expected",[
    ("наблюдай Excel",("Excel",("watch",12))),
    ("снимок Word",("Word",("watch",1))),
    ("Chrome вниз",("Chrome",("scroll",3))),
    ("Edge прокрути вверх",("Edge",("scroll",1))),
    ("Firefox статус",("Firefox",("status",None))),
    ("Illustrator новый слой Тени",("Illustrator",("layer","Тени"))),
    ("Excel B2 текст 42",None)])
def test_parse(text,expected):
    assert w.parse_window(text)==expected


@pytest.mark.parametrize("text",["Chrome нажми","наблюдай Desktop","Photoshop новый слой x; y"])
def test_reject(text):
    with pytest.raises(w.Clarify):
        w.parse_window(text)


def test_observation(tmp_path,monkeypatch):
    frames=iter([Image.new("RGB",(4,4),color) for color in ("red","blue")])
    monkeypatch.setattr(w,"capture",lambda h:next(frames))
    monkeypatch.setattr(w.time,"sleep",lambda t:None)
    events=[]
    w.observe("Excel",1,2,lambda:None,lambda state,msg:events.append(msg),tmp_path)
    assert len(list(tmp_path.rglob("*.png")))==2 and "изменение" in events[-1]
    def blocked():
        raise w.Clarify("active")
    with pytest.raises(w.Clarify):
        w.observe("Excel",1,1,blocked,None,tmp_path)


def test_layer():
    layers=N(Count=0)
    def add():
        layers.Count+=1
        return N(Name="")
    layers.Add=add
    doc=N(ArtLayers=layers,_oleobj_=1)
    server=N(Documents=N(Count=1),ActiveDocument=doc)
    assert "Проверено" in w.editor("Photoshop",server,"layer","Sky",lambda:None)
    server.Documents.Count=2
    with pytest.raises(w.Clarify):
        w.editor("Photoshop",server,"layer","Sun",lambda:None)


def test_concurrent(tmp_path,monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import unified_worker as u
    async def run():
        async def hold(*args):
            await asyncio.Event().wait()
        pool=u.DirectPool(hold,lambda *a,**k:None)
        s=u.Session(None,u.Journal(tmp_path,"fake",tmp_path),office=pool)
        for t in ("наблюдай Excel","Excel B2 текст 42","Chrome вниз","Photoshop новый слой Свет"):
            await s.command(t)
        assert set(pool.active)=={"Excel/watch","Excel","Chrome","Photoshop"}
        await s.close(True)
    asyncio.run(run())
