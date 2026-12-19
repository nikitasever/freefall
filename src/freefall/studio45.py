"""Resumable, explicitly requested batches of background exports."""
import asyncio, json, os, re, shutil, subprocess, sys, tempfile, time, uuid
from pathlib import Path
from urllib.parse import urlsplit
from PIL import Image
from . import office44, resume42 as journal, restart43 as service, studio19
from .recovery import protect
from .voice_auto import Clarify

FORMATS={"photoshop":{".psd",".png",".jpg",".jpeg"},"blender":{".blend"},
         "libreoffice":set(office44.APPS)}
WEB={"chrome":"Chrome","edge":"Edge"}
FLAGS=getattr(subprocess,"CREATE_NO_WINDOW",0)

def folder():return journal.BASE/"studio45"
def output(k):return journal.BASE.parent/("Studio-"+k)
def record(k):
    if not re.fullmatch("[a-f0-9]{12}",k):raise Clarify("Неверный номер.")
    return folder()/(k+".job")

def read(k):
    data=json.loads(protect(record(k).read_bytes(),True))
    if data["key"]!=k:raise Clarify("Ошибка записи.")
    return data

def save(d):
    p=record(d["key"])
    tmp=p.with_suffix(".tmp")
    with tmp.open("wb") as stream:
        stream.write(protect(json.dumps(d,ensure_ascii=False).encode()))
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(p)

def fingerprint(p):
    import hashlib
    if not p.is_file() or p.is_symlink():raise Clarify("Нет локального файла.")
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def local(name,kind):
    p=Path(name)
    if not p.is_absolute() or p.suffix.lower() not in FORMATS[kind]:
        raise Clarify("Нужен полный путь к файлу поддерживаемого типа.")
    if os.name=="nt":
        import ctypes
        if not re.fullmatch("[a-zA-Z]:",p.drive) or ":" in name[2:] or ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor))!=3:
            raise Clarify("Требуется локальный диск.")
    if p.resolve()!=p or not p.is_file():raise Clarify("Не удалось подтвердить путь.")
    return p

def enqueue(kind,args):
    gen=service.generation()
    if not gen:raise Clarify("Включите восстановление v45.")
    items=[]
    for part in re.split(r"\s*;\s*",args.strip()):
        if kind in WEB:
            url,_,phrase=part.partition(" ")
            u=urlsplit(url)
            if (not re.fullmatch("[a-zA-Z0-9.-]+",u.netloc) or u.scheme!="https" or u.query or u.fragment
                    or not 1<=len(phrase.strip())<=200):
                raise Clarify("Укажите общедоступный HTTPS-адрес без параметров и фразу.")
            items.append(dict(query=part))
        else:
            m=re.fullmatch(r'"([^"]+)"(?:\s+кадры\s+([1-9]\d{0,5})-([1-9]\d{0,5}))?',part,re.I)
            if not m or (m[2] and kind!="blender"):raise Clarify("Проверьте путь в кавычках и диапазон кадров.")
            path=local(m[1],kind)
            lo,hi=int(m[2] or 1),int(m[3] or 1)
            if not lo<=hi<lo+120:raise Clarify("До 120 кадров на очередь.")
            sha=fingerprint(path)
            items.extend(dict(path=str(path),sha=sha,frame=i) for i in range(lo,hi+1))
        if len(items)>120:raise Clarify("До 120 операций на очередь.")
    key=uuid.uuid4().hex[:12]
    folder().mkdir(exist_ok=True,parents=True)
    save(dict(key=key,gen=gen,kind=kind,items=items,total=len(items),done=[],state="ready"))
    return key

def allowed(d):
    return service.generation()==d["gen"] and not service.stopped(d["key"]).exists()

def program(kind):
    exe=studio19.installed().get(WEB.get(kind,kind.title()))
    if not exe and os.name!="nt":exe=shutil.which("chromium" if kind in WEB else kind)
    if not exe:raise Clarify("Программа не найдена в стандартной папке.")
    return str(exe)

def rendering(src,out,frame,connected):
    args=[program("blender"),"-b","--factory-startup","--disable-autoexec",str(src),
          "-o",str(out/"frame_######"),"-F","PNG","-f",str(frame)]
    proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=FLAGS)
    try:
        until=time.monotonic()+3600
        while proc.poll() is None:
            if not connected() or time.monotonic()>until:raise Clarify("Рендер остановлен.")
            time.sleep(.25)
        if proc.returncode:raise Clarify("Ошибка рендера Blender.")
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
    return [out/f"frame_{frame:06}.png"]

def photoshop_busy():
    import psutil
    return any((p.info["name"] or "").casefold()=="photoshop.exe" for p in psutil.process_iter(["name"]))

def jsx(src,dest,token):
    return """#target photoshop
(function(){
    if ($.getenv("FREEFALL_JOB45")!==%s || app.documents.length) return;
    var doc=null, old=app.displayDialogs;
    try {
        app.displayDialogs=DialogModes.NO;
        doc=app.open(new File(%s));
        doc.saveAs(new File(%s),new PNGSaveOptions(),true,Extension.LOWERCASE);
    } finally {
        if (doc) doc.close(SaveOptions.DONOTSAVECHANGES);
        app.displayDialogs=old;
    }
    if (!app.documents.length) executeAction(charIDToTypeID("quit"),undefined,DialogModes.NO);
})();
"""%(json.dumps(token),json.dumps(src.as_posix()),json.dumps(dest.as_posix()))

def photoshop(src,out,connected):
    import ctypes as c
    from ctypes import wintypes as w
    if os.name!="nt" or photoshop_busy():raise Clarify("Нужен свободный Photoshop для Windows.")
    dest=out/"export.png"
    script=out/"export.jsx"
    token=uuid.uuid4().hex
    script.write_text(jsx(src,dest,token),"ascii")
    user=c.WinDLL("user32",use_last_error=True)
    create=user.CreateDesktopW
    create.argtypes=[w.LPCWSTR,w.LPCWSTR,c.c_void_p,w.DWORD,w.DWORD,c.c_void_p]
    create.restype=w.HANDLE
    user.CloseDesktop.argtypes=[w.HANDLE]
    name="Freefall-"+uuid.uuid4().hex
    handle=create(name,None,None,0,0x01ff,None)
    if not handle:raise Clarify("Недоступен отдельный рабочий стол.")
    try:
        import win32process,win32event,win32api
        startup=win32process.STARTUPINFO()
        startup.lpDesktop=name
        if photoshop_busy() or not connected():raise Clarify("Photoshop занят.")
        exe=program("photoshop")
        args=subprocess.list2cmdline([exe,"-r",str(script)])
        proc,thread,_,_=win32process.CreateProcess(exe,args,None,None,False,0,
            dict(os.environ,FREEFALL_JOB45=token),str(out),startup)
        thread.Close()
        try:
            end=time.monotonic()+300
            while win32event.WaitForSingleObject(proc,250)==win32event.WAIT_TIMEOUT:
                if not connected() or time.monotonic()>end:
                    win32api.TerminateProcess(proc,1)
                    win32event.WaitForSingleObject(proc,5000)
                    raise Clarify("Экспорт Photoshop остановлен.")
            if win32process.GetExitCodeProcess(proc):raise Clarify("Ошибка Photoshop.")
        finally:proc.Close()
    finally:user.CloseDesktop(handle)
    return [dest]

def process(kind,item,out,connected):
    if kind in WEB:
        asyncio.run(asyncio.wait_for(studio19.web(item["query"],out,exe45=program(kind)),90))
        return [out/"match.png",out/"match.txt"]
    src=local(item["path"],kind)
    if fingerprint(src)!=item["sha"]:raise Clarify("Исходный файл изменён.")
    if kind=="blender":files=rendering(src,out,item["frame"],connected)
    elif kind=="photoshop":files=photoshop(src,out,connected)
    elif kind=="libreoffice":
        from isolated_worker import export_pdf
        copy=out/("document"+src.suffix.lower())
        shutil.copyfile(src,copy)
        if office44.validate(copy)!=item["sha"]:raise Clarify("Копия изменена.")
        asyncio.run(asyncio.wait_for(export_pdf(copy,required=True),180))
        files=[copy.with_suffix(".pdf")]
    else:raise Clarify("Неизвестный обработчик.")
    if fingerprint(src)!=item["sha"]:raise Clarify("Документ изменился во время работы.")
    return files

def checksum(files):
    result={}
    for path in files:
        if path.suffix==".png":
            with Image.open(path) as im:im.verify()
        elif path.suffix==".pdf":
            import pypdfium2 as pdf
            with pdf.PdfDocument(str(path)) as doc:
                if not len(doc):raise Clarify("Нет страниц.")
        elif path.suffix!=".txt" or not path.read_text("utf8").strip():raise Clarify("Нет результата.")
        result[path.name]=fingerprint(path)
    if not result:raise Clarify("Пустой результат.")
    return result

def execute(k,worker=process):
    with journal.lock(k):
        d=read(k)
        if not allowed(d) or d["state"]!="ready":return
        root=output(k)
        try:
            root.mkdir(exist_ok=True)
            for i,expected in enumerate(d["done"],1):
                if checksum([root/str(i)/f for f in expected])!=expected:raise Clarify("Изменён готовый результат.")
            while len(d["done"])<d["total"]:
                if not allowed(d):return
                i=len(d["done"])
                dest=root/str(i+1)
                if dest.exists():
                    proof=d.get("publishing")
                    if not proof or checksum([dest/f for f in proof])!=proof:raise Clarify("Папка результата занята.")
                else:
                    with tempfile.TemporaryDirectory(dir=folder()) as tmp:
                        stage=Path(tmp)/"ready"
                        stage.mkdir()
                        files=worker(d["kind"],d["items"][i],Path(tmp),lambda:allowed(d))
                        if not allowed(d):return
                        proof=checksum(files)
                        for f in files:f.rename(stage/f.name)
                        d["publishing"]=proof
                        save(d)
                        stage.rename(dest)
                d["done"].append(proof)
                d.pop("publishing",None)
                save(d)
            d["state"]="done"
            d["items"]=[]
            save(d)
        except Exception as exc:
            d=read(k)
            d["state"]="paused"
            d["error"]=str(exc) if isinstance(exc,Clarify) else type(exc).__name__
            save(d)

async def supervise(gen):
    active={}
    try:
        while gen and service.generation()==gen:
            for kind,(proc,k) in list(active.items()):
                if proc.returncode is not None:
                    if proc.returncode:service.suspend(k)
                    del active[kind]
            for p in sorted(folder().glob("*.job")):
                try:
                    d=read(p.stem)
                    kind=d["kind"]
                    if kind in active or d["state"]!="ready" or not allowed(d):continue
                    if kind=="photoshop" and photoshop_busy():continue
                    script=Path(__file__).resolve().parents[2]/"scripts/recovery43.py"
                    proc=await asyncio.create_subprocess_exec(sys.executable,"-I","-X","utf8",str(script),"studio",p.stem,creationflags=FLAGS)
                    active[kind]=(proc,p.stem)
                except Exception:continue
            await asyncio.sleep(4)
    finally:
        await asyncio.gather(*(proc.wait() for proc,_ in active.values()),return_exceptions=True)

def command(session,text):
    text=text.strip()
    def say(s):session.notify("notice",message=s)
    if text.casefold()=="задачи студии":
        lines=[]
        for p in sorted(folder().glob("*.job"),key=lambda p:p.stat().st_mtime,reverse=True)[:30]:
            try:
                d=read(p.stem)
                state="остановлено" if not allowed(d) else {"ready":"очередь / работа","done":"Results/Studio-"+p.stem,"paused":"пауза · "+d.get("error","")}[d["state"]]
                lines.append(f'{p.stem} · {d["kind"]} · {len(d["done"])}/{d["total"]} · {state}')
            except Exception:lines.append(p.stem+" · ошибка чтения")
        say("\n".join(lines) or "Нет задач студии.")
        return True
    m=re.fullmatch(r"(останови|продолжи) студию ([a-f0-9]{12})",text,re.I)
    if m:
        k=m[2].lower()
        if not record(k).exists():raise Clarify("Нет такой задачи.")
        if m[1].casefold()=="останови":service.suspend(k)
        else:
            with journal.lock(k):
                d=read(k)
                if d["gen"]!=service.generation() or d["state"]=="done":raise Clarify("Задача недоступна.")
                d["state"]="ready"
                save(d)
                service.stopped(k).unlink(missing_ok=True)
        say("Статус изменён · "+k)
        return True
    m=re.fullmatch(r"студия (photoshop|blender|chrome|edge|libreoffice) (.+)",text,re.I)
    if not m:return False
    say("В очереди студии · "+enqueue(m[1].lower(),m[2]))
    return True
