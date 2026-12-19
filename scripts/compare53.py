"""Offline paired benchmark worksheet. No automation of either product."""
import csv,math,statistics
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
TASKS={
"office":("Сделай из данных expenses.csv таблицу Excel с итогом расходов и диаграммой.","В сумме 7400, значения числовые, итог пересчитывается, диаграмма использует три категории."),
"parallel":("Одновременно создай отчёт DOCX на 1 страницу и презентацию на 5 слайдов о расходах из expenses.csv.","Оба файла открываются, итог 7400 в обоих, одна страница, пять слайдов. Перекрытие работ проверь по журналу."),
"revise":("Подготовь презентацию на 10 слайдов о расходах. Через 2 секунды скажи «Сократи до 4 слайдов и добавь итог».","Четыре слайда, итог 7400, нет отдельной устаревшей версии."),
"cancel":("Параллельно создай отчёт и презентацию о расходах. Через 2 секунды отмени только презентацию.","Отчёт завершён с итогом 7400. Презентация остановлена."),
"focus":("Подготовь диаграмму расходов PNG в фоне. Одновременно печатай контрольную строку в Блокноте.","Три категории и верные значения, строка не изменилась, фокус и указатель не перехвачены."),
"voice":("Попроси длинное объяснение бюджета. Через 2 секунды после начала ответа скажи «Стоп, назови только итог».","Озвучка прервана, ответ содержит только итог 7400."),
}
FIELDS=["case","trial","product","passed","seconds","interventions","focus_losses","quality_1_5","peak_mb"]
PRODUCTS=("Freefall","Skydive")

def prepare(folder):
    folder.mkdir(exist_ok=True,parents=True)
    (folder/"expenses.csv").write_text("Категория;Расходы\nМатериалы;3500\nПечать;1400\nТранспорт;2500\n","utf-8-sig")
    (folder/"protocol.txt").write_text("Одинаковые ПК, версии приложений, исходные файлы и лимит 300 секунд. Начните каждый опыт с чистого каталога. Чередуйте порядок продуктов. Засекайте от отправки до проверенного результата или остановки. Обязательные реплики не считайте вмешательством. Успех (1) требует выполнения всех критериев. Иначе 0. Качество от 1 (непригодно) до 5 (готово к сдаче) оценивает один проверяющий. Память в МиБ для дерева процессов. Оставляйте неизвестные результаты пустыми. Заполните results.csv и запустите команду повторно.\n\n"+"\n\n".join(k+"\n"+"\n".join(v) for k,v in TASKS.items()),"utf-8-sig")
    with (folder/"results.csv").open("x",encoding="utf-8-sig",newline="") as stream:
        writer=csv.writer(stream,delimiter=";")
        writer.writerow(FIELDS)
        for k in TASKS:
            for i in range(1,4):
                for name in PRODUCTS[::1 if i%2 else -1]:writer.writerow([k,i,name]+[""]*6)

def compare(folder):
    scores={}
    with (folder/"results.csv").open(encoding="utf-8-sig",newline="") as stream:
        rows=csv.DictReader(stream,delimiter=";")
        if rows.fieldnames!=FIELDS:raise ValueError("Изменены заголовки таблицы.")
        for row in rows:
            key=row["case"],int(row["trial"]),row["product"]
            if key in scores or key[0] not in TASKS or key[1] not in (1,2,3) or key[2] not in PRODUCTS:raise ValueError(str(key))
            nums=[row[f] for f in FIELDS[3:]]
            if not all(nums):continue
            ok,sec,helped,focus,q,mb=values=[float(v.replace(",",".")) for v in nums]
            if not (all(math.isfinite(v) and v>=0 for v in values) and ok in (0,1) and 0<sec<=300 and mb>0 and q in range(1,6) and helped.is_integer() and focus.is_integer()):raise ValueError(str(key))
            scores[key]=values
    pairs=[(k,i) for k in TASKS for i in (1,2,3) if all((k,i,p) in scores for p in PRODUCTS)]
    lines=[f"Полных пар {len(pairs)} из 18. Неполные пары исключены."]
    for k in TASKS:
        for name in PRODUCTS:
            data=[scores[c,t,name] for c,t in pairs if c==k]
            if not data:continue
            successful=[r[1] for r in data if r[0]]
            timing=round(statistics.median(successful),2) if successful else "—"
            lines.append(f"{k} · {name} · успех {len(successful)}/{len(data)} · медиана успешных {timing} с · вмешательств {sum(r[2] for r in data):g} · потерь фокуса {sum(r[3] for r in data):g} · качество {statistics.mean(r[4] for r in data):.1f}/5 · максимум {max(r[5] for r in data):g} МиБ")
    return "\n".join(lines)

if __name__=="__main__":
    folder=ROOT/"Results"/"Compare53"
    if not (folder/"results.csv").exists():prepare(folder)
    report=compare(folder)
    (folder/"report.txt").write_text(report,"utf-8-sig")
    print(folder,report,sep="\n")
