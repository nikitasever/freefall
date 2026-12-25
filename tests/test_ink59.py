import asyncio
from types import SimpleNamespace
import pytest
from freefall import ink59 as ink

AREA=(66,246,1098,858)


def test_overlapping_openings():
    with pytest.raises(ValueError,match="overlaps"):
        ink.compile_paths("window_1 rect 120 90 300 220\ndoor_frame rect 260 100 380 450",AREA)


def test_roof_gap():
    with pytest.raises(ValueError,match="floats"):
        ink.compile_paths("roof polygon 240 180 480 30 720 180\nwall rect 260 220 680 580",AREA)


def test_occlusion():
    back=("000000",[(10,100),(210,100)])
    front=("000000",[(75,50),(140,50),(140,160),(75,160),(75,50)])
    lines=list(ink.visible_ink([back,front]))
    assert len(lines)==3
    for _,points in lines:
        assert not any(77<x<138 and 52<y<158 for x,y in points)
    assert ink.preview([pts for _,pts in lines],(0,0,240,200)).getpixel((100,100))==(255,255,255)


def test_other_subject():
    raw="""jet polygon 415 520 480 710 545 520
fin polygon 400 400 240 580 420 535
fin polygon 560 400 720 580 540 535
body loop 480 45 570 240 550 540 410 540 390 240
glass oval 430 185 530 285
rim oval 420 175 540 295
glass oval 430 185 530 285
band line 406 490 554 490"""
    paths=ink.compile_paths(raw,AREA)
    assert len(paths)>5 and sum(map(len,paths))<=3000
    assert all(66<x<1098 and 246<y<858 for path in paths for x,y in path)
    assert ink.preview(paths,AREA).size==(1032,612)


def test_critique_gets_exact_preview(monkeypatch):
    calls=[]
    previews=[]
    async def stream(messages,images,max_tokens):
        calls.append((messages,images))
        yield "body oval 120 100 500 480" if len(calls)==1 else "body oval 150 100 600 350"
    async def review(provider,task,frames):
        previews.append(frames[0])
        return "too round" if len(previews)==1 else ""
    monkeypatch.setattr(ink.quality,"review",review)
    paths=asyncio.run(ink.prepare(SimpleNamespace(stream=stream),"shape",AREA,lambda *_:None))
    assert calls[1][1][0] is previews[0]
    assert "too round" in calls[1][0][1].content
    assert ink.quality.preview(ink.preview(paths,AREA)).jpeg==previews[1].jpeg


def test_repeated_bad_response_stops():
    async def stream(*args,**kwargs):
        yield "not a drawing"
    with pytest.raises(ink.Clarify):
        asyncio.run(ink.prepare(SimpleNamespace(stream=stream),"shape",AREA,lambda *_:None))
