import asyncio
from types import SimpleNamespace
import pytest
from test_tasks26 import make
from test_live32 import PLAN
from freefall import objects31 as art
from freefall.learn20 import Library,Route
from freefall.voice_auto import Clarify


def canvas(s):
    c=s.scenes.create()
    c.change(art.decode(PLAN))
    return c


def test_chain_restart(make):
    async def case():
        s=make()
        c=canvas(s)
        s.accept("Запомни шаблон Дача")
        s.accept("Сдвинь дом вправо на 30")
        s.accept("Перекрась дом в синий")
        s.accept("Запомни цепочку Вечер из двух правок")
        target=c.items
        await s.close(True)
        s=make()
        s.accept("Открой шаблон Дача")
        c=s.scenes.current
        assert c.items==art.decode(PLAN)
        s.accept("Повтори цепочку Вечер")
        assert c.items==target
        assert not s.provider.calls
        s.accept("Отмени правку")
        assert c.items==art.decode(PLAN)
        assert "вечер (1)" in s.mem33.summary()
        s.accept("Забудь цепочку Вечер")
        with pytest.raises(Clarify):
            s.accept("Повтори цепочку Вечер")
        await s.close(True)
    asyncio.run(case())


def test_atomic(make):
    async def case():
        s=make()
        c=canvas(s)
        s.accept("Сдвинь дом вправо на 30")
        s.accept("Удали солнце")
        s.accept("Запомни цепочку Вечер из 2 правок")
        old,rev=c.items,c.rev
        with pytest.raises(Clarify):
            s.accept("Повтори цепочку Вечер")
        assert old==c.items and rev==c.rev
        s.accept("Отмени правку")
        with pytest.raises(Clarify):
            s.accept("Запомни цепочку Утро из 2 правок")
        await s.close(True)
    asyncio.run(case())


def test_correct(make):
    async def case():
        s=make()
        c=canvas(s)
        s.accept("Запомни фразу Заря как перекрась дом в синий")
        s.accept("Моя команда Заря")
        assert c.items[0]["lines"][0][0]=="2155ca"
        s.accept("Перекрась дом в красный")
        s.accept("Исправь фразу Заря как последнюю правку")
        s.accept("Отмени правку")
        s.accept("Моя команда Заря")
        assert c.items[0]["lines"][0][0]=="d63f38"
        for x in ["Запомни фразу тест как открой блокнот","Запомни фразу секрет как удали дом","Запомни фразу Заря как удали дом"]:
            with pytest.raises(Clarify):
                s.accept(x)
        s.accept("Выключи обучение")
        assert not s.mem33.history
        with pytest.raises(Clarify):
            s.accept("Моя команда Заря")
        s.accept("Включи обучение")
        s.accept("Моя команда Заря")
        await s.command("/forget-skills")
        with pytest.raises(Clarify):
            s.accept("Моя команда Заря")
        await s.close(True)
    asyncio.run(case())


def test_flexible_layout(tmp_path):
    action=("tab","Май","")
    rows=[SimpleNamespace(kind=50019,label="Май")]
    def pick(width,identity="A",options=None):
        route=Route(Library(tmp_path),identity,"Найди отчёт")
        choices=options or [action]
        state=route.state(rows,choices,(width,500))
        return route,state,route.pick(state,choices)
    r,k,_=pick(720)
    r.record(k,action,False)
    assert not pick(850)[2]
    r.finish()
    assert pick(850)[2]==1
    assert not pick(850,"B")[2]
    assert not pick(850,options=[action,action])[2]
    rows.append(SimpleNamespace(kind=50000,label="Закрыть"))
    assert not pick(850)[2]


def test_forget_routes(make):
    async def case():
        s=make()
        r=Route(s.library,"app","Найди")
        r.record("state",("tab","Май",""),False)
        r.finish()
        assert s.library.get("route",r.key)
        s.accept("Забудь маршруты окон")
        assert not s.library.get("route",r.key)
        await s.close(True)
    asyncio.run(case())


def test_suggest_no_autosave(make):
    async def case():
        s=make()
        canvas(s)
        notices=[]
        s.notify=lambda kind,**kw:notices.append(kw.get("message",""))
        for _ in range(2):
            s.accept("Сдвинь дом вправо на 5")
            s.accept("Сдвинь дом вверх на 5")
        assert any("Запомни цепочку" in x for x in notices)
        assert "Цепочки" not in s.mem33.summary()
        await s.close(True)
    asyncio.run(case())
