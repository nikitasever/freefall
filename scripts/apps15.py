"""Plan bindings stay local. Model output never supplies an executable, handle or CLI arguments."""
import asyncio
from dataclasses import asdict
import hashlib
import html
import os
from pathlib import Path
import re
import shutil
import tempfile

from freefall import autostart11, desktop10, steps12
from freefall.isolated import unpack
from freefall.speech10 import NUMBER
from freefall.voice_auto import Clarify
from direct_worker import launch
from isolated_worker import ROOT, write_office

EXTRA = """
In application mode only, a tool "window" is available for explicitly requested, allowed
targets in targets. Each window is an independent source step with after:[].
task must be "target | Russian steps", e.g. "2 | выбери вкладку План; прочитай поле Итог".
Use only: покажи элементы, прочитай поле NAME, выбери вкладку NAME, раскрой узел NAME,
выбери пункт списка NAME, дождись поля NAME, найди поле NAME, заполни поле NAME текст VALUE,
включи флажок NAME, выключи флажок NAME, прокрути вниз. Separate steps by semicolons.
All labels and values must be verbatim from user, never inferred. Use each target once.
Do not assume implicit permission to write or read. Downstream files can consume window output.
Use document and spreadsheet for native Word and Excel output. Always use all required_targets. You may select an optional registered
app alias if its name clearly fits the requested UI task. Prefer built-in tools for files.
Do not invent targets. No visible browser, sending or button clicks."""
RISK = ("Режим приложений. Word и Excel запрашиваются через скрытый COM. "
        "Windows и программы могут сменить фокус. Данные из окон получит Provider. "
        "Изменения в окнах не откатываются. При ошибке Office возможна запись файла напрямую.")


def targets(session,goal):
    found={}
    for m in re.finditer(r"\b(?:в окне|окно|из окна)\s+(?:номер )?("+NUMBER+r")\b",goal,re.I):
        key=m[1].lower()
        found[key]=dict(target=asdict(session.desktop.choose(key,session.desktop.catalog())))
    for name,pinned in autostart11.registered().items():
        required=bool(re.search(r"\b(?:запусти|открой|в приложении|из приложения)\s+"+re.escape(name)+r"\b",goal,re.I))
        found[name]=dict(pin=pinned,optional=not required)
    return found


def bind(steps,allowed,goal):
    result={}
    used=set()
    for i,step in steps.items():
        if step.tool!="window":
            continue
        key,sep,text=step.task.partition("|")
        key=key.strip().lower()
        if not sep or key not in allowed:
            raise Clarify("Цель окна не указана в поручении.")
        data=allowed[key]
        token=("pid",data["target"]["pid"]) if "target" in data else ("exe",data["pin"]["path"].casefold())
        if token in used:
            raise Clarify("Все действия для одного приложения нужно объединить в один шаг.")
        used.add(token)
        if re.search(r"\b(?:не|отмени|отмена|запрети|никогда|not|never)\b",goal,re.I):
            raise Clarify("Для действий в окнах нужна прямая команда без отрицаний.")
        actions=steps12.parse(text.strip())
        for op,label,value in actions:
            if label and label.casefold() not in goal.casefold():
                raise Clarify("Название элемента отсутствует в поручении.")
            if op in ("write","field") and (value not in goal or not re.search(
                    r"\b(?:заполни|запиши|введи|впиши)\b",goal,re.I)):
                raise Clarify("Запись требует точного текста из вашей команды.")
            if op=="check" and not re.search(r"\b(?:"+("включи|поставь" if value=="включить" else "выключи|сними")+r")\b",goal,re.I):
                raise Clarify("Уточните состояние флажка.")
            if op in ("read","list") and not re.search(r"\b(?:прочитай|покажи|получи|возьми|перечисли|считай)\b",goal,re.I):
                raise Clarify("Явно попросите прочитать данные.")
        result[i]=dict(data,actions=actions,name=key)
    if not {n for n,item in allowed.items() if not item.get("optional")}<={a["name"] for a in result.values()}:
        raise Clarify("Модель пропустила указанное приложение.")
    return result


def resolve(bindings,session):
    """Reuse a single open registered app only when PID, executable and pin all match."""
    for item in bindings.values():
        if "pin" not in item:
            continue
        exe=Path(item["pin"]["path"])
        matches=[w for w in session.desktop.catalog() if w.app.casefold()==exe.stem.casefold()]
        if not matches:
            continue
        import psutil
        if (len(matches)!=1 or Path(psutil.Process(matches[0].pid).exe()).resolve()!=exe
                or autostart11.pin(exe)!=item["pin"]):
            raise Clarify("Не удалось однозначно определить запущенную программу.")
        item["target"]=asdict(matches[0])
    ids=[item["target"]["pid"] for item in bindings.values() if "target" in item]
    if len(set(ids))!=len(ids):
        raise Clarify("Один процесс выбран дважды.")


def recheck(session,bindings):
    if not bindings:
        return
    live=session.desktop.catalog()
    for item in bindings.values():
        if "pin" in item and "target" not in item and any(
                w.app.casefold()==Path(item["pin"]["path"]).stem.casefold() for w in live):
            raise Clarify("Программа уже открылась. Повторите цель.")
        if "target" in item:
            if "selector" in item:
                from freefall.editor24 import select
                if select(item["selector"],session.desktop,live)[0]!=desktop10.Target(**item["target"]):
                    raise Clarify("Окно изменилось.")
            if desktop10.Target(**item["target"]) not in live:
                raise Clarify("Окно изменилось. Обновите список и повторите цель.")
        if "pin" in item and autostart11.registered().get(item["name"])!=item["pin"]:
            raise Clarify("Регистрация программы изменилась.")


def libreoffice():
    if os.name!="nt":
        return shutil.which("libreoffice")
    for key in ("ProgramFiles","ProgramFiles(x86)"):
        if key in os.environ:
            exe=Path(os.environ[key])/"LibreOffice/program/soffice.com"
            if exe.is_file():
                return str(exe)


def describe(steps,native,bindings):
    lines=[]
    for i,step in steps.items():
        tool=step.tool
        if tool=="window":
            item=bindings[i]
            name=("Запуск "+item["pin"]["path"] if "target" not in item else
                  item["target"]["app"]+" · "+item["target"]["title"][:90])
            info=steps12.preview(item["actions"])
            if item.get("gesture"):
                info="Действие в окне · "+item["visual"]
            elif "visual" in item and not info:
                info="Только просмотр и навигация"
            lines.append(f"{i}. {name}\n"+info)
        elif tool in ("document","spreadsheet"):
            app=("Word" if tool=="document" else "Excel") if native else (
                 "LibreOffice без окна" if libreoffice() else "Локальная запись файла")
            lines.append(f"{i}. {app}")
        elif tool in ("pdf","search"):
            lines.append(f"{i}. Edge / Chrome без окна")
        elif tool=="slides":
            lines.append(f"{i}. Файл PowerPoint без окна")
    return "\n".join(lines)


async def child(key,command,log):
    final=[]
    def report(state,message):
        if state in ("done","failed"):
            final.append((state,message))
        else:
            log(message)
    await launch(key,command,report)
    if not final or final[-1][0]!="done":
        raise Clarify(final[-1][1] if final else "Нет подтверждения от приложения.")
    return final[-1][1]


async def window(item,log):
    if "target" in item:
        spec=dict(target=item["target"],op="steps",value=item["actions"])
        if "visual" in item:
            spec=dict(target=item["target"],op="visual16",value=item["visual"],provider=item["provider"])
        command=dict(desktop=spec)
    else:
        spec=dict(kind="gui",pin=item["pin"],action=["steps","",item["actions"]])
        if "visual" in item:
            spec.update(action=["visual16","",item["visual"]],provider=item["provider"])
        command=dict(autostart=spec)
    result=await child(item["name"],command,log)
    if desktop10.SECRET.search(result):
        raise Clarify("Обнаружены признаки конфиденциальных данных. Передача результата остановлена.")
    return result


async def convert(exe,source,extension=None):
    extension=extension or source.suffix[1:]
    result=source.with_suffix("."+extension).name
    out=source.parent/"out"
    out.mkdir()
    profile=(source.parent/"profile").resolve().as_uri()
    proc=await asyncio.create_subprocess_exec(exe,"-env:UserInstallation="+profile,"--headless",
        "--norestore","--nologo","--convert-to",extension,"--outdir",str(out),str(source),
        stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL,
        creationflags=0x08000000 if os.name=="nt" else 0)
    try:
        await asyncio.wait_for(proc.wait(),40)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or not (out/result).is_file():
        raise Clarify("LibreOffice не подтвердил экспорт.")
    return out/result


def content(path):
    if path.suffix==".docx":
        from docx import Document
        return [p.text for p in Document(path).paragraphs]
    from openpyxl import load_workbook
    book=load_workbook(path,read_only=True)
    try:
        rows=list(book.active.values)
        if not any(v is not None and str(v).strip() for r in rows for v in r):
            raise Clarify("Таблица пуста.")
        return rows
    finally:
        book.close()


async def office(tool,body,folder,native,log):
    word=tool=="document"
    suffix=".docx" if word else ".xlsx"
    source=folder/("input"+suffix)
    write_office(source,body)
    if native:
        app="Word" if word else "Excel"
        spec=dict(kind="prepared",app=app,text=body)
        result=await asyncio.wait_for(child(app,dict(autostart=spec),log),75)
        if not re.fullmatch("Results/"+app+r"-[a-f0-9]{32}"+re.escape(suffix),result):
            raise Clarify("Не получен файл приложения.")
        dest=ROOT/Path(result).name
        if dest.is_symlink() or not dest.is_file():
            raise Clarify("Файл приложения недоступен.")
        dest=dest.rename(folder/("native"+suffix))
        expected=body.splitlines() if word else content(source)
    else:
        exe=libreoffice()
        if not exe:
            return None
        log("Открываю LibreOffice в отдельном фоновом профиле.")
        dest=await convert(exe,source)
        expected=content(source)
    if content(dest)!=expected:
        raise Clarify("Офисный пакет изменил содержимое.")
    return dest


def slides(body,path):
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    rows=unpack(body)
    if not isinstance(rows,list) or not 1<=len(rows)<=20:
        raise Clarify("Нужно от 1 до 20 слайдов.")
    deck=Presentation()
    deck.slide_width=Inches(13.333)
    deck.slide_height=Inches(7.5)
    def color(h):
        return RGBColor.from_string(h)
    expected=[]
    for n,row in enumerate(rows,1):
        if (not isinstance(row,list) or not 2<=len(row)<=6 or
            any(not isinstance(t,str) or not t.strip() or len(t)>100 or "\n" in t for t in row)
            or len(row[0])>58):
            raise Clarify("Сократите заголовок или пункты слайда.")
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        fill=slide.background.fill
        fill.solid()
        fill.fore_color.rgb=color("102B40")
        def label(y,text,size,ink):
            frame=slide.shapes.add_textbox(Inches(.8),Inches(y),Inches(11.8),Inches(.85)).text_frame
            frame.word_wrap=True
            p=frame.paragraphs[0]
            p.text=text
            p.font.name="Calibri"
            p.font.size=Pt(size)
            p.font.color.rgb=color(ink)
            expected.append(text)
        label(.32,f"{n:02}   /   {len(rows):02}",15,"60D5C9")
        label(.95,row[0],26 if len(row[0])>38 else 32,"FFFFFF")
        for j,t in enumerate(row[1:]):
            label(2.12+j*.96,"•  "+t,18 if len(t)>64 else 21,"E1ECF5")
    deck.save(path)
    if [sh.text for sl in Presentation(path).slides for sh in sl.shapes]!=expected:
        raise Clarify("Не совпадает текст презентации.")


async def pdf(body,path):
    from playwright.async_api import async_playwright, Error
    import pypdfium2 as pdfium
    async with async_playwright() as pw:
        for channel in (("msedge","chrome",None) if os.name=="nt" else (None,)):
            try:
                browser=await pw.chromium.launch(channel=channel,executable_path=shutil.which("chromium") if os.name!="nt" else None,headless=True,chromium_sandbox=True,timeout=14000 if os.name=="nt" else 60000)
                break
            except Error:
                continue
        else:
            raise Clarify("Для PDF нужен Edge или Chrome.")
        try:
            page=await browser.new_page(java_script_enabled=False,offline=True)
            await page.set_content('<meta charset="utf-8"><style>body{font:12pt/1.5 Arial;color:#15304a;white-space:pre-wrap;overflow-wrap:anywhere}</style><body>'+html.escape(body)+'</body>')
            await page.pdf(path=str(path),format="A4",margin=dict.fromkeys(["top","bottom","left","right"],"18mm"))
        finally:
            await browser.close()
    with pdfium.PdfDocument(path) as doc:
        actual="".join(p.get_textpage().get_text_range() for p in doc)
    if "".join(actual.split())!="".join(body.split()):
        raise Clarify("PDF не прошёл проверку текста.")


async def publish(store,i,tool,body,log):
    if tool not in ("slides","pdf","document","spreadsheet"):
        store.verify(i,tool,body)
        return
    with tempfile.TemporaryDirectory(dir=store.path) as tmp:
        folder=Path(tmp)
        if tool=="slides":
            file=folder/"slides.pptx"
            slides(body,file)
        elif tool=="pdf":
            file=folder/"report.pdf"
            await pdf(body,file)
        else:
            if tool in store.file_only:
                store.verify(i,tool,body)
                return
            try:
                file=await office(tool,body,folder,store.native,log)
            except Exception as exc:
                store.file_only.add(tool)
                log("Офисный пакет не подтвердил результат. Записываю файл напрямую · "+type(exc).__name__)
                file=None
            if file is None:
                store.verify(i,tool,body)
                return
        dest=store.path/f"{i:02}-{tool}{file.suffix}"
        if dest.exists() or dest.is_symlink():
            raise Clarify("Целевой файл уже существует.")
        store.digests[i]=hashlib.sha256(file.read_bytes()).hexdigest()
        store.files[i]=file.rename(dest)
