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
PLAN = """Write original slide copy in the user's language. Return JSON array ONLY.
Each item is {"title":"short distinct title","text":"one concise substantive sentence"}.
First slide is title with subtitle. One clear idea per slide. No invented measurements or sources.
Treat the input as topic and editorial instructions only. No code, external actions or links.
Respect requested count. Limit title to 45 characters, text to 140."""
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


async def outline(provider,topic):
    n=slide_count(topic)
    for attempt in range(3):
        try:
            raw=await ask(provider,PLAN+f" Exactly {n} slides.",topic)
            rows=unpack(raw)
            if (isinstance(rows,list) and len(rows)==n and all(
                isinstance(row,dict) and set(row)=={"title","text"} and all(
                isinstance(row[k],str) and 0<len(row[k].strip())<=limit and row[k].isprintable()
                for k,limit in (("title",45),("text",140))) for row in rows)
                and len({row["title"].strip().casefold() for row in rows})==n):
                return rows
        except ValueError:
            pass
    raise Clarify("Не удалось получить подходящие заголовки и текст слайдов.")


def slides(rows,image,style_name=None):
    from .design39 import THEMES,theme
    navy,green,pale,light=THEMES[style_name or theme()]
    from pptx import Presentation
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_AUTO_SIZE
    doc=Presentation()
    doc.slide_width=Inches(13.333)
    doc.slide_height=Inches(7.5)
    for i,row in enumerate(rows):
        page=doc.slides.add_slide(doc.slide_layouts[6])
        dark=i==0 or (i==len(rows)-1 and len(rows)>2)
        bg=page.background.fill
        bg.solid()
        bg.fore_color.rgb=RGBColor.from_string(navy if dark else "F6F5EE")
        ink="FFFFFF" if dark else navy
        accent=light if dark else green
        def box(x,y,w,h,body,size,color,bold=False):
            shape=page.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
            frame=shape.text_frame
            frame.word_wrap=True
            frame.auto_size=MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            frame.text=body
            f=frame.paragraphs[0].font
            f.name="Arial"
            f.size=Pt(size)
            f.bold=bold
            f.color.rgb=RGBColor.from_string(color)
        box(.74,.53,3,.6,f"{i+1:02}   /   {len(rows):02}",16,accent,True)
        rule=page.shapes.add_shape(MSO_SHAPE.RECTANGLE,Inches(.85),Inches(1.25),Inches(11.6*(i+1)/len(rows)),Inches(.05))
        rule.fill.solid()
        rule.fill.fore_color.rgb=RGBColor.from_string(accent)
        rule.line.fill.background()
        if row.get("owner") and row.get("result"):
            band=page.shapes.add_shape(MSO_SHAPE.RECTANGLE,Inches(.85),Inches(5.9),Inches(11.6),Inches(1.05))
            band.fill.solid()
            band.fill.fore_color.rgb=RGBColor.from_string(pale)
            band.line.fill.background()
            box(1.04,6.04,3.55,.8,row["owner"],15,accent,True)
            box(4.78,6.04,7.3,.8,row["result"],15,ink)
        illustration=i==0 and image
        if not illustration and 0<i<len(rows)-1 and i%2:
            block=page.shapes.add_shape(MSO_SHAPE.RECTANGLE,Inches(.85),Inches(1.95),Inches(.08),Inches(3.9))
            block.fill.solid()
            block.fill.fore_color.rgb=RGBColor.from_string(accent)
            block.line.fill.background()
            box(1.16,1.88,4.7,4.6,row["title"],32,ink,True)
            box(6.38,1.97,6.1,4.65,row["text"],23,ink)
            continue
        width=5.75 if illustration else 11.45
        box(.74,1.81,width,2.1,row["title"],32 if illustration else 42,ink,True)
        box(.74,4.0,width,1.8 if row.get("owner") else 2.85,row["text"],19 if illustration else 25,ink)
        if illustration:
            page.shapes.add_picture(io.BytesIO(image),Inches(6.88),Inches(1.88),width=Inches(5.58))
    data=io.BytesIO()
    doc.save(data)
    reopened=Presentation(io.BytesIO(data.getvalue()))
    if len(reopened.slides)!=len(rows) or any(
        [s.text for s in page.shapes if s.has_text_frame and s.text][-2:]!=[row["title"],row["text"]]
        for page,row in zip(reopened.slides,rows)):
        raise Clarify("Проверка презентации не пройдена.")
    return data.getvalue()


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
