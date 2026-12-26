"""Creative projects. Only new files and fixed headless renderers, no desktop input."""
import asyncio
import io
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

from PIL import Image, ImageChops, ImageDraw
from . import editor24, paint, quality
from .isolated import ask, unpack
from .desktop10 import SECRET
from .voice_auto import Clarify

DRAW = r"(?:нарисуй|изобрази|создай рисунок|сделай иллюстрацию)"
from .file36 import CREATE,MOD
DECK = CREATE+r" "+MOD+r"презентаци(?:ю|и)"
JOIN = r"[,;]?\s+(?:и |а )?(?:(?:параллельно|одновременно|затем|потом) )?"
PLAN = """Write original, substantive, presentation-ready slide copy in the user's language. Return a JSON array ONLY.
Each slide object must include:
  - "title": clear compelling title (<= 80 characters)
  - "text": concise lead or subtitle (<= 240 characters)
And you are encouraged to add rich structure where helpful:
  - "kicker": short uppercase section label (<= 28 chars, e.g. "ИСТОРИЯ", "АРХИТЕКТУРА", "ИТОГИ")
  - "layout": one of "hero" (first slide), "bullets", "cards", or "closing" (last slide)
  - "bullets": 3-5 informative bullet points (each 40-200 chars; concrete facts, examples, takeaways — NOT generic filler)
  - "cards": 2-3 objects {"heading": "<=40 chars", "body": "<=180 chars"} (great for comparisons, landmarks, eras, pillars)
First slide should be "hero" (title + rich subtitle). Last slide should be "closing" (summary + key takeaways).
Mix "bullets" and "cards" across middle slides for visual variety.
No invented statistics, fake URLs, Markdown, code, or external actions. Respect the requested slide count."""
from .everyday30 import SPEECH
LABEL = {"speech":"текст выступления","art":"рисунок","deck":"презентация"}


def parse(text):
    source=text
    text=re.sub(r"^(?:фоном|проект|/project)[, :]+","",text.strip().rstrip(".!?"),flags=re.I)
    parts=re.split(JOIN+r"(?=(?:"+DRAW+"|"+DECK+"|"+SPEECH+r")\b)",text,flags=re.I)
    jobs={}
    for part in parts:
        art=re.fullmatch(DRAW+r" (.+)",part,re.I)
        deck=re.fullmatch(DECK+r"(?: (.+))?",part,re.I)
        speech=re.fullmatch(SPEECH+r"(?: (.+))?",part,re.I)
        if not art and not deck and not speech:
            return None
        name="art" if art else "deck" if deck else "speech"
        if name in jobs:
            raise Clarify("Одна задача каждого типа на проект.")
        jobs[name]=(art or deck or speech)[1] or ""
    if "deck" not in jobs and "speech" not in jobs and not re.search(r"^(?:фоном|проект|/project)\b",source,re.I):
        return None
    if any(re.search(r"\b(?:параллельно|затем|потом|одновременно)\s+(?:создай|сделай|открой|запусти|сохрани|подготовь|составь|найди|напиши)\b",v,re.I) for v in jobs.values()):
        return None
    if not any(jobs.values()):
        raise Clarify("Уточните тему презентации.")
    if SECRET.search(text) or re.search(r"\b(?:отправь|удали|опубликуй|перезапиши|замени файл|открой)\b",text,re.I):
        raise Clarify("Проект создаёт только новые файлы. Уточните задание без секретных данных и внешних действий.")
    if "speech" in jobs and not jobs["speech"]:
        jobs["speech"]=" ".join(jobs[k] for k in ("art","deck") if jobs.get(k))
    if "deck" in jobs and not jobs["deck"] and "art" not in jobs:
        jobs["deck"]=jobs.get("speech","")
    return jobs


def slide_count(topic):
    words="ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать".split()
    m=re.search(r"\b(\d+|"+"|".join(words)+r")\s+слайд\w*",topic,re.I)
    n=5 if not m else int(m[1]) if m[1].isdigit() else words.index(m[1].lower())
    if not 2<=n<=12:
        raise Clarify("Допустимо от 2 до 12 слайдов.")
    return n


async def outline(provider,topic,*,exclude_titles=(),count=None):
    n=int(count) if count is not None else slide_count(topic)
    if not 2<=n<=12:
        raise Clarify("Допустимо от 2 до 12 слайдов.")
    prompt=PLAN+f" Exactly {n} slides."
    if exclude_titles:
        joined="; ".join(str(x)[:80] for x in exclude_titles[:16])
        prompt+=f" Do NOT repeat these existing slide titles/topics: {joined}. Continue naturally with new angles, deeper facts, and fresh layouts (skip hero cover; make the last slide closing only if appropriate)."
    valid_layouts={"hero","bullets","cards","closing"}
    tokens=6500 if n>=7 else 4000
    last_err=""
    for attempt in range(3):
        try:
            cur_prompt=prompt if not last_err else (
                prompt+f"\nFix previous error ({last_err}). Output STRICT valid RFC 8259 JSON array only."
            )
            raw=await ask(provider,cur_prompt,topic,tokens=tokens)
            rows=unpack(raw)
            if not (isinstance(rows,list) and len(rows)==n):
                last_err=f"expected array of {n} slides"
                continue
            cleaned=[]
            seen=set()
            ok=True
            for row in rows:
                if not isinstance(row,dict):
                    ok=False; last_err="slide is not an object"; break
                title=" ".join(str(row.get("title","")).split())
                text=" ".join(str(row.get("text","")).split())
                if attempt==2:
                    title=title[:90]
                    text=text[:320]
                if not (0<len(title)<=90 and 0<len(text)<=320):
                    ok=False; last_err="title/text length out of range"; break
                tk=title.casefold()
                if tk in seen:
                    ok=False; last_err="duplicate slide title"; break
                seen.add(tk)
                item={"title":title,"text":text}
                kicker=" ".join(str(row.get("kicker","")).split())
                if kicker and len(kicker)<=40:
                    item["kicker"]=kicker
                layout=str(row.get("layout","")).strip().lower()
                if layout in valid_layouts:
                    item["layout"]=layout
                bullets=row.get("bullets")
                if isinstance(bullets,list):
                    b=[" ".join(str(x).split())[:260] for x in bullets if isinstance(x,str) and str(x).strip()]
                    if b:
                        item["bullets"]=b[:5]
                cards=row.get("cards")
                if isinstance(cards,list):
                    c=[]
                    for card in cards[:3]:
                        if isinstance(card,dict):
                            h=" ".join(str(card.get("heading","")).split())[:56]
                            body=" ".join(str(card.get("body","")).split())[:240]
                            if h and body:
                                c.append({"heading":h,"body":body})
                    if len(c)>=2:
                        item["cards"]=c
                for extra in ("owner","result"):
                    if isinstance(row.get(extra),str) and row[extra].strip():
                        item[extra]=row[extra].strip()
                cleaned.append(item)
            if ok and len(cleaned)==n:
                return cleaned
        except ValueError as exc:
            last_err=str(exc)[:80]
    raise Clarify("Не удалось получить подходящие заголовки и текст слайдов.")


def _render_slide(doc, row, index, total, image, style_name, *, allow_hero=True):
    from .design39 import THEMES
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_AUTO_SIZE

    navy,green,pale,light=THEMES[style_name]
    layout=row.get("layout")
    if not layout:
        if allow_hero and index==0:
            layout="hero"
        elif total>2 and index==total-1:
            layout="closing"
        elif row.get("cards"):
            layout="cards"
        elif row.get("bullets"):
            layout="bullets"
        else:
            layout="plain"
    dark=layout in ("hero","closing")
    page=doc.slides.add_slide(doc.slide_layouts[6])
    bg=page.background.fill
    bg.solid()
    bg.fore_color.rgb=RGBColor.from_string(navy if dark else "F7F8FA")
    ink="FFFFFF" if dark else "0F172A"
    muted="CBD5E1" if dark else "334155"
    accent=light if dark else green

    def box(x,y,w,h,body,size,color,bold=False):
        shape=page.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
        frame=shape.text_frame
        frame.word_wrap=True
        frame.auto_size=MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        frame.margin_left=Inches(0.04)
        frame.margin_right=Inches(0.04)
        frame.margin_top=Inches(0.02)
        frame.margin_bottom=Inches(0.02)
        frame.text=body
        p=frame.paragraphs[0]
        p.font.name="Segoe UI"
        p.font.size=Pt(size)
        p.font.bold=bold
        p.font.color.rgb=RGBColor.from_string(color)
        return shape

    def rect(x,y,w,h,fill_hex,border_hex=None):
        sh=page.shapes.add_shape(MSO_SHAPE.RECTANGLE,Inches(x),Inches(y),Inches(w),Inches(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb=RGBColor.from_string(fill_hex)
        if border_hex:
            sh.line.color.rgb=RGBColor.from_string(border_hex)
            sh.line.width=Pt(1)
        else:
            sh.line.fill.background()
        return sh

    # Subtle top progress bar & counter + kicker
    rect(0,0,13.333,0.08,accent)
    kicker=row.get("kicker") or ""
    tag=f"{index+1:02}  /  {total:02}" + (f"   ·   {kicker.upper()}" if kicker else "")
    box(.74,.38,9.5,.45,tag,12,accent,True)
    rect(.74,.92,11.85*(index+1)/max(1,total),.04,accent)

    owner_band=bool(row.get("owner") and row.get("result"))
    if owner_band:
        rect(.74,6.05,11.85,.95,pale)
        box(.96,6.18,3.45,.7,row["owner"],14,accent,True)
        box(4.65,6.18,7.7,.7,row["result"],14,ink)

    # HERO cover slide
    if layout=="hero":
        illustration=bool(image)
        w=5.95 if illustration else 11.45
        box(.74,1.65,w,2.35,row["title"],42 if illustration else 48,ink,True)
        rect(.74,4.15,1.6,.07,accent)
        box(.74,4.45,w,1.8,row["text"],19 if illustration else 22,muted)
        if illustration:
            page.shapes.add_picture(io.BytesIO(image),Inches(7.05),Inches(1.55),width=Inches(5.55))
        return

    # CARDS layout (2-3 crisp equal-width cards)
    cards=row.get("cards") or []
    if layout=="cards" and len(cards)>=2:
        box(.74,1.18,11.85,1.0,row["title"],30,ink,True)
        box(.74,2.10,11.85,.7,row["text"],16,muted)
        n=len(cards)
        gap=0.35
        cw=(11.85-gap*(n-1))/n
        ch=2.95 if owner_band else 3.75
        for ci,card in enumerate(cards):
            cx=.74+ci*(cw+gap)
            rect(cx,2.95,cw,ch,"FFFFFF","DCE3EE")
            rect(cx,2.95,cw,.08,green if ci%2==0 else navy)
            box(cx+.26,3.20,cw-.52,.75,card["heading"],18,"0F172A",True)
            box(cx+.26,3.98,cw-.52,ch-1.22,card["body"],14,"334155")
        return

    # BULLETS / CLOSING layout
    bullets=row.get("bullets") or []
    if bullets:
        box(.74,1.18,11.85,.95,row["title"],30 if not dark else 34,ink,True)
        box(.74,2.08,11.85,.72,row["text"],16,muted)
        top=2.95
        avail=2.95 if owner_band else 3.95
        gap=0.14
        row_h=min(0.82,(avail-gap*(len(bullets)-1))/len(bullets))
        card_fill="1B2840" if dark else "FFFFFF"
        card_border="2E4163" if dark else "E2E8F0"
        text_col="F1F5F9" if dark else "1E293B"
        for bi,item in enumerate(bullets):
            ry=top+bi*(row_h+gap)
            rect(.74,ry,11.85,row_h,card_fill,card_border)
            rect(.74,ry,.10,row_h,accent)
            box(1.06,ry+0.08,11.3,row_h-0.16,item,15 if len(bullets)>=4 else 16,text_col)
        return

    # Legacy plain/split slide fallback (100% compatible with {"title","text"} rows)
    if not dark and 0<index<total-1 and index%2:
        rect(.74,1.85,.09,3.8,accent)
        box(1.08,1.75,4.85,4.4,row["title"],32,ink,True)
        box(6.28,1.85,6.2,4.45,row["text"],21,muted)
    else:
        box(.74,1.78,11.55,1.85,row["title"],38,ink,True)
        box(.74,3.85,11.55,1.95 if owner_band else 2.65,row["text"],21,muted)


def slides(rows,image,style_name=None):
    from .design39 import theme
    from pptx import Presentation
    from pptx.util import Inches
    style=style_name or theme()
    doc=Presentation()
    doc.slide_width=Inches(13.333)
    doc.slide_height=Inches(7.5)
    for i,row in enumerate(rows):
        _render_slide(doc,row,i,len(rows),image if i==0 else None,style,allow_hero=True)
    data=io.BytesIO()
    doc.save(data)
    reopened=Presentation(io.BytesIO(data.getvalue()))
    if len(reopened.slides)!=len(rows):
        raise Clarify("Проверка презентации не пройдена.")
    for page,row in zip(reopened.slides,rows):
        blob="\n".join(s.text for s in page.shapes if s.has_text_frame and s.text)
        if row["title"] not in blob or row["text"] not in blob:
            raise Clarify("Проверка презентации не пройдена.")
    return data.getvalue()


def append_slides_to_pptx(existing_bytes,new_rows,style_name=None):
    """Append newly rendered rich slides to an existing PPTX without losing prior slides."""
    from .design39 import theme
    from pptx import Presentation
    style=style_name or theme()
    doc=Presentation(io.BytesIO(existing_bytes))
    base=len(doc.slides)
    total=base+len(new_rows)
    for i,row in enumerate(new_rows):
        _render_slide(doc,row,base+i,total,None,style,allow_hero=False)
    data=io.BytesIO()
    doc.save(data)
    reopened=Presentation(io.BytesIO(data.getvalue()))
    if len(reopened.slides)!=total:
        raise Clarify("Не удалось проверить обновлённую презентацию.")
    return data.getvalue(),total


def executable():
    if os.name=="nt":
        return next((p for key in ("ProgramW6432","ProgramFiles") if os.getenv(key)
            and (p:=Path(os.environ[key])/"Inkscape/bin/inkscape.com").is_file()),None)
    return Path("/usr/bin/inkscape") if Path("/usr/bin/inkscape").is_file() else None


async def raster(plan,folder,svg):
    renderer=executable()
    if renderer:
        path=folder/"preview.png"
        try:
            proc=await asyncio.create_subprocess_exec(str(renderer),"--batch-process",str(svg),
                "--export-background=white","--export-background-opacity=1","--export-filename="+str(path),
                stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL,
                creationflags=0x08000000 if os.name=="nt" else 0)
            try:
                if await asyncio.wait_for(proc.wait(),25)==0:
                    with Image.open(path) as im:
                        if im.size==(961,721):
                            return im.convert("RGB"),"Inkscape"
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
        except (OSError,asyncio.TimeoutError):
            pass
    image=Image.new("RGB",(961,721),"white")
    for color,points in plan:
        ImageDraw.Draw(image).line(points,fill="#"+color,width=3,joint="curve")
    return image,"Pillow"


async def artwork(provider,topic,report):
    issue=""
    for attempt in range(3):
        report("Планирую штрихи" if not attempt else "Исправляю рисунок · "+issue[:90])
        try:
            plan=paint.finish_plan(await paint.generate(provider,topic+("\nИсправь: "+issue if issue else "")),topic)
        except (paint.InstantError,ValueError):
            issue="Используй допустимые фигуры и координаты."
            continue
        with tempfile.TemporaryDirectory() as name:
            folder=Path(name)
            svg=editor24.write(plan,"svg",folder,lambda:True)
            image,method=await raster(plan,folder,svg)
            bounds=ImageChops.difference(image,Image.new("RGB",image.size,"white")).getbbox()
            if not bounds or max(bounds[2]-bounds[0],bounds[3]-bounds[1])<40:
                issue="Рисунок пустой или слишком мелкий."
                continue
            report("Проверяю рисунок · "+method)
            if getattr(provider,"supports_images",False):
                issue=await quality.review(provider,topic,[quality.preview(image)])
                if issue:
                    continue
            else:
                report("Модель без зрения. Проверены только размеры и наличие штрихов.")
            result={"drawing.svg":svg.read_bytes(),"drawing.png":editor24.png(image)}
            if re.search(r"\b(?:krita|gimp|ora|крита|гимп|слоями)\b",topic,re.I):
                def layers():
                    with tempfile.TemporaryDirectory() as scratch:
                        return editor24.write(plan,"ora",Path(scratch),lambda:True).read_bytes()
                result["drawing.ora"]=await asyncio.to_thread(layers)
            return result
    raise Clarify("Рисунок не прошёл проверку. "+issue[:180])


TOOLS={
    "Кисть":r"brush|кисть|кисти", "Карандаш":r"pencil|карандаш",
    "Ластик":r"eraser|ластик", "Выделение":r"selection|select|выделение|выделить",
    "Пипетка":r"eyedropper|color picker|пипетка", "Заливка":r"bucket|fill|заливка",
    "Текст":r"text|текст", "Перо":r"pen|перо", "Масштаб":r"zoom|масштаб",
    "Слои":r"layers|слои", "Кадрирование":r"crop|кадрирование|обрезать",
}


def recognize(rows):
    result={}
    for row in rows:
        if row.kind not in (50000,50002,50011,50013,50019,50031) or not row.label:
            continue
        for tool,pattern in TOOLS.items():
            if re.search(r"(?<!\w)(?:"+pattern+r")(?!\w)",row.label,re.I):
                result[tool]=result.get(tool,0)+1
    return result


class Project:
    def __init__(self,session,root):
        self.s,self.root=session,root
        self.task=None
        self.work={}
        self.jobs={}
        self.state=""

    def active(self):
        return bool(self.task and not self.task.done() and not self.task.cancelling())

    def report(self,message):
        self.state=message
        self.s.notify("notice",message="Проект · "+message)

    def start(self,text):
        if text.lower().rstrip(".!?")=="/project":
            self.s.dialog.say("Нарисуй зимний пейзаж и параллельно подготовь презентацию на 5 слайдов. Поправки — «Измени рисунок, добавь сосны» или «Измени презентацию, 7 слайдов».")
            return True
        jobs=parse(text)
        if not jobs:
            return False
        if self.active():
            raise Clarify("Проект уже выполняется. Уточните рисунок или презентацию.")
        if "deck" in jobs:
            slide_count(jobs["deck"])
        self.s.dialog.draft=None
        self.jobs=jobs
        self.linked="deck" in jobs and "art" in self.jobs and (not jobs["deck"] or re.fullmatch(r"(?:на |из )?\w+ слайд\w*",jobs["deck"],re.I) or re.search(r"по (?:нему|рисунку)|об этом",jobs["deck"],re.I))
        self.work={}
        self.report(" + ".join(LABEL[k] for k in jobs)+". Создаю новые файлы в Results. Описание и эскиз проверяет выбранная модель, если доступно зрение.")
        self.schedule()
        return True

    def schedule(self):
        for key,text in self.jobs.items():
            if key not in self.work:
                if key=="art":
                    job=artwork(self.s.provider,text,self.report)
                else:
                    topic=text
                    if self.linked:
                        topic=self.jobs["art"]+" "+text
                    job=outline(self.s.provider,topic)
                self.work[key]=asyncio.create_task(job)
        self.task=asyncio.create_task(self.finish(dict(self.work)))

    def control(self,text):
        if not self.active():
            return False
        if re.fullmatch(r"(?:отмени|останови|стоп) проект",text,re.I):
            self.task.cancel()
            for t in self.work.values():
                t.cancel()
            self.report("Остановлено.")
            return True
        m=re.fullmatch(r"(?:измени|переделай|уточни|добавь в|в) (рисунок|рисунке|презентацию|презентации|речь|текст выступления)[, :—]+(.+)",text,re.I)
        if not m:
            return False
        key="art" if m[1].lower().startswith("рис") else "deck" if m[1].lower().startswith("през") else "speech"
        if key not in self.jobs or SECRET.search(m[2]) or re.search(r"\b(?:отправь|удали|опубликуй|перезапиши|открой)\b",m[2],re.I):
            raise Clarify("Проверьте название задачи и текст уточнения.")
        old=self.jobs[key]
        update=m[2]
        if key=="deck" and re.search(r"\bслайд\w*",update,re.I):
            slide_count(update)
            old=re.sub(r"\b(?:\d+|два|три|четыре|пять|шесть|семь|восемь|девять|десять|одиннадцать|двенадцать) слайд\w*","",old,flags=re.I)
        new=(old+". Уточнение: "+update) if old else update
        if len(new)>4000:
            raise Clarify("Сократите уточнение.")
        self.task.cancel()
        self.jobs[key]=new
        getattr(self,"cache",{}).pop(key,None)
        self.work.pop(key).cancel()
        if key=="art" and "deck" in self.work and self.linked:
            getattr(self,"cache",{}).pop("deck",None)
            self.work.pop("deck").cancel()
        if "deck" in self.jobs and "deck" not in self.work and "speech" in self.work:
            getattr(self,"cache",{}).pop("speech",None)
            self.work.pop("speech").cancel()
        self.report("Обновляю задачу «"+LABEL[key]+"».")
        self.schedule()
        return True

    async def finish(self,work):
        try:
            values=await asyncio.gather(*(asyncio.shield(t) for t in work.values()))
            if hasattr(self,"ready"):
                await self.ready()
            data=dict(zip(work,values))
            files=dict(data.get("art",{}))
            if "speech" in data:
                files["speech.txt"]=data["speech"].encode("utf-8-sig")
            if "deck" in data:
                self.report("Собираю и проверяю слайды.")
                files["presentation.pptx"]=await asyncio.to_thread(slides,data["deck"],files.get("drawing.png"))
                from apps15 import libreoffice,convert
                exe=libreoffice() or (shutil.which("soffice") if os.name!="nt" else None)
                if exe:
                    try:
                        self.report("Проверяю экспорт через LibreOffice без окна.")
                        with tempfile.TemporaryDirectory() as name:
                            source=Path(name)/"presentation.pptx"
                            source.write_bytes(files["presentation.pptx"])
                            pdf=await convert(exe,source,"pdf")
                            import pypdfium2 as pdfium
                            with pdfium.PdfDocument(str(pdf)) as doc:
                                if len(doc)!=len(data["deck"]):
                                    raise Clarify("Неверное количество страниц.")
                            files["presentation.pdf"]=pdf.read_bytes()
                    except Exception:
                        self.report("PDF недоступен. Сохраняю проверенный PPTX.")
            if hasattr(self,"ready"):
                await self.ready()
            if self.task is not asyncio.current_task():
                return
            self.root.mkdir(parents=True,exist_ok=True)
            dest=self.root/("project-"+getattr(self,"uid",uuid.uuid4().hex[:12]))
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                stage=Path(tmp)/"ready"
                stage.mkdir()
                for name,content in files.items():
                    (stage/name).write_bytes(content)
                stage.rename(dest)
            self.report("Готово · Results/"+dest.name+" · "+", ".join(files))
        except Exception as exc:
            for t in work.values():
                t.cancel()
            self.report("Остановлено · "+(str(exc) if isinstance(exc,Clarify) else type(exc).__name__))

    async def close(self):
        tasks=list(self.work.values())+([self.task] if self.task else [])
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
