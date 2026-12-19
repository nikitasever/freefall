import asyncio
import json
import zipfile
import pytest
from PIL import Image
from test_tasks26 import make
from freefall import objects31 as a,isolated
from freefall.voice_auto import Clarify

PLAN={"objects":[dict(name="дом",aliases=["домик"],strokes=["rect #123456 100 200 300 500","line #333333 100 200 200 110 300 200"]),
                 dict(name="солнце",strokes=["oval #ff8800 400 70 500 170"])]}
START="Нарисуй на живом холсте дом и солнце"


def test_layers(tmp_path):
    items=a.decode(PLAN)
    moved=a.edit(items,"передвинь домик вправо на двадцать")
    assert a.bounds(moved[0])[0]==120 and a.bounds(items[0])[0]==100
    assert a.edit(moved,"перекрась объект два в синий")[1]["lines"][0][0]=="2155ca"
    assert a.bounds(a.edit(items,"увеличь дом на 20 процентов")[0])[0]==80
    assert a.edit(items,"перенеси дом на передний план")[1]["id"]==1
    assert a.bounds(a.edit(items,"перемести солнце в центр")[1])==(430,310,530,410)
    with pytest.raises(Clarify):
        a.edit(items,"сдвинь дом влево на 300")
    with pytest.raises(Clarify):
        a.edit(items+items,"удали дом")
    a.export(items,tmp_path)
    with zipfile.ZipFile(tmp_path/"layers.ora") as z:
        assert not z.testzip() and "data/object2.png" in z.namelist()


def test_overlap():
    items=a.decode({"objects":[dict(name=k,strokes=[f"line #{v} 20 20 50 50"]) for k,v in [("дом","123456"),("крыша","ff0000")]]})
    assert a.render(items).getpixel((30,30))[:3]==(255,0,0)
    assert a.render(a.edit(items,"удали дом")).getpixel((30,30))[:3]==(255,0,0)
    assert a.render(a.edit(items,"удали крыша")).getpixel((30,30))[:3]==(18,52,86)


def test_during(make,monkeypatch):
    async def case():
        async def fake(*args,**kw):
            return json.dumps(PLAN)
        monkeypatch.setattr(isolated,"ask",fake)
        s=make()
        s.accept(START)
        c=s.scenes.current
        await s.scenes.running[c.n]
        assert c.shown[1]==0
        s.accept("Сдвинь дом влево на 20.")
        for _ in range(100):
            if c.shown[1]: break
            await asyncio.sleep(.01)
        assert c.shown[1]==1 and c.shown[2]==0
        s.accept("Удали дом")
        await s.scenes.timers[c.n]
        assert len(c.items)==1 and Image.open(c.folder/"live.png").getpixel((80,280))[:3]==(255,255,255)
        s.accept("Отмени правку")
        assert a.bounds(c.items[0])[0]==80
        s.accept("Верни правку")
        s.accept("Приоритет холста 70001 высокий")
        s.accept("Сохрани холст")
        assert list(c.folder.glob("version-*/layers.ora"))
        await s.close(True)
        s=make()
        s.accept("Восстанови холсты")
        c=s.scenes.current
        assert c.high and len(c.items)==1
        s.accept("Отмени правку")
        assert len(c.items)==2
        await s.close(True)
    asyncio.run(case())


def test_scheduler(make,monkeypatch):
    async def case():
        s=make()
        order=[]
        gate=asyncio.Event()
        async def fake(provider,prompt,goal,**kw):
            order.append(goal)
            await gate.wait()
            return json.dumps(PLAN)
        monkeypatch.setattr(isolated,"ask",fake)
        for i in range(4):
            await s.command(START+str(i))
        await asyncio.sleep(.015)
        assert len(order)==2
        s.accept("Приоритет холста 70004 высокий")
        gate.set()
        while s.scenes.running:
            await asyncio.sleep(.005)
        assert order[2].endswith("3")
        s.accept("На холсте 70001 удали дом")
        assert len(s.scenes.open[70001].items)==1 and len(s.scenes.current.items)==2
        s.cancel(70001)
        assert 70001 not in s.scenes.open
        await s.close(True)
    asyncio.run(case())


def test_replace_race(make,monkeypatch):
    async def case():
        s=make()
        async def fake(provider,prompt,goal,**kw):
            return json.dumps(PLAN if "солнце" in goal else {"objects":[dict(name="маяк",strokes=["rect #112233 20 20 90 200"])]})
        monkeypatch.setattr(isolated,"ask",fake)
        s.accept(START)
        c=s.scenes.current
        await s.scenes.running[c.n]
        s.accept("замени дом на маяк")
        s.accept("удали солнце")
        await s.scenes.running[c.n]
        assert len(c.items)==1 and c.items[0]["name"]=="дом"
        s.accept("замени дом на маяк")
        await s.scenes.running[c.n]
        assert c.items[0]["name"]=="маяк" and c.items[0]["id"]==1
        await s.close(True)
    asyncio.run(case())


def test_import(tmp_path):
    p=tmp_path/"drawing.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 961 721"><polyline stroke="#124477" points="10,10 20,20"/></svg>')
    items=a.imported(p)
    assert a.regroup(items,[dict(name="дом",ids=[1])])[0]["lines"]==items[0]["lines"]
    with pytest.raises(Clarify):
        a.regroup(items,[dict(name="дом",ids=[1,1])])
    assert len(a.traces(dict(index=1,area=(0,0,100,100),paths=[[(5,5),(10,10)],[(50,50),(20,20)]])))==1


def test_speech_route(make,monkeypatch):
    async def case():
        from freefall.talk21 import Fragments
        s=make()
        import voice_auto
        class Recognition:
            async def transcribe(self,wave,rate):
                return wave.decode()
        fragments=Fragments()
        def relay(kind,**kwargs):
            if kind=="unified":
                s.accept(fragments.add(kwargs["text"]))
        monkeypatch.setattr(voice_auto,"emit",relay)
        async def fake(provider,prompt,goal,**kw):
            if "Original polylines" in prompt:
                return json.dumps({"objects":[dict(name="дом",strokes=["oval #ff8800 200 200 300 300"])]})
            return json.dumps(PLAN)
        monkeypatch.setattr(isolated,"ask",fake)
        async def say(t):
            await voice_auto.route({"unified":True},None,Recognition(),(t.encode(),16000))
        await say(START)
        c=s.scenes.current
        await s.scenes.running[c.n]
        await say("Сделай дом больше")
        assert a.bounds(c.items[0])[0]==80
        await say("Перемести дом в центр")
        await say("Поверни дом на девяносто градусов")
        assert a.bounds(c.items[0])[0]==246
        before=c.items[1]
        await say("Измени дом, добавь мансарду")
        await s.scenes.running[c.n]
        assert c.items[0]["lines"][0][0]=="ff8800" and c.items[1]==before
        await say("Удали домик")
        assert c.items==[before]
        await s.close(True)
    asyncio.run(case())
