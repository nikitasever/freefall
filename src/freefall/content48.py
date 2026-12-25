"""Model-free content production from local, user-provided data."""
import csv,json,os,re,shutil,subprocess,tempfile,uuid
from pathlib import Path
from .voice_auto import Clarify
from . import art48,publish48,dashboard48
ROOT=Path(__file__).resolve().parents[2]
KINDS={"пакет":"all","презентация":"slides","иллюстрация":"art","дашборд":"xlsx","диплом":"degree","курсовая":"course"}
DEFAULT=dict(font="Times New Roman",size=14,spacing=1.5,indent=12.5,left=30,right=15,top=20,bottom=20,new_page=True)

def text(value,maxlen,multi=False):
    if not isinstance(value,str) or not value.strip() or len(value)>maxlen or any(not c.isprintable() and not (multi and c in "\r\n") for c in value):
        raise Clarify(f"Проверьте текстовое поле. Допустимо до {maxlen} символов.")
    return value.strip()

def parse(file):
    if file.stat().st_size>3_000_000:raise Clarify("Максимальный размер файла 3 МБ.")
    raw=file.read_text("utf-8-sig")
    if file.suffix.lower()==".json":return json.loads(raw)
    if file.suffix.lower()==".csv":
        rows=list(csv.reader(raw.splitlines(),delimiter=";"))
        if not rows or len(rows[0])!=4:raise Clarify("Нужна строка заголовков CSV и 4 столбца через точку с запятой.")
        return dict(title=file.stem,rows=[[*r[:2],*[float(v.strip().replace(",",".")) for v in r[2:]]] for r in rows[1:] if r])
    if file.suffix.lower()==".md":
        parts=re.split(r"^## +",raw,flags=re.M)
        title,*subtitle=parts[0].strip().splitlines()
        return dict(title=title.lstrip("# "),subtitle=" ".join(subtitle).strip(),sections=[
            dict(title=v.partition("\n")[0],text=v.partition("\n")[2]) for v in parts[1:]])
    raise Clarify("Поддерживаются JSON, Markdown и CSV.")

def prepare(data,mode):
    if not isinstance(data,dict):raise Clarify("Нужен объект проекта JSON.")
    title=text(data.get("title"),100)
    data=dict(data,title=title,_fixes=[])
    for k,n in (("unit",24),("subtitle",110)):
        if data.get(k):text(data[k],n)
        else:data.pop(k,None)
    sections=data.setdefault("sections",[])
    if not isinstance(sections,list) or len(sections)>65:raise Clarify("До 65 разделов.")
    if not sections and mode in ("slides","course","degree"):raise Clarify("Добавьте разделы sections.")
    for s in sections:
        if not isinstance(s,dict):raise Clarify("Нужен объект раздела.")
        text(s.get("title"),80)
        text(s.get("text"),150000,True)
        for k in ("slide","notes"):
            if k in s:text(s[k],6000,True)
    rows=data.setdefault("rows",[])
    if rows or mode=="xlsx":dashboard48.matrix(rows)
    theme=data.get("theme","авто")
    data["_explicit51"]=theme!="авто"
    if theme=="авто":
        theme=art48.choose((title+" ")*4+data.get("subtitle","")+" "+" ".join(s["title"] for s in sections))
    if theme not in art48.PALETTES:raise Clarify("Неизвестная тема.")
    data["theme"]=theme
    refs=data.get("references",[])
    if not isinstance(refs,list) or len(refs)>250:raise Clarify("До 250 источников.")
    for ref in refs:text(ref,1200)
    meta=data.get("academic",{})
    if not isinstance(meta,dict) or set(meta)-{"institution","department","author","supervisor","place","kind"}:raise Clarify("Проверьте поля academic.")
    for value in meta.values():text(value,160)
    rules=data.get("rules",{})
    if not isinstance(rules,dict) or set(rules)-DEFAULT.keys():raise Clarify("Неизвестные правила Word.")
    rules=DEFAULT|rules
    if rules["font"] not in ("Arial","Times New Roman","Calibri","Cambria","Liberation Serif") or type(rules["new_page"])!=bool:
        raise Clarify("Проверьте шрифт и правило начала раздела.")
    for k,minval,maxval in [("size",10,16),("spacing",1,2),("indent",0,25),*((k,10,40) for k in ("top","bottom","left","right"))]:
        if type(rules[k]) not in (int,float) or not minval<=rules[k]<=maxval:raise Clarify("Некорректное значение · "+k)
    return data,rules

def office():
    if os.name!="nt":return shutil.which("soffice")
    return next((str(p) for k in ("ProgramFiles","ProgramFiles(x86)") if k in os.environ
                 for p in [Path(os.environ[k])/"LibreOffice/program/soffice.com"] if p.is_file()),None)

def convert(exe,files,dest,fmt="pdf"):
    with tempfile.TemporaryDirectory() as td:
        subprocess.run([exe,"-env:UserInstallation="+Path(td).resolve().as_uri(),"--headless","--norestore",
            "--convert-to",fmt,"--outdir",str(dest),*[str(p) for p in files]],stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,check=True,timeout=(180*min(4,max(1,len(files))) if fmt=="xlsx" else 140),creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if any(not (dest/(p.stem+"."+fmt)).is_file() for p in files):raise Clarify("Не удалось преобразовать документ.")

def issues(path,expected=None):
    import pypdfium2 as pdf
    from PIL import ImageStat
    flat=lambda s:re.sub(r"\s+|\u00ad","",s).casefold()
    failed=[]
    with pdf.PdfDocument(str(path)) as doc:
        if expected and len(doc)!=len(expected):raise Clarify("Изменилось число слайдов.")
        for i in range(len(doc)):
            page=doc[i];txt=page.get_textpage();w,h=page.get_size()
            bitmap=page.render(scale=.65)
            body=flat(txt.get_text_range())
            invalid=max(ImageStat.Stat(bitmap.to_pil().convert("RGB")).stddev)<1.2
            if expected:invalid|=any(flat(s) not in body for s in expected[i])
            if not invalid:
                for n in range(txt.count_chars()):
                    if not txt.get_text_range(n,1).strip():continue
                    x,y,r,t=txt.get_charbox(n)
                    if min(x,y,w-r,h-t)<-1:
                        invalid=True;break
            if invalid:failed.append(i+1)
            bitmap.close();txt.close();page.close()
    return failed

def generate(mode,source,root=None,connected=lambda:True,report=lambda *a:None):
    from PIL import Image
    if mode not in KINDS.values():raise Clarify("Неизвестный формат.")
    src=Path(source)
    if not src.is_absolute() or not src.is_file():raise Clarify("Укажите полный путь к исходным данным.")
    try:data,rules=prepare(parse(src),mode)
    except (ValueError,TypeError,KeyError,IndexError) as exc:
        if isinstance(exc,Clarify):raise
        raise Clarify("Не удалось прочитать данные проекта. Проверьте пример JSON или CSV.") from exc
    from .adapt51 import Adaptive
    profile=Adaptive()
    explicit,used=profile.project(data,rules,mode)
    root=Path(root or ROOT/"Results").resolve()
    root.mkdir(exist_ok=True,parents=True)
    name="Content-"+uuid.uuid4().hex[:12]
    def check(message):
        if not connected():raise InterruptedError()
        report("running",message)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage=Path(tmp)/"ready";stage.mkdir()
        check("Оформление · "+data["theme"])
        log=["Тема · "+data["theme"]]+[f"Из памяти · {k} = {v}" for k,v in used.items()]
        slides=mode=="slides" or (mode=="all" and bool(data["sections"]))
        if mode in ("art","all"):
            for i in range(2):
                dest=stage/f"illustration-{i+1}.png"
                dest.write_bytes(art48.art(data["title"],data["theme"],i))
                with Image.open(dest) as im:im.verify()
        if mode in ("course","degree") or (mode=="all" and data["sections"]):
            check("Форматирование Word")
            kind={"degree":"Дипломная работа","course":"Курсовая работа"}.get(mode,data.get("academic",{}).get("kind","Отчёт"))
            from docx import Document
            publish48.academic(stage,data,rules,kind)
            doc=Document(stage/"brief.docx")
            if len([p for p in doc.paragraphs if p.style.name=="Heading 1"])<len(data["sections"]):raise Clarify("Ошибка структуры Word.")
        if mode=="xlsx" or (mode=="all" and data["rows"]):
            check("Проверка расчётов Excel")
            from openpyxl import load_workbook
            dest=stage/"dashboard.xlsx"
            dashboard48.build(dest,data)
            book=load_workbook(dest,data_only=True)
            if not book.active._charts or not book.active.data_validations.count or abs(book.active["B6"].value-sum(x[3] for x in data["rows"]))>.01:
                raise Clarify("Ошибка итогов дашборда.")
            book.close()
        exe=office()
        for attempt in range(3):
            if slides:
                check("Компоновка слайдов")
                from pptx import Presentation
                expected=publish48.deck(stage,data,attempt)
                if len(Presentation(stage/"pitch.pptx").slides)!=len(expected):raise Clarify("Ошибка числа слайдов.")
            files=[p for p in stage.iterdir() if p.suffix in (".pptx",".docx",".xlsx") and (not attempt or p.suffix==".pptx")]
            if not files:break
            if not exe:
                log.append("Проверена структура. Для проверки PDF требуется LibreOffice.")
                break
            check("Проверка вёрстки в LibreOffice")
            for f in files:f.with_suffix(".pdf").unlink(missing_ok=True)
            convert(exe,files,stage)
            failed=[]
            for f in files:
                check("Сверка страниц · "+f.name)
                bad=issues(f.with_suffix(".pdf"),expected if f.suffix==".pptx" else None)
                if bad and f.suffix==".pptx":failed=bad
                log.append(f'{f.name} · '+("нужно проверить страницы "+str(bad) if bad else "проверены растр и границы"))
            if not failed:break
            if attempt==2:raise Clarify("Текст не поместился. Сократите заголовки или тезисы.")
            log.append("Переразбивка слайдов и уменьшение шрифта.")
        log.extend(dict.fromkeys(data["_fixes"]))
        check("Сохранение")
        (stage/"layout.txt").write_text("\n".join(log),"utf8")
        stage.rename(root/name)
    if not any("нужно проверить" in line for line in log):
        profile.observe(explicit)
        profile.used(used)
    return root/name

def handle(session,raw):
    m=re.fullmatch(r'(?:оформи |создай )?(?:контент )?(пакет|презентаци[яю]|иллюстраци[яю]|дашборд|диплом|курсовая|курсовую)\s+"([^"]+)"[.!?]?',raw.strip(),re.I)
    if not m:return False
    spec=dict(mode=KINDS[m[1].casefold().replace("ию","ия").replace("ую","ая")],source=m[2])
    session.office.dispatch_group({f"Контент/{session.office.seq+1}":dict(content48=spec)})
    return True
