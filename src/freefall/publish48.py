"""Editable layouts for slides and academic manuscripts."""
import io,math,re,textwrap
from .art48 import PALETTES,art
from .voice_auto import Clarify

def layout(data,attempt=0):
    width=38-3*attempt
    rows=[]
    for s in data["sections"]:
        source=s.get("slide") or s["text"]
        chunks=[]
        for para in source.splitlines():
            if para.strip():chunks.extend(textwrap.wrap(para,width=width,break_on_hyphens=False))
        size=6-attempt
        for start in range(0,len(chunks),size):
            lines=chunks[start:start+size]
            rows.append(dict(title=s["title"],text="\n".join(lines),notes=s.get("notes") or (s["text"] if s.get("slide") else " ".join(lines))))
    if len(rows)>80:raise Clarify("Слишком много текста. Задайте тезисы slide для разделов.")
    return rows

def deck(stage,data,attempt=0):
    from pptx import Presentation
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_AUTO_SIZE
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE,XL_LEGEND_POSITION
    from .dashboard48 import matrix
    paperbook=Presentation()
    paperbook.slide_width=Inches(13+1/3)
    paperbook.slide_height=Inches(7.5)
    ink,main,paper,light,warm=PALETTES[data["theme"]]
    slides=layout(data,attempt)
    count=len(slides)+1+bool(data["rows"])
    expected=[]
    def new(background,note):
        slide=paperbook.slides.add_slide(paperbook.slide_layouts[6])
        fill=slide.background.fill;fill.solid();fill.fore_color.rgb=RGBColor.from_string(background)
        slide.notes_slide.notes_text_frame.text=note
        expected.append([])
        return slide
    def box(page,x,y,w,h,body,sz,color,bold=False):
        if not body:return
        from PIL import ImageFont
        initial=sz
        while sz>=11:
            try:font=ImageFont.truetype("arialbd.ttf" if bold else "arial.ttf",sz)
            except OSError:
                try:font=ImageFont.truetype("LiberationSans-"+("Bold" if bold else "Regular")+".ttf",sz)
                except OSError:break
            lines=0
            for line in body.splitlines():
                lines+=1
                current=""
                for part in line.split():
                    test=(current+" "+part).strip()
                    if font.getlength(test)>w*70 and current:
                        current=part
                        lines+=1
                    else:current=test
                    if font.getlength(current)>w*70:
                        lines+=math.ceil(font.getlength(current)/(w*70))-1
                        current=""
            if lines*sz*1.32<=h*72:break
            sz-=1
        if initial!=sz:data.setdefault("_fixes",[]).append(f"Слайд {len(expected)} · размер шрифта {initial} → {sz} пт")
        frame=page.shapes.add_textbox(*map(Inches,[x,y,w,h])).text_frame
        frame.auto_size=MSO_AUTO_SIZE.NONE
        frame.word_wrap=True
        frame.margin_left=frame.margin_right=frame.margin_top=frame.margin_bottom=0
        frame.text=body
        for p in frame.paragraphs:
            p.space_after=Pt(0)
            p.line_spacing=1.09
            p.font.name="Arial";p.font.size=Pt(sz);p.font.bold=bold
            p.font.color.rgb=RGBColor.from_string(color)
        expected[-1].append(body)
    def header(page,num,x,color):
        box(page,x,.5,5,.34,f'{num:02d} / {count:02d}     {data["theme"].upper()}',12,color,True)
    def picture(page,variant,x):
        dest=stage/f"illustration-{variant+1}.png"
        if not dest.exists():dest.write_bytes(art(data["title"],data["theme"],variant))
        from PIL import Image,ImageOps
        with Image.open(dest) as im:
            b=io.BytesIO()
            ImageOps.fit(im,(820,1000)).save(b,"PNG")
        page.shapes.add_picture(io.BytesIO(b.getvalue()),Inches(x),0,Inches(6.15),Inches(7.5))
    cover=new(ink,data.get("subtitle") or data["title"])
    picture(cover,0,13+1/3-6.15)
    header(cover,1,.65,light)
    title=data["title"]
    box(cover,.65,1.56,6.04,3.8,title,(40 if len(title)<42 else 32 if len(title)<68 else 25)-3*attempt,"FFFFFF",True)
    box(cover,.65,5.75,5.96,1.42,data.get("subtitle",""),16-2*attempt,light)
    for i,slide in enumerate(slides,2):
        dark=i%4==0
        page=new(ink if dark else paper,slide["notes"])
        col="FFFFFF" if dark else ink
        accent=light if dark else main
        sz=30 if len(slide["title"])<=47 else 24
        if i%3==0:
            picture(page,i%5,0)
            header(page,i,6.75,accent)
            box(page,6.75,1.32,5.95,2.1,slide["title"],sz-3*attempt,col,True)
            box(page,6.75,3.72,5.92,3.43,slide["text"],18-2*attempt,col)
        elif i%3==1:
            header(page,i,.72,accent)
            box(page,.72,1.62,5.12,4.7,slide["title"],sz+4-3*attempt,col,True)
            box(page,6.32,1.74,6.33,4.98,slide["text"],20-2*attempt,col)
        else:
            header(page,i,.72,accent)
            box(page,.72,1.24,11.8,1.73,slide["title"],34-3*attempt,col,True)
            box(page,.72,3.15,10.2,3.98,slide["text"],23-2*attempt,col)
    if data["rows"]:
        rows=data["rows"]
        groups=matrix(rows)[1]
        page=new(paper,"Суммы по всем периодам. Подробные значения и фильтр находятся в таблице Excel.")
        header(page,count,.72,main)
        box(page,.72,1.14,11.85,.85,"План и факт по категориям",32,ink,True)
        cd=CategoryChartData()
        cd.categories=groups
        for label,j in (("План",2),("Факт",3)):
            cd.add_series(label,[sum(r[j] for r in rows if r[1]==g) for g in groups])
        chart=page.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED,Inches(.65),Inches(2),Inches(12),Inches(4.78),cd).chart
        chart.has_legend=True
        chart.legend.position=XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout=False
        chart.font.size=Pt(12 if len(groups)<10 else 9)
        for series,color in zip(chart.series,(warm,main)):
            series.format.fill.solid()
            series.format.fill.fore_color.rgb=RGBColor.from_string(color)
        box(page,.72,6.92,11.85,.42,"Все периоды  ·  "+data.get("unit","ед."),13,main)
    paperbook.save(stage/"pitch.pptx")
    return expected

def academic(stage,data,rules,kind):
    from docx import Document
    from docx.shared import Mm,Pt,RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    doc=Document()
    sec=doc.sections[0]
    sec.page_width=Mm(210);sec.page_height=Mm(297)
    for name in ("left","right","top","bottom"):
        setattr(sec,name+"_margin",Mm(rules[name]))
    sec.different_first_page_header_footer=True
    sec.footer_distance=Mm(min(10,rules["bottom"]/2))
    def field(p,code):
        item=OxmlElement("w:fldSimple")
        item.set(qn("w:instr"),code)
        p._p.append(item)
    foot=sec.footer.paragraphs[0]
    foot.alignment=Align.CENTER
    field(foot,"PAGE")
    normal=doc.styles["Normal"]
    normal.font.name=rules["font"]
    normal.font.size=Pt(rules["size"])
    fmt=normal.paragraph_format
    fmt.space_after=fmt.space_before=Pt(0)
    fmt.line_spacing=rules["spacing"]
    fmt.widow_control=True
    fmt.alignment=Align.JUSTIFY
    fmt.first_line_indent=Mm(rules["indent"])
    heading=doc.styles["Heading 1"]
    heading.font.name=rules["font"];heading.font.size=Pt(rules["size"]+2)
    heading.font.color.rgb=RGBColor.from_string("000000");heading.font.bold=True
    hf=heading.paragraph_format
    hf.alignment=Align.CENTER;hf.keep_with_next=True
    hf.space_after=Pt(12);hf.space_before=Pt(0)
    hf.first_line_indent=Mm(0)
    def plain(text,alignment=Align.CENTER,gap=0,bold=False):
        p=doc.add_paragraph()
        p.paragraph_format.first_line_indent=Mm(0)
        p.paragraph_format.space_before=Pt(gap)
        p.alignment=alignment
        p.add_run(text).bold=bold
        return p
    meta=data.get("academic",{})
    plain(meta.get("institution",""),bold=True)
    plain(meta.get("department",""))
    plain(kind.upper(),gap=60,bold=True)
    plain(data["title"],gap=14,bold=True)
    plain(meta.get("author",""),Align.RIGHT,48)
    plain(meta.get("supervisor",""),Align.RIGHT)
    plain(meta.get("place",""),gap=60)
    doc.add_page_break()
    plain("Содержание",bold=True)
    sections=[(s["title"],s["text"],False) for s in data["sections"]]
    refs=data.get("references",[])
    if refs:sections.append(("Список источников","\n".join(f"{n}. {v}" for n,v in enumerate(refs,1)),True))
    for n,(title,_,_) in enumerate(sections):
        p=plain(title,Align.LEFT)
        from docx.enum.text import WD_TAB_ALIGNMENT,WD_TAB_LEADER
        p.paragraph_format.tab_stops.add_tab_stop(Mm(209-rules["left"]-rules["right"]),WD_TAB_ALIGNMENT.RIGHT,WD_TAB_LEADER.DOTS)
        p.add_run("\t")
        field(p,f"PAGEREF section{n} \\h")
    for n,(title,body,ref) in enumerate(sections):
        p=doc.add_heading(title,1)
        p.paragraph_format.page_break_before=bool(n==0 or rules["new_page"] or ref)
        start=OxmlElement("w:bookmarkStart")
        start.set(qn("w:id"),str(n+1));start.set(qn("w:name"),f"section{n}")
        end=OxmlElement("w:bookmarkEnd");end.set(qn("w:id"),str(n+1))
        p._p.insert(1,start);p._p.append(end)
        for line in body.splitlines():
            if line.strip():
                para=doc.add_paragraph(line.strip())
                if ref:para.paragraph_format.first_line_indent=Mm(0)
    auto=OxmlElement("w:updateFields");auto.set(qn("w:val"),"true")
    doc.settings.element.append(auto)
    doc.save(stage/"brief.docx")
