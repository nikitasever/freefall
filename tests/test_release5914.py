import asyncio
from itertools import permutations
import hashlib
import json
import pytest
from freefall import workspace59 as w, parallel59 as p, color59 as c
from freefall.live import word36
from freefall.providers.base import ProviderError


@pytest.mark.parametrize("order", list(permutations(("В Paint нарисуй птицу с синими крыльями",
    "в Word напиши статью об истории", "прокрути YouTube вверх четыре раза"))))
def test_free_order(order):
    assert w.parse(", ".join(order))==("птицу с синими крыльями","истории","вверх",4)


def test_no_arbitrary_instructions():
    phrase="Мне бы статью про историю науки и рисунок про море в Paint и листай YouTube."
    assert w.decode(json.dumps(["море","история науки","вниз",3]),phrase)[1]=="историю науки"
    for plan in (["море","собака","вниз",3],["море","науки","вниз",False],
                 ["море","науки","вниз",20],["море","науки","удали",3],["море"]):
        with pytest.raises(w.Clarify):w.decode(json.dumps(plan),phrase)


def test_stream(monkeypatch):
    chunks=[]
    def token(h):
        return h,"demo",hashlib.sha256(("".join(chunks)+chr(13)).encode()).digest()
    def write(op,expected,chunk,valid):
        assert valid() and token(1)==expected
        chunks.append(chunk)
    monkeypatch.setattr(p.apps59,"word_token",token)
    stream=p.WordStream(token(1),lambda:True,lambda *_:None,write)
    async def article(cfg,req,topic,extend,callback):
        callback("Те")
        assert not chunks
        callback("ма статьи"+chr(13))
        assert chunks==["Тема статьи"]
        callback(chr(10)+"Первый аб")
        callback("зац")
        return "Тема статьи"+chr(13)+"Первый абзац"
    monkeypatch.setattr(word36,"article",article)
    stream.finish(asyncio.run(p.generate(None,"",lambda:True,None,stream)))
    assert "".join(chunks)=="Тема статьи"+chr(13)+"Первый абзац"


def test_recovery_boundary():
    prefix="слово "*410+"точная граница"
    anchor="точная граница"
    assert p.join_article(prefix,anchor,anchor+" и вывод")==prefix+" и вывод"
    for bad in ["иной текст",anchor+"ница",anchor+" "+anchor]:
        with pytest.raises(p.Clarify):p.join_article(prefix,anchor,bad)


def test_mirrored_shapes():
    class Model:
        async def stream(self,*args,**kwargs):
            yield "oval #ed1c24 100 200 300 400"+chr(10)+"mirror 480"
    img=asyncio.run(c.compose("shape",Model()))
    assert img.getpixel((200,300))==img.getpixel((760,300))==(237,28,36)
