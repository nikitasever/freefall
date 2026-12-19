import asyncio,json,sys
from pathlib import Path
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import isolated_worker as worker
from freefall import file36,providers,paint
from freefall.server import session
from freefall.config import Config
from openpyxl import load_workbook

requests=["Создай презентацию на 5 слайдов про планирование учебного проекта","Составь таблицу расходов на учебный проект с пятью строками примеров","Подготовь отчёт о запуске учебного проекта на одну страницу"]
class Model:
    supports_images=False
    async def stream(self,messages,**kwargs):
        if hasattr(self,"release"):
            self.started.add(asyncio.current_task())
            if len(self.started)==3:self.all_started.set()
            await self.release.wait()
        prompt=messages[0].content
        if "slides" in prompt:
            yield json.dumps([dict(title=f"Этап {i}",text="Определите срок проекта.") for i in range(5)])
        elif "matrix" in prompt:
            yield json.dumps([["Статья","Цена"]]+[[f"Книга {i}","125"] for i in range(5)])
        else:
            yield "Отчёт о запуске проекта\n"+"Сроки и ответственные согласованы. "*12

@pytest.mark.parametrize("cancel",[False,True])
def test_three(tmp_path,monkeypatch,cancel):
    async def case():
        s=session.Session(Config(provider="gemini"))
        s.local=False
        s.mode="drive"
        s.modes={"drive"}
        s.consent=True
        events=[]
        async def emit(kind,**data):events.append((kind,data))
        s.emit=emit
        monkeypatch.setattr(session,"sys",SimpleNamespace(platform="win32"))
        # Keep all three streams active until overlap is observed, independent of disk latency.
        model=Model()
        model.started=set()
        model.all_started=asyncio.Event()
        model.release=asyncio.Event()
        monkeypatch.setattr(providers,"get_provider",lambda *a:model)
        monkeypatch.setattr(file36.create,"__defaults__",(tmp_path,))
        for text in requests:
            await s.receive(json.dumps(dict(type="input.text.append",data=dict(text=text))))
            await asyncio.sleep(.25)
        await asyncio.wait_for(model.all_started.wait(),5)
        assert len(s.file_running)==3,events
        if cancel:
            await s.receive(json.dumps(dict(type="task.dismiss",data=dict(task_id=2))))
        model.release.set()
        await asyncio.gather(*list(s.file_jobs.values()))
        assert not [ev for ev in events if ev[0]=="error"],events
        assert s.stopped==({2} if cancel else set())
        assert len(s.tasks.list("done"))==3
        assert {p.suffix for p in tmp_path.iterdir()}==({".pptx",".docx"} if cancel else {".xlsx",".pptx",".docx"})
        if not cancel:
            assert load_workbook(next(tmp_path.glob("*.xlsx"))).active["B2"].data_type=="n"
    asyncio.run(case())

def test_budget(tmp_path):
    path=tmp_path/"budget.xlsx"
    rows=[["Месяц","Доходы","Расходы","Остаток"]]+[[f"М{i}","125","25",f"=B{i}-C{i}"] for i in range(2,5)]+[["Итого","=SUM(B2:B4)","=SUM(C2:C4)","=SUM(D2:D4)"]]
    worker.write_office(path,json.dumps(rows),"формулы остатка доходы минус расходы")
    sh=load_workbook(path).active
    assert all(sh[k].data_type=="f" for k in "D2 D3 D4 B5 C5 D5".split())
    assert sh["B2"].data_type=="n"

@pytest.mark.parametrize("bad",["=HYPERLINK(A2)","=A2+A3","=A2+B2","=SUM(A2:A3)","=Sheet2!A2","=A2/B1","=A2/0","=A2+1"])
def test_invalid(tmp_path,bad):
    with pytest.raises(ValueError):
        worker.write_office(tmp_path/"bad.xlsx",json.dumps([["Цена","Сумма"],[14,bad]]),"формулы")

@pytest.mark.parametrize("success",[True,False])
def test_visual(monkeypatch,success):
    seen=[]
    async def draft(p,text,issue):
        seen.append(issue)
        return paint.paths(["line #112233 100 100 500 500"])
    class Vision:
        supports_images=True
        async def stream(self,messages,images,**kw):
            assert images
            yield json.dumps(dict(ok=success and len(seen)==2,issue="Лишняя панель Paint"))
    monkeypatch.setattr(paint,"draft37",draft)
    job=paint.illustrate(Vision(),"Нарисуй снеговика в новом Paint")
    if success:
        assert asyncio.run(job)
        assert seen==["","Лишняя панель Paint"]
    else:
        with pytest.raises(paint.InstantError):asyncio.run(job)
        assert len(seen)==3

def test_recalculate(tmp_path):
    path=tmp_path/"budget.xlsx"
    rows=[["Месяц","Доходы","Расходы"]]+[[f"М{i}","125","25"] for i in range(3)]
    worker.write_office(path,json.dumps(rows),"формулы остатка доходы минус расходы")
    sh=load_workbook(path,data_only=True).active
    assert [sh[k].value for k in "D2 D3 D4 B5 C5 D5".split()]==[100,100,100,375,75,300]

def test_overflow(tmp_path):
    class Long(Model):
        async def stream(self,*args,**kwargs):
            yield "Контроль страницы. "*1500
    with pytest.raises(worker.Clarify,match="Вёрстка"):
        asyncio.run(file36.create(Long(),requests[2],tmp_path))
    assert not list(tmp_path.iterdir())

def test_queued_canvas(monkeypatch):
    async def case():
        s=session.Session(Config(provider="gemini"))
        s.local=False
        s.mode="drive"
        s.modes={"drive"}
        s.consent=True
        monkeypatch.setattr(session,"sys",SimpleNamespace(platform="win32"))
        async def emit(*args,**kwargs):pass
        s.emit=emit
        calls=[]
        async def run(t,*args):
            calls.append(t.id)
            s.tasks.done(t.id)
        s.run_instant=run
        s.job=asyncio.create_task(asyncio.sleep(.05))
        for _ in range(2):
            await s.receive(json.dumps(dict(type="input.text.append",data=dict(text="Нарисуй снеговика в новом Paint"))))
        assert not calls
        await asyncio.sleep(.2)
        assert calls==[1,2]
    asyncio.run(case())


def test_advanced_formulas_and_two_pass_budget(tmp_path):
    path = tmp_path / "analytics.xlsx"
    rows = [
        ["Тип", "Категория", "Сумма", "Доля"],
        ["Расход", "Аренда", 45000, "=C2/SUM($C$2:$C$5)"],
        ["Расход", "Еда", 22000, "=C3/SUM($C$2:$C$5)"],
        ["Расход", "Транспорт", 6000, "=C4/SUM($C$2:$C$5)"],
        ["Доход", "Зарплата", 120000, "=ROUND(C5/SUM($C$2:$C$5),4)"],
        ["Сводка", "Расходы", '=SUMIFS(C2:C5,A2:A5,"Расход")', '=COUNTIF(A2:A5,"Расход")'],
        ["Среднее", "Расходы", '=AVERAGEIF(A2:A5,"Расход",C2:C5)', "=ABS(C2-C3)"],
        ["Мин/Макс", "", "=MIN(C2:C5)", "=MAX(C2:C5)"],
        ["Счёт", "", '=COUNTIFS(A2:A5,"Расход",C2:C5,">=10000")', "=AVERAGE(C2:C5)"],
    ]
    worker.write_office(
        path,
        json.dumps(rows, ensure_ascii=False),
        "таблица личный бюджет доходы и расходы с формулами SUMIFS и процентами",
    )
    wb_f = load_workbook(path, data_only=False).active
    wb_v = load_workbook(path, data_only=True).active
    assert wb_f["D2"].value == "=C2/SUM($C$2:$C$5)"
    assert round(wb_v["D2"].value, 6) == round(45000 / 193000, 6)
    assert wb_v["D5"].value == 0.6218
    assert wb_v["C6"].value == 73000.0
    assert wb_v["D6"].value == 3
    assert round(wb_v["C7"].value, 2) == round(73000 / 3, 2)
    assert wb_v["D7"].value == 23000
    assert wb_v["C8"].value == 6000
    assert wb_v["D8"].value == 120000
    assert wb_v["C9"].value == 2
    assert wb_v["D9"].value == 48250.0


def test_circular_formula_rejected(tmp_path):
    rows = [["A", "B"], ["=B2", "=A2"]]
    with pytest.raises(ValueError):
        worker.write_office(tmp_path / "cycle.xlsx", json.dumps(rows), "формулы")
