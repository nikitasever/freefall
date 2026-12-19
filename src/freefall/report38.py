"""Native Word styles and editable tables for generated briefs."""
import re

PROMPT="""Write a publication-ready report in the user's language. For verbatim requests return exactly the dictated text. Otherwise begin with # and a concise title, then a short decision-focused lead, then ## section titles. Use specific evidence, constraints, a practical plan and next actions where relevant. Use - for bullets and compact Markdown pipe tables for comparisons or milestones. No surrounding code fences. Never invent results, dates, owners, figures or sources. Respect page limits, at most 180 words for one page."""
INK="163246"
ACCENT="006C67"

from . import design39

def document(body,style_name=None):
    selected=style_name or design39.theme(body[:180])
    INK,ACCENT,PALE,_=design39.THEMES[selected]
    academic=selected=="академическая"
    from docx import Document
    from docx.shared import Pt,Cm,RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    doc=Document()
    section=doc.sections[0]
    section.page_width=Cm(21)
    section.page_height=Cm(29.7)
    section.left_margin=section.right_margin=Cm(2.2)
    section.top_margin=section.bottom_margin=Cm(2.3)
    for name,size,color in [("Normal",11,INK),("Title",26,INK),("Heading 1",16,ACCENT),("Heading 2",13,INK)]:
        style=doc.styles[name]
        style.font.name="Times New Roman" if academic else "Calibri"
        style.font.size=Pt(14 if academic and name=="Normal" else size)
        style.font.color.rgb=RGBColor.from_string(color)
        style.font.bold=name!="Normal"
        fmt=style.paragraph_format
        fmt.space_after=Pt(7)
        fmt.line_spacing=1.5 if academic else 1.15
        fmt.widow_control=True
        if name!="Normal":fmt.keep_with_next=True
    title=body.strip().splitlines()[0].removeprefix("# ")[:100] if body.strip().startswith("# ") else ""
    doc.core_properties.title=title
    foot=section.footer.paragraphs[0]
    foot.paragraph_format.tab_stops.add_tab_stop(Cm(15.6))
    run=foot.add_run(title[:54]+"\t")
    run.font.size=Pt(9)
    run.font.color.rgb=RGBColor.from_string(ACCENT)
    page=OxmlElement("w:fldSimple")
    page.set(qn("w:instr"),"PAGE")
    foot._p.append(page)
    lines=body.splitlines()
    i=0
    while i<len(lines):
        line=lines[i].strip()
        i+=1
        if not line:continue
        if line.startswith("|") and line.endswith("|") and line.count("|")>=3:
            rows=[line]
            while i<len(lines) and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                rows.append(lines[i].strip())
                i+=1
            matrix=[[v.strip() for v in x[1:-1].split("|")] for x in rows if not re.fullmatch(r"[|\-: ]+",x)]
            if 1<len(matrix)<=80 and 2<=len(matrix[0])<=6 and all(len(r)==len(matrix[0]) for r in matrix):
                table=doc.add_table(rows=0,cols=len(matrix[0]))
                table.autofit=False
                for j,values in enumerate(matrix):
                    row=table.add_row()
                    props=row._tr.get_or_add_trPr()
                    if not j:props.append(OxmlElement("w:tblHeader"))
                    props.append(OxmlElement("w:cantSplit"))
                    for cell,value in zip(row.cells,values):
                        shade=OxmlElement("w:shd")
                        shade.set(qn("w:fill"),INK if not j else PALE if j%2 else "F5F8F9")
                        cell._tc.get_or_add_tcPr().append(shade)
                        p=cell.paragraphs[0]
                        p.paragraph_format.space_before=Pt(5)
                        run=p.add_run(value)
                        run.bold=not j
                        run.font.size=Pt(10)
                        run.font.color.rgb=RGBColor.from_string("FFFFFF" if not j else INK)
                continue
            line="\n".join(rows)
        style="Normal"
        for prefix,name in (("# ","Title"),("## ","Heading 1"),("### ","Heading 2"),("- ","List Bullet"),("* ","List Bullet")):
            if line.startswith(prefix):
                style=name
                line=line[len(prefix):]
                break
        p=doc.add_paragraph(style=style)
        if academic and style=="Normal":
            p.paragraph_format.first_line_indent=Cm(1.25)
            p.alignment=3
        for k,chunk in enumerate(re.split(r"\*\*([^*]+)\*\*",line)):
            r=p.add_run(chunk)
            if k%2:r.bold=True
        if i==2 and title and style=="Normal":
            for run in p.runs:
                run.font.size=Pt(13)
                run.font.color.rgb=RGBColor.from_string(ACCENT)
    return doc

BRIEF="""Create a professional project proposal in the language of the request. Return only JSON
{"title":"...", "summary":"...", "decision":"...", "steps":[{"title":"...", "action":"...", "owner":"...", "result":"...","risk":"..."}]}.
Write 3 to 6 distinct concrete phases. Title fields max 42 characters. Summary, decision and action max 135 characters each. Owner max 30 characters, a proposed role. Result max 80 characters, an acceptance criterion. Risk max 105 characters including mitigation. No markup, no pipe characters, no invented facts or citations. Distinguish proposals from results."""

def valid(data):
    def fields(row,schema):
        return isinstance(row,dict) and all(isinstance(row.get(k),str) and row[k].isprintable()
            and "|" not in row[k] and 0<len(row[k].strip())<=limit for k,limit in schema.items())
    return (fields(data,dict(title=42,summary=135,decision=135)) and isinstance(data.get("steps"),list)
            and 3<=len(data["steps"])<=6 and all(fields(r,dict(title=42,action=135,owner=30,result=80,risk=105)) for r in data["steps"])
            and len({r["title"].casefold() for r in data["steps"]})==len(data["steps"]))

def publish(data,root,connected=lambda:True):
    from .project25 import slides
    from docx import Document
    from openpyxl import Workbook,load_workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from pathlib import Path
    import tempfile,uuid
    if not valid(data):raise ValueError("Invalid project")
    selected=design39.theme(data["title"])
    INK,ACCENT,PALE,_=design39.THEMES[selected]
    steps=data["steps"]
    ru=bool(re.search("[а-яё]",data["title"]+data["summary"],re.I))
    names=["Этап","Предлагаемая роль","Критерий готовности","Действие","Риск и меры","Следующий шаг"] if ru else ["Phase","Proposed role","Acceptance criteria","Action","Risk and response","Next step"]
    lines=["# "+data["title"],data["summary"],"## "+names[5],data["decision"],"|"+"|".join(names[:3])+"|"]
    lines+=["|{title}|{owner}|{result}|".format(**r) for r in steps]
    deck=[dict(title=data["title"],text=data["summary"])]
    book=Workbook()
    ws=book.active
    ws.title="План" if ru else "Plan"
    ws.sheet_view.showGridLines=False
    ws.freeze_panes="B2"
    for col,w in zip("ABCDE",(28,24,36,52,44)):ws.column_dimensions[col].width=w
    ws.append(names[:5])
    for n,r in enumerate(steps,1):
        lines.extend([f"## {n:02}   "+r["title"],r["action"],"**"+names[4]+"**   "+r["risk"]])
        deck.append(dict(title=r["title"],text=r["action"],owner=r["owner"],result=r["result"]))
        ws.append([r[k] for k in ("title","owner","result","action","risk")])
    deck.append(dict(title=names[5],text=data["decision"]))
    ws.auto_filter.ref=ws.dimensions
    for i,row in enumerate(ws,1):
        ws.row_dimensions[i].height=36 if i==1 else 84
        for c in row:
            c.data_type="s"
            c.font=Font(name="Calibri",size=11,bold=i==1 or c.column==1,color="FFFFFF" if i==1 else INK)
            c.fill=PatternFill("solid",fgColor=INK if i==1 else PALE if i%2==0 else "F6F8F9")
            c.alignment=Alignment(wrap_text=True,vertical="center",indent=1)
    root.mkdir(exist_ok=True,parents=True)
    from .file36 import TOKEN
    dest=root/("office-"+(TOKEN.get() or uuid.uuid4().hex[:12]))
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage=Path(tmp)/"ready"
        stage.mkdir()
        document("\n".join(lines),selected).save(stage/"brief.docx")
        (stage/"pitch.pptx").write_bytes(slides(deck,design39.image(data["title"],selected),selected))
        book.save(stage/"plan.xlsx")
        if len(Document(stage/"brief.docx").tables[0].rows)!=len(steps)+1 or load_workbook(stage/"plan.xlsx").active.max_row!=len(steps)+1:
            raise ValueError("Failed project validation")
        if not connected():raise InterruptedError()
        verdict=design39.audit(stage,deck,connected)
        (stage/"layout.txt").write_text(verdict,"utf8")
        if not connected():raise InterruptedError()
        stage.rename(dest)
    return dest

async def generate(provider,topic,root,connected=lambda:True):
    from .isolated import ask,unpack
    from .voice_auto import Clarify
    from .desktop10 import SECRET
    import asyncio
    if SECRET.search(topic) or not topic.strip():raise Clarify("Нужна тема без секретных данных.")
    for _ in range(2):
        try:
            data=unpack(await ask(provider,BRIEF,topic))
        except ValueError:
            continue
        if valid(data):
            dest=await asyncio.to_thread(publish,data,root,connected)
            return (dest/"layout.txt").read_text("utf8")+" · Results/"+dest.name
    raise Clarify("Модель не подготовила согласованный план проекта.")
