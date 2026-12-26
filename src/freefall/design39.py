"""Local document themes, illustrations and page-level preflight."""
import os,re,io,shutil,subprocess,threading,tempfile
from pathlib import Path
from .voice_auto import Clarify

THEMES={
    "деловая":("142D44","086760","DFF2ED","6AE1BF"),
    "академическая":("212E52","713954","F3E9EE","FFC47A"),
    "студийная":("312054","6435A2","EEE7FA","EFACFF"),
    "петербург":("0F2342","1D4ED8","DBEAFE","EAB308"),
    "золото":("1C1917","B45309","FEF3C7","F59E0B"),
    "неон":("0B1120","0284C7","E0F2FE","38BDF8"),
    "изумруд":("062C22","059669","D1FAE5","34D399"),
    "рубин":("2D0A14","BE123C","FFE4E6","FB7185"),
}
LOCK=threading.Lock()

def preference():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local/state")/"Freefall"/"theme39.txt"

def theme(topic=""):
    if re.search(r"курсов|дипломн|реферат",topic,re.I):return "академическая"
    try:value=preference().read_text("utf8").strip()
    except OSError:value=""
    if value in THEMES:return value
    if topic:
        from .adapt51 import Adaptive
        from .art48 import choose
        palette=Adaptive().get("office."+choose(topic)+".theme")
        if palette in ("культура","природа"):return "студийная"
        if palette=="образование":return "академическая"
    return "деловая"

def handle(session,text):
    match=re.fullmatch(r"(?:запомни )?тема документов[ ,:]+(деловая|академическая|студийная)[.!?]*",text,re.I)
    if not match:return False
    file=preference()
    file.parent.mkdir(parents=True,exist_ok=True)
    file.write_text(match[1].lower(),"utf8")
    session.dialog.draft=None
    session.dialog.say("Тема сохранена · "+match[1])
    return True

def image(topic,style):
    from PIL import Image,ImageDraw
    ink,accent,pale,light=["#"+v for v in THEMES[style]]
    im=Image.new("RGB",(1200,900),ink)
    d=ImageDraw.Draw(im)
    d.ellipse((243,64,1007,828),accent)
    gold="#FFBC65"
    d.ellipse((863,85,1011,233),gold)
    if re.search(r"библиотек|учеб|школ|книг|образован|library|school|book",topic,re.I):
        for x,s,c in [(595,-1,pale),(605,1,light)]:
            d.polygon([(x,340),(x+s*380,215),(x+s*380,616),(x,752)],fill=c)
            for i in range(5):
                d.line([(x+s*62,400+i*47),(x+s*(300 if i<4 else 207),320+i*47+(30 if i==4 else 0))],fill=ink,width=11)
        d.polygon([(758,289),(828,266),(828,485),(793,458),(758,501)],fill=gold)
    elif re.search(r"эколог|растен|лес|сад|green|garden",topic,re.I):
        for x,y,z in [(600,600,1),(600,467,-1),(600,308,1)]:
            d.polygon([(x,y),(x+40*z,y-159),(x+253*z,y-200),(x+195*z,y-28)],fill=light if z==1 else pale)
        d.line((600,270,600,700),gold,18)
        d.arc((280,650,920,856),180,360,fill=pale,width=26)
    else:
        for i,col in enumerate((pale,light,gold)):
            x=220+i*256;y=481-115*i
            d.polygon([(x,y),(x+176,y-60),(x+176,660),(x,720)],fill=col)
            d.polygon([(x+176,y-60),(x+233,y-23),(x+233,697),(x+176,660)],fill="#527390")
        d.line([(174,387),(478,220),(610,251),(817,113)],fill=pale,width=18)
    data=io.BytesIO()
    im.save(data,"PNG")
    return data.getvalue()

def chart(book):
    from openpyxl.chart import BarChart,Reference
    ws=book.active
    if not 4<=ws.max_row<=50 or ws.max_column<2:return
    end=ws.max_row
    if re.search(r"итого|всего|total",str(ws.cell(end,1).value),re.I):end-=1
    cols=[j for j in range(2,ws.max_column+1) if all(type(ws.cell(i,j).value) in (float,int) for i in range(2,end+1))]
    if not cols or any(ws.cell(i,1).value is None for i in range(2,end+1)):return
    j=cols[0]
    c=BarChart()
    c.type="bar"
    c.title=str(ws.cell(1,j).value)[:60]
    c.legend=None
    c.height=max(8,min(24,end*.72))
    c.width=22
    c.add_data(Reference(ws,min_col=j,min_row=1,max_row=end),titles_from_data=True)
    c.set_categories(Reference(ws,min_col=1,min_row=2,max_row=end))
    c.series[0].graphicalProperties.solidFill=THEMES[theme()][1]
    ws.add_chart(c,"A"+str(ws.max_row+3))

def audit(stage,deck,connected):
    import pypdfium2 as pdf
    from PIL import ImageStat
    from docx import Document
    from docx.shared import Pt
    program=shutil.which("soffice") if os.name!="nt" else next((str(Path(os.environ[k])/"LibreOffice/program/soffice.com") for k in ("ProgramFiles","ProgramFiles(x86)") if k in os.environ and (Path(os.environ[k])/"LibreOffice/program/soffice.com").is_file()),None)
    if not program:return "Проверена структура. Для просмотра страниц нужен LibreOffice."
    results=[]
    for name in ("brief.docx","pitch.pptx"):
        source=stage/name
        for attempt in range(2):
            if not connected():raise InterruptedError()
            with tempfile.TemporaryDirectory() as temp:
                call=[program,"-env:UserInstallation="+(Path(temp)/"profile").as_uri(),"--headless","--norestore","--convert-to","pdf","--outdir",temp,str(source.resolve())]
                subprocess.run(call,check=True,timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                path=Path(temp)/source.with_suffix(".pdf").name
                with LOCK,pdf.PdfDocument(str(path)) as doc:
                    pages=len(doc)
                    issues=[]
                    if name.endswith("pptx") and pages!=len(deck):raise Clarify("Количество слайдов изменилось.")
                    for i,page in enumerate(doc):
                        txt=page.get_textpage()
                        content=txt.get_text_range()
                        flat=lambda s:re.sub(r"\s+","",s).casefold()
                        bitmap=page.render(scale=.7)
                        deviation=max(ImageStat.Stat(bitmap.to_pil().convert("RGB")).stddev)
                        if deviation<2 or len(content.strip())<3:issues.append(i+1)
                        if name.endswith("pptx") and any(flat(deck[i][key]) not in flat(content) for key in ("title","text")):issues.append(i+1)
                        w,h=page.get_size()
                        for n in range(txt.count_chars()):
                            if not txt.get_text_range(n,1).strip():continue
                            x,y,r,t=txt.get_charbox(n)
                            if min(x,y,w-r,h-t)<-2:issues.append(i+1);break
                        bitmap.close()
                        txt.close()
                if not issues:
                    shutil.copyfile(path,stage/path.name)
                    results.append(f"{name} · {pages} стр. · проверены растр, текст и границы"+(" после коррекции" if attempt else ""))
                    break
            if attempt:raise Clarify(f"Проверьте вёрстку {name}, страницы {sorted(set(issues))}")
            if name.endswith("docx"):
                doc=Document(source)
                doc.styles["Normal"].font.size=Pt(10)
                for p in doc.paragraphs:p.paragraph_format.space_after=Pt(4)
                doc.save(source)
            else:
                from pptx import Presentation
                doc=Presentation(source)
                for i in set(issues):
                    for shape in doc.slides[i-1].shapes:
                        if shape.has_text_frame:
                            for p in shape.text_frame.paragraphs:
                                if p.font.size:p.font.size=Pt(p.font.size.pt*.86)
                doc.save(source)
    return "\n".join(results)


def compact(path):
    from docx import Document
    from docx.shared import Pt
    doc=Document(path)
    for name in ("Normal","Heading 1","Heading 2","Title","List Bullet"):
        style=doc.styles[name]
        fmt=style.paragraph_format
        fmt.space_after=Pt(3)
        fmt.space_before=Pt(4)
        fmt.line_spacing=1.05
        if style.font.size:style.font.size=Pt(max(10,style.font.size.pt*.92))
    doc.save(path)


async def pages_review(path,provider,goal,progress):
    import pypdfium2 as pdf
    from .quality import preview,review
    with pdf.PdfDocument(str(path)) as doc:
        total=len(doc)
        if not 1<=total<=60:raise Clarify("Для полной проверки требуется от 1 до 60 страниц.")
        for start in range(0,total,3):
            frames=[]
            for i in range(start,min(start+3,total)):
                page=doc[i]
                bitmap=page.render(scale=min(2,1200/max(page.get_size())))
                try:frames.append(preview(bitmap.to_pil()))
                finally:
                    bitmap.close()
                    page.close()
            progress(f"Проверяю страницы {start+1}–{start+len(frames)} из {total}")
            issue=await review(provider,goal+" Check layout only on this subset. Ignore missing sections outside these pages.",frames)
            if issue:return total,issue
    return total,""
