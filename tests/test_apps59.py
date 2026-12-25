from types import SimpleNamespace as Obj
import pytest
import asyncio
from PIL import Image
from freefall import apps59 as a, gemini59 as g, parallel23


@pytest.mark.parametrize("app,text,op",[
    ("winword.exe","Напиши в Word рассказ","append"),
    ("mspaint.exe","Нарисуй лошадь в Paint","draw"),
    ("msedge.exe","Прокрути вниз","scroll"),
    ("msedge.exe","Открой ссылку Вид","link"),
    ("winword.exe","Нарисуй",""),
])
def test_intent(app,text,op):
    assert (a.intent(app,text) or "")==op


def test_reject_cross_app():
    with pytest.raises(a.Clarify):
        g.decode('[["append","text"]]',{},"нарисуй","draw")
    with pytest.raises(a.Clarify):
        g.decode('[["mouse","text"]]',{},"нарисуй","draw")
    with pytest.raises(a.Clarify):
        g.decode('[["scroll","вниз"]]',{},"прокрути вверх","scroll")


def test_document_guard(monkeypatch):
    ui=Obj(guard=lambda:None, win=Obj(h=1,guard=lambda write:None))
    monkeypatch.setattr(a,"word_token",lambda _:("1","doc",b"new"))
    with pytest.raises(a.Clarify,match="изменился"):
        a.execute(ui,"winword.exe",[["append","abc","stale"]],True,None,"gemini:test")


def test_sliders():
    nodes=[Obj(automation_id=aid,enabled=True,rect=(0,0,500,500),role="pane") for aid in ("image","scrollViewer")]
    nodes.append(Obj(automation_id="",enabled=True,rect=(16,25,32,325),role="ползунок"))
    assert parallel23.canvas_box(nodes,(0,0),(500,500))==(66,18,482,482)


def test_same_site():
    def node(role,url,name):
        return Obj(role=role,visible=True,name=name,url=url)
    ui=Obj(pattern=lambda n,_:Obj(CurrentValue=n.url))
    nodes=[node(50030,"https://demo.test/","doc"),node(50005,"https://demo.test/a","Page"),
           node(50005,"https://other.test/","Other"),node(50005,"javascript:do()","Bad")]
    assert list(a.links(ui,nodes))==["Page"]
    assert not a.links(ui,nodes+[nodes[1]])


def test_no_mouse_on_normal_confirmation():
    jobs={}
    session=Obj(provider_name="gemini:demo",office=Obj(dispatch_group=jobs.update),
                preview59=(float("inf"),"run","mspaint.exe",[1,2,3],[["draw","house","token"]]))
    g.handle(session,"Выполняй план")
    assert next(iter(jobs.values()))["work54"]["map58"]["goals"][0][0]=="draw"


@pytest.mark.parametrize("changed", [True,False])
def test_scroll_identity(monkeypatch,changed):
    ui=Obj(focus=1,win=Obj(h=1),guard=lambda:None)
    scroll=Obj(CurrentVerticalViewSize=20,SetScrollPercent=lambda *_:None)
    images=[Image.new("RGB",(20,20),c) for c in ("white","black")]
    states=iter([(0,"a",0),(12,"b" if changed else "a",1),(12,"a",1)])
    def page(_):
        pos,key,i=next(states)
        return scroll,pos,key,images[i],(0,0,20,20)
    monkeypatch.setattr(a,"page",page)
    monkeypatch.setattr(a,"time",Obj(sleep=lambda _:None))
    if changed:
        with pytest.raises(a.Clarify):
            a.scroll_page(ui,"вниз","a")
    else:
        assert "12.0%" in a.scroll_page(ui,"вниз","a")


def test_stt_503(monkeypatch):
    from freefall.audio import stt
    codes=iter([503,200])
    async def post(*args,**kwargs):
        return Obj(status_code=next(codes),json=lambda:{"candidates":[{"content":{"parts":[{"text":"ok"}]}}]})
    monkeypatch.setattr(stt,"client",lambda _:Obj(post=post))
    assert asyncio.run(stt.GeminiTranscription("model","test","test").transcribe(b"00",16000))=="ok"
