import os,asyncio,json,sys,shutil
from pathlib import Path
import pytest
from test_tasks26 import make
from test_release39 import repo
from freefall import agents39 as a,pipeline40 as p
from freefall.voice_auto import Clarify

PLAN=dict(title="Бюджет поездки",contract="budget.balance(income, cost) returns the difference",tasks=["Implement budget.py","Test in test_budget.py"])
DOC=dict(title="Бюджет поездки",summary="Проверьте, хватит ли денег на поездку, до покупки билетов.",run="python budget.py 7500 6200",usage="При бюджете 7500 и расходах 6200 остаётся 1300.",limits="Суммы задаются целыми числами в одной валюте. Данные не сохраняются.",pages=[
dict(title="Введите две суммы",text="Первый аргумент задаёт бюджет, второй — расходы на поездку.",source="budget.py",speech="Перед поездкой сравните доступную сумму с общей стоимостью билетов и проживания."),
dict(title="Проверьте остаток",text="Функция balance вычитает расходы из бюджета. Отрицательный остаток показывает дефицит.",source="budget.py",speech="Если расходы больше бюджета, результат покажет, сколько денег не хватает для покупки."),
dict(title="Воспроизведите проверку",text="Запустите unittest из каталога приложения.",source="test_budget.py",speech="Автоматический тест проверяет остаток на паре заранее выбранных значений.")])
APP="""import sys

def balance(income,cost):
    return income-cost

if __name__=="__main__":
    print(balance(int(sys.argv[1]),int(sys.argv[2])))
"""
TEST="""import unittest
from budget import balance
class TestBudget(unittest.TestCase):
    def test_difference(self):
        self.assertEqual(balance(7500,6200),1300)
"""

@pytest.mark.skipif(os.name=="nt" or not shutil.which("git"),reason="POSIX CLI fixture")
def test_delivery(make,tmp_path,monkeypatch):
    folder=repo(tmp_path,monkeypatch)
    cfg=a.profile()
    for client in ("codex","claude"):
        path=Path(cfg[client])
        path.write_text("""#!/usr/bin/env python3
import sys,json,time
from pathlib import Path
goal=sys.stdin.read()
out='ok'
if 'PLAN40.' in goal:out=json.dumps("""+repr(PLAN)+""")
elif 'DOC40.' in goal:out=json.dumps("""+repr(DOC)+""")
elif 'Fix implementation' in goal:Path('budget.py').write_text("""+repr(APP)+""")
elif 'Assignment Test' in goal:Path('test_budget.py').write_text("""+repr(TEST)+""")
else:Path('budget.py').write_text('def balance(x,y): return x+y\\n')
if 'exec' in sys.argv:print(json.dumps(dict(type='item.completed',item=dict(type='agent_message',text=out))))
else:print(json.dumps(dict(type='result',result=out)))
""")
    monkeypatch.setattr(a,"ROOT",tmp_path/"Results")
    async def case():
        session=make()
        events=[]
        session.office.notify=lambda *args,**data:events.append(data)
        await session.command("Разработай приложение для расчёта бюджета поездки")
        assert not session.office.active
        await session.command("Подтверждаю")
        n,job=session.office.active["Freefall40"]
        assert await job,events[-4:]
        result=session.office.deliveries40[n]
        work=result["patch"].parent
        assert (work/"error-0.txt").exists()
        assert json.loads((work/"verified.json").read_text())["tests"]==2
        assert not (folder/"budget.py").exists()
        assert (work/"materials/speech.txt").exists()
        await session.command(f"Примени проект {n}")
        assert not (folder/"budget.py").exists()
        await session.command("Подтверждаю")
        assert (folder/"budget.py").read_text()==APP
        with pytest.raises(Clarify):p.apply(cfg,result)
        await session.close(True)
    asyncio.run(case())

def test_conflict(tmp_path):
    folders=[tmp_path/str(i) for i in range(3)]
    for i,f in enumerate(folders):
        f.mkdir()
        (f/"code.py").write_text(str(i))
    with pytest.raises(Clarify,match="Конфликт"):p.combine(folders[0],tmp_path/"out",folders[1:])
    assert not (tmp_path/"out").exists()

@pytest.mark.parametrize("old,new,repair",[({"x.py":"0"},{},False),({},{"a.exe":"0"},False),({"test_a.py":"0"},{"test_a.py":"1"},False),({},{"test_x.py":"0"},True),({},{"../other.py":"0"},False)])
def test_reject(old,new,repair):
    with pytest.raises(Clarify):p.changes(old,new,repair)

@pytest.mark.skipif(not shutil.which("git"),reason="needs git")
def test_transfer_limits(tmp_path):
    folder=tmp_path/"repo"
    folder.mkdir()
    import subprocess
    subprocess.run(["git","init","-q",str(folder)],check=True)
    subprocess.run(["git","-C",str(folder),"-c","user.name=Test","-c","user.email=test@example.com","commit","-qm","init","--allow-empty"],check=True)
    cfg=dict(repo=str(folder),commit=a.git(folder,"rev-parse","HEAD"))
    target=tmp_path/"new"
    target.mkdir()
    (target/"main.py").write_text("print(39)")
    patch=tmp_path/"changes.patch"
    p.patch(folder,target,["main.py"],patch)
    record=dict(cfg=cfg,patch=patch,hash=p.digest(patch))
    original=patch.read_bytes()
    patch.write_bytes(original+b"changed")
    with pytest.raises(Clarify):p.apply(cfg,record)
    patch.write_bytes(original)
    (folder/"local").write_text("draft")
    with pytest.raises(Clarify):p.apply(cfg,record)
    assert not (folder/"main.py").exists()

@pytest.mark.parametrize("plan",[{},dict(PLAN,tasks=["a"]),dict(PLAN,tasks=["a","a"])])
def test_bad_plan(plan):
    with pytest.raises(Clarify):p.validate(plan)
