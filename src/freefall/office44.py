"""Recoverable Office edits. Only isolated, local document copies are mutated."""
import asyncio,hashlib,json,os,re,shutil,sys,tempfile,time,uuid,zipfile
from pathlib import Path
from xml.etree import ElementTree
from . import direct,resume42 as journal,restart43 as svc
from .desktop10 import SECRET
from .voice_auto import Clarify
from .recovery import protect

APPS={".docx":("Word","append","word/document.xml"),
      ".xlsx":("Excel","cell","xl/workbook.xml"),
      ".pptx":("PowerPoint","title","ppt/presentation.xml")}
MAX=64*1024*1024

def folder():
    return journal.BASE/"office44"

def record(key):
    if not re.fullmatch("[a-f0-9]{12}",key):raise Clarify("Неверный номер.")
    return folder()/(key+".job")

def read(key):
    data=json.loads(protect(record(key).read_bytes(),True))
    if data["key"]!=key:raise Clarify("Ошибка записи Office.")
    return data

def write(d):
    p=record(d["key"])
    tmp=p.with_suffix(".tmp")
    with tmp.open("wb") as stream:
        stream.write(protect(json.dumps(d,ensure_ascii=False).encode()))
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(p)

def digest(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>MAX:
        raise Clarify("Нужен обычный файл Office до 64 МиБ.")
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def validate(path):
    sha=digest(path)
    try:
        with zipfile.ZipFile(path) as z:
            names=z.namelist()
            if (APPS[path.suffix.lower()][2] not in names or len(set(names))!=len(names)
                or sum(i.file_size for i in z.infolist())>4*MAX):
                raise Clarify("Не удалось проверить структуру Office.")
            for name in names:
                if any(x in name.lower() for x in ("vbaproject","activex/","embeddings/","externallinks/","connections.xml","querytables/","customui/")):
                    raise Clarify("Документ содержит активные компоненты.")
                if name.endswith(".rels"):
                    if z.getinfo(name).file_size>2**20:raise Clarify("Слишком много связей.")
                    if any(e.get("TargetMode","").lower()=="external" for e in ElementTree.fromstring(z.read(name))):
                        raise Clarify("Внешние ссылки не поддерживаются.")
            if z.testzip():raise Clarify("Повреждён документ.")
    except (zipfile.BadZipFile,ElementTree.ParseError,KeyError,RuntimeError) as exc:
        raise Clarify("Не удалось проверить документ Office.") from exc
    return sha

def local(path):
    if not path.is_absolute() or path.suffix.lower() not in APPS or path.resolve()!=path:
        raise Clarify("Укажите полный путь к DOCX, XLSX или PPTX.")
    if os.name=="nt":
        import ctypes
        if not re.fullmatch("[a-zA-Z]:",path.drive) or ":" in str(path)[2:] or ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))!=3:
            raise Clarify("Требуется локальный диск.")
    return path

def create(path,commands,live=False):
    gen=svc.generation()
    if not gen:raise Clarify("Включите восстановление v44 перед созданием задания.")
    path=local(Path(path))
    app,op,_=APPS[path.suffix.lower()]
    if not 1<=len(commands)<=12 or any(c[0]!=op for c in commands) or SECRET.search(str(commands)):
        raise Clarify("Нужны отдельные команды записи в один документ без секретов.")
    key=uuid.uuid4().hex[:12]
    folder().mkdir(exist_ok=True,parents=True)
    d=dict(key=key,app=app,source=str(path),ext=path.suffix.lower(),sha=validate(path),commands=commands,
           index=0,gen=gen,state="live" if live else "ready",boot=boot(),confirmed=0)
    write(d)
    return d

def boot():
    import psutil
    return round(psutil.boot_time()/10)

def track(app,doc,commands,report):
    if not svc.generation() or not (journal.BASE/"office44.enabled").exists():return
    try:
        if not doc.Saved or doc.ReadOnly:return
        path=Path(doc.FullName)
        if APPS[path.suffix.lower()][0]!=app:return
        d=create(path,commands,True)
    except Exception:return
    report("running","Контрольная точка "+d["key"])
    return d

def current(d):
    if not d["index"]:return Path(d["source"])
    return folder()/(d["key"]+"-"+str(d["index"])+d["ext"])

def output(d):
    return journal.BASE.parent/("Office-"+d["key"]+d["ext"])

def allowed(d):
    return d["gen"]==svc.generation() and not svc.stopped(d["key"]).exists()

def ready(d):
    return allowed(d) and (d["state"]=="ready" or (d["state"]=="live" and d["boot"]!=boot()))

def busy(app):
    import psutil
    return any((p.info["name"] or "").upper()==direct.EXE[app] for p in psutil.process_iter(["name"]))

def edit(app,path,command,connected):
    import pythoncom
    from win32com.client import DispatchEx
    pythoncom.CoInitialize()
    server=doc=None
    own=False
    try:
        if busy(app):raise Clarify("Приложение уже открыто.")
        server=DispatchEx(app+".Application")
        docs=getattr(server,{"Word":"Documents","Excel":"Workbooks","PowerPoint":"Presentations"}[app])
        if docs.Count or server.Visible:raise Clarify("Office используется.")
        own=True
        server.AutomationSecurity=3
        server.DisplayAlerts=1 if app=="PowerPoint" else 0
        if app=="Excel":
            server.EnableEvents=False
            server.AskToUpdateLinks=False
            doc=docs.Open(str(path),UpdateLinks=0,ReadOnly=False,AddToMru=False,IgnoreReadOnlyRecommended=True)
        elif app=="Word":
            doc=docs.Open(str(path),ReadOnly=False,AddToRecentFiles=False,Visible=False,ConfirmConversions=False)
        else:
            doc=docs.Open(str(path),ReadOnly=0,Untitled=0,WithWindow=0)
        def guard(after=False):
            if (not connected() or server.Visible or docs.Count!=1 or Path(doc.FullName)!=path):
                raise Clarify("Окно Office занято или задача остановлена.")
        direct.update(app,doc,command,guard)
        guard()
        doc.Save()
        guard()
        if not doc.Saved:raise Clarify("Запись не подтверждена.")
    finally:
        try:
            if doc is not None:
                if app=="PowerPoint":
                    doc.Saved=True
                    doc.Close()
                else:doc.Close(False)
            if own and not server.Visible and not docs.Count:server.Quit()
        finally:pythoncom.CoUninitialize()

def verify_saved(path,commands):
    if path.suffix==".docx":
        from docx import Document
        paragraphs=Document(path).paragraphs
        ok=[p.text for p in paragraphs[-len(commands):]]==[c[2] for c in commands]
    elif path.suffix==".xlsx":
        from openpyxl import load_workbook
        book=load_workbook(path,read_only=True,data_only=False)
        try:
            sheet=book.worksheets[0]
            ok=all(sheet[address].data_type!="f" and str(sheet[address].value)==text
                   for _,address,text in commands)
        finally:book.close()
    else:
        from pptx import Presentation
        slides=Presentation(path).slides
        ok=all(slides[index-1].shapes.title.text==text for _,index,text in commands)
    if not ok:raise Clarify("Запись не подтверждена после открытия сохранённой копии.")

def execute(key,editor=edit):
    with journal.lock(key):
        d=read(key)
        if not ready(d):return
        try:
            if digest(Path(d["source"]))!=d["sha"]:raise Clarify("Исходный документ изменился.")
            while d["index"]<len(d["commands"]):
                if not allowed(d):return
                src=current(d)
                if digest(src)!=d.get("progress",d["sha"]):raise Clarify("Контрольная копия изменилась.")
                with tempfile.TemporaryDirectory(dir=folder()) as tmp:
                    work=Path(tmp)/("working"+d["ext"])
                    shutil.copyfile(src,work)
                    if validate(work)!=d.get("progress",d["sha"]):raise Clarify("Документ изменился при копировании.")
                    editor(d["app"],work,d["commands"][d["index"]],lambda:allowed(d))
                    if not allowed(d):return
                    d["progress"]=validate(work)
                    verify_saved(work,d["commands"][:d["index"]+1])
                    d["index"]+=1
                    d["state"]="ready"
                    work.replace(current(d))
                    write(d)
                if d["index"]>1:src.unlink(missing_ok=True)
            if not allowed(d):return
            src=current(d)
            if digest(src)!=d["progress"]:raise Clarify("Результат изменён.")
            dest=output(d)
            if not dest.exists():
                with tempfile.TemporaryDirectory(dir=folder()) as tmp:
                    stage=Path(tmp)/dest.name
                    shutil.copyfile(src,stage)
                    if digest(stage)!=d["progress"]:raise Clarify("Ошибка копирования.")
                    stage.rename(dest)
            if digest(dest)!=d["progress"]:raise Clarify("Имя результата занято.")
            d["state"]="done"
            d["commands"]=[None]*d["index"]
            d.pop("source",None)
            write(d)
            src.unlink(missing_ok=True)
        except Exception as exc:
            d=read(key)
            d["state"]="paused"
            d["error"]=str(exc) if isinstance(exc,Clarify) else type(exc).__name__
            write(d)

async def supervise(gen):
    children={}
    try:
        while gen and svc.generation()==gen:
            for app,(p,start,k) in list(children.items()):
                if p.returncode is not None:
                    del children[app]
                    if p.returncode and record(k).exists():
                        svc.suspend(k)
                elif time.monotonic()-start>300 or svc.stopped(k).exists():
                    svc.suspend(k)
                    p.kill()
                    await p.wait()
                    del children[app]
            for file in sorted(folder().glob("*.job")):
                try:
                    d=read(file.stem)
                    app=d["app"]
                    if app in children or not ready(d) or busy(app):continue
                    script=Path(__file__).resolve().parents[2]/"scripts/recovery43.py"
                    p=await asyncio.create_subprocess_exec(sys.executable,"-I","-X","utf8",str(script),"office",file.stem,
                        creationflags=getattr(__import__("subprocess"),"CREATE_NO_WINDOW",0))
                    children[app]=(p,time.monotonic(),file.stem)
                except Exception:continue
            await asyncio.sleep(4)
    finally:
        for p,_,_ in children.values():
            if p.returncode is None:p.kill()
            await p.wait()

def command(session,text):
    text=text.strip()
    def say(msg):session.notify("notice",message=msg)
    if text.casefold()=="задачи office":
        lines=[]
        for f in sorted(folder().glob("*.job"),key=lambda p:p.stat().st_mtime,reverse=True)[:30]:
            try:
                d=read(f.stem)
                state="остановлено" if svc.stopped(f.stem).exists() else {
                    "done":"готово · Results/"+output(d).name,"paused":"пауза · "+d.get("error",""),
                    "live":"в открытом документе","ready":"в очереди или выполняется"}[d["state"]]
                lines.append(f'{f.stem} · {d["app"]} · {d["index"]}/{len(d["commands"])} · {state}')
            except Exception:lines.append(f.stem+" · ошибка чтения")
        say("\n".join(lines) or "Нет задач Office.")
        return True
    m=re.fullmatch(r"(останови|продолжи) office ([0-9a-f]{12})",text,re.I)
    if m:
        key=m[2].lower()
        if not record(key).exists():raise Clarify("Нет такой задачи Office.")
        if m[1].casefold()=="останови":svc.suspend(key)
        else:
            with journal.lock(key):
                d=read(key)
                if d["state"] in ("live","done") or d["gen"]!=svc.generation():raise Clarify("Нельзя возобновить эту задачу.")
                d["state"]="ready"
                write(d)
                svc.stopped(key).unlink(missing_ok=True)
        say("Статус изменён · "+key)
        return True
    m=re.fullmatch(r'офис в фоне\s+"([^"]+)"\s+(.+)',text,re.I)
    if not m:return False
    path=local(Path(m[1]))
    app=APPS[path.suffix.lower()][0]
    groups=direct.parse(m[2])
    if set(groups)!={app}:raise Clarify("Команды должны соответствовать одному документу.")
    d=create(path,groups[app])
    say("В очереди Office · "+d["key"])
    return True
