from types import SimpleNamespace
import asyncio
import pytest
from freefall import workspace27 as w, marker27, live32
from freefall.voice_auto import Clarify
from test_workspace27 import s


def test_spoken_layout(s,monkeypatch):
    monkeypatch.setattr(w.layout,"screens",lambda:[(-1000,0,0,800)])
    monkeypatch.setattr(w,"rect",lambda t:(t.hwnd,20,400,300))
    moves=[]
    monkeypatch.setattr(w.layout,"apply",lambda rows,areas,positions:moves.extend(positions))
    async def case():
        await s.command("Расставь окна Paint, Chrome и Krita как в Скайдайв")
        assert not moves
        await s.command("Подтверждаю")
        assert moves==[(-1000,0,500,400),(-1000,400,500,400),(-500,0,500,800)]
        await s.close(True)
    asyncio.run(case())


def test_mosaic():
    boxes=w.tiles((-1011,-17,20,770),7,"мозаикой")
    assert len(boxes)==7 and boxes[4][2]==515
    assert sum(a*b for _,_,a,b in boxes)==1031*787
    for i,(x,y,a,b) in enumerate(boxes):
        for u,v,c,d in boxes[:i]:
            assert x+a<=u or u+c<=x or y+b<=v or v+d<=y
    with pytest.raises(Clarify):
        w.tiles((0,0,800,600),4,"мозаикой")


def test_fairness():
    windows={1:SimpleNamespace(high=False),2:SimpleNamespace(high=True)}
    assert [live32.next_canvas([1,2],windows,k) for k in range(3)]==[2,2,1]


def test_pointer(monkeypatch):
    monkeypatch.setattr(marker27,"number",0)
    assert marker27.hotspot("")==7
    assert marker27.hotspot("target")==34
    assert marker27.pixels(32,"target",0) is marker27.pixels(32,"target",0)
