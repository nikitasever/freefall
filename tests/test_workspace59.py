import hashlib
from types import SimpleNamespace
import pytest
from freefall import workspace59 as w, parallel59 as p, gemini59 as g


def test_plan():
    args=w.parse("Нарисуй в Paint шар, напиши в Word статью о физике, и прокручивай YouTube вверх 7 раз")
    assert args==("шар","физике","вверх",7)
    targets=[SimpleNamespace(hwnd=i,pid=i+10,born=i+20,title="test") for i in range(1,4)]
    group=w.jobs(args,(*targets,"empty"),"gemini:example","channel")
    paint,word,edge=[job["work54"] for job in group.values()]
    assert paint["map58"]["goals"][0][:2]==["color","шар"]
    assert word["parallel59"]["binding"]==[3,13,23]
    assert edge["parallel59"]["binding"]==[2,12,22]
    assert word["parallel59"]["sync"]==edge["parallel59"]["sync"]==paint["map58"]["channel"]


def test_no_launch_without_confirmation():
    s=SimpleNamespace(provider_name="gemini:example",notify=lambda *a,**k:None)
    assert g.handle(s,"Нарисуй море, напиши статью про паруса и листай ютуб")
    assert s.preview59[1]=="trio" and s.planning59 is None
    assert g.handle(s,"Отмена")
    with pytest.raises(w.Clarify):g.handle(s,"Запускай три задачи")


@pytest.mark.parametrize("text",["Нарисуй море","Нарисуй горы, напиши статью про реки и листай YouTube вниз 99 раз"])
def test_other(text):
    assert not w.parse(text)


def test_rectangles():
    assert w.boxes((-1920,0,0,1032))==((-1920,0,-788,1032),(-788,0,0,546),(-788,546,0,1032))
    with pytest.raises(w.Clarify):w.boxes((0,0,800,600))


@pytest.mark.parametrize("edit",[True,False])
def test_fragments(monkeypatch,edit):
    chunks=[]
    def token(h):
        return h,"doc",hashlib.sha256(("".join(chunks)+chr(13)).encode()).digest()
    def write(op,expected,chunk,valid):
        assert op=="fragment"
        if expected!=token(1):raise ValueError
        chunks.append(chunk)
        if edit:chunks.append("manual")
    monkeypatch.setattr(p.apps59,"word_token",token)
    monkeypatch.setattr(p,"pause",lambda *_:None)
    text="Заголовок"+chr(13)+"слово "*28+"конец"
    def run():return p.write_parts(token(1),text,lambda:True,lambda *_:None,write)
    if edit:
        with pytest.raises(ValueError):run()
        assert len(chunks)==2
    else:
        assert "30" in run() and "".join(chunks)==text and len(chunks)==3
