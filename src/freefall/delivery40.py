"""Generate and validate materials from the tested code."""
import json,os,zipfile
from . import design39,report38
from .isolated import unpack
from .voice_auto import Clarify
from .desktop10 import SECRET

FORMAT="""DOC40. Read actual code in this directory. Return only JSON in the user's language.
{"title":"app title","summary":"what works","run":"concrete launch instructions","usage":"one usage example","limits":"limitations","pages":[{"title":"...","text":"...","source":"exact changed file","speech":"spoken explanation"}]}
Provide 3 to 5 pages. All titles 1-42 chars, summary and page text 1-130 chars.
Each speech 40-600 chars, run/usage/limits 1-700 chars. Plain text, no markup or control characters.
Use only capabilities evidenced by implementation. Reference a listed source on each page. No invented user metrics."""

async def documentation(cfg,client,folder,goal,files,count,report,agent):
    request=FORMAT+json.dumps(dict(goal=goal,files=files,tests=count),ensure_ascii=False)
    for _ in range(2):
        try:
            body=await agent(cfg,client,folder,request,report)
            data=unpack(body)
            def field(row,k,n,minimum=1):
                v=row[k]
                return isinstance(v,str) and v.isprintable() and minimum<=len(v.strip())<=n
            pages=data["pages"]
            if (isinstance(pages,list) and 3<=len(pages)<=5 and field(data,"title",42) and field(data,"summary",130)
                and all(field(data,k,700) for k in ("run","usage","limits"))
                and all(field(p,"title",42) and field(p,"text",130) and field(p,"speech",600,40) and p["source"] in files for p in pages)
                and not SECRET.search(body)):
                return data
        except (ValueError,TypeError,KeyError):pass
    raise Clarify("Не удалось подтвердить структуру документации и ссылки на файлы.")

def materials(job,data,files,count,report):
    from docx import Document
    from pptx import Presentation
    from pptx.util import Inches
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from openpyxl import Workbook,load_workbook
    from .project25 import slides
    stage=job/"materials"
    stage.mkdir()
    content=["# "+data["title"],data["summary"],"## Запуск",data["run"],"## Пример",data["usage"]]
    deck=[dict(title=data["title"],text=data["summary"])]
    notes=[data["summary"]+" "+data["usage"]]
    for p in data["pages"]:
        content+=["## "+p["title"],p["text"],p["speech"],"**Исходный файл**   "+p["source"]]
        deck.append(dict(title=p["title"],text=p["text"]))
        notes.append(p["speech"])
    kind=data.get("profile47","python")
    run_hint="python -m unittest discover -v" if kind=="python" else ("release/site/index.html · release/screens" if kind in ("react","typescript","javascript") else "release/app · .NET 8")
    proof=f"Профиль {kind}. Пройдено проверок — {count}. Изменено или добавлено файлов — {len(files)}."
    content+=["## Проверка",proof,run_hint,"## Ограничения",data["limits"]]
    markdown="\n".join(content)
    (stage/"README.md").write_text(markdown,"utf8")
    brief=report38.document(markdown)
    screens=job/"release"/"screens"
    if screens.is_dir():
        from docx.shared import Inches as WordInches
        brief.add_page_break()
        brief.add_heading("Интерфейс в браузере",level=1)
        brief.add_paragraph("До действия · 1366 × 768")
        brief.add_picture(str(screens/"1366-start.png"),width=WordInches(5.65))
        brief.add_paragraph("После действия · 1366 × 768")
        brief.add_picture(str(screens/"1366-end.png"),width=WordInches(5.65))
        deck.append(dict(title="Интерфейс",text="1366 × 768 и 390 × 844"))
        notes.append("Оба снимка получены при проверке одного сценария на двух размерах экрана.")
    brief.save(stage/"brief.docx")
    deck.append(dict(title="Результаты проверки",text=proof))
    notes.append(proof+" Ограничения. "+data["limits"])
    ppt=Presentation(__import__("io").BytesIO(slides(deck,design39.image(data["title"],design39.theme()))))
    for page,note in zip(ppt.slides,notes,strict=True):
        page.notes_slide.notes_text_frame.text=note
    if screens.is_dir():
        demo=ppt.slides[-2]
        from pptx.util import Pt
        for shape in demo.shapes:
            if shape.has_text_frame and shape.text in (deck[-2]["title"],deck[-2]["text"]):
                shape.left=Inches(.85 if shape.text==deck[-2]["title"] else 5.2)
                shape.top=Inches(1.38)
                shape.width=Inches(4.2)
                shape.height=Inches(.55)
                shape.text_frame.paragraphs[0].font.size=Pt(19)
        demo.shapes.add_picture(str(screens/"1366-end.png"),Inches(1.5),Inches(2.15),width=Inches(8.35))
        demo.shapes.add_picture(str(screens/"390-end.png"),Inches(10.2),Inches(2.15),height=Inches(4.7))
    last=ppt.slides[-1]
    for shape in last.shapes:
        if shape.has_text_frame and shape.text in (proof,"Результаты проверки"):
            shape.width=Inches(5.5)
    stats={}
    book=Workbook()
    ws=book.active
    ws.title="Изменения"
    ws.append(["Файл","Строк в итоговой версии"])
    ws.column_dimensions["A"].width=60
    ws.column_dimensions["B"].width=32
    ws.freeze_panes="A2"
    for k in files:
        n=len((job/"project"/k).read_bytes().splitlines())
        ws.append([k,n])
        ws.cell(ws.max_row,1).data_type="s"
        category="Тесты" if k=="TestApp.cs" or k.split("/")[-1].startswith("test_") or "tests" in k.split("/") else "Реализация" if k.endswith((".py",".js",".tsx",".ts",".css",".cs")) else "Прочее"
        stats[category]=stats.get(category,0)+n
    ws.freeze_panes="B2"
    ws.auto_filter.ref=ws.dimensions
    design39.chart(book)
    book.save(stage/"changes.xlsx")
    chart=CategoryChartData()
    chart.categories=list(stats)
    chart.add_series("Строк в изменённых файлах",list(stats.values()))
    plot=last.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED,Inches(6.7),Inches(2),Inches(5.8),Inches(3.9),chart).chart
    from pptx.dml.color import RGBColor
    plot.chart_title.text_frame.text="Строк в изменённых файлах"
    plot.font.color.rgb=RGBColor.from_string("FFFFFF")
    plot.series[0].format.fill.solid()
    plot.series[0].format.fill.fore_color.rgb=RGBColor.from_string("68D6C1")
    plot.plots[0].has_data_labels=True
    ppt.save(stage/"pitch.pptx")
    (stage/"speech.txt").write_text("\n\n".join(f"{i}. {r['title']}\n{note}" for i,(r,note) in enumerate(zip(deck,notes),1)),"utf8")
    if len(load_workbook(stage/"changes.xlsx").active["A"])!=len(files)+1:raise Clarify("Ошибка ведомости")
    checked=Presentation(stage/"pitch.pptx")
    if not any(shape.has_chart for shape in checked.slides[-1].shapes):raise Clarify("Нет диаграммы")
    for slide,note in zip(checked.slides,notes,strict=True):
        if slide.notes_slide.notes_text_frame.text!=note:raise Clarify("Ошибка заметок")
    if not all(k in "\n".join(p.text for p in Document(stage/"brief.docx").paragraphs) for k in [data["title"],proof]):
        raise Clarify("Ошибка отчёта")
    verdict=design39.audit(stage,deck,lambda:True)
    (stage/"layout.txt").write_text(verdict,"utf8")
    for ext in ("docx","pptx","xlsx"):
        with zipfile.ZipFile(next(stage.glob("*."+ext))) as z:
            if z.testzip():raise Clarify("Повреждение пакета Office")
