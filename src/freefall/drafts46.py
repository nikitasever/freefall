"""Opt-in snapshots of one identified document. Never restore over a live file."""
import asyncio,hashlib,json,os,re,sys,tempfile,time,uuid
from pathlib import Path
from . import office44,resume42 as journal,restart43 as svc
from .recovery import protect
from .voice_auto import Clarify

TYPES={"photoshop":(".psd","Documents"),"word":(".txt","Documents"),"excel":(".xlsx","Workbooks"),
       "powerpoint":(".pptx","Presentations"),"блокнот":(".txt",None)}
LIMIT=32*1024*1024

def base():return journal.BASE/"drafts46"
def file(k):
    if not re.fullmatch("[a-f0-9]{12}",k):raise Clarify("Неверный номер.")
    return base()/(k+".draft")

def read(k):
    import base64
    d=json.loads(protect(file(k).read_bytes(),True))
    if d["key"]!=k:raise Clarify("Ошибка записи.")
    d["body"]=base64.b64decode(d["body"],validate=True)
    if hashlib.sha256(d["body"]).hexdigest()!=d["sha"]:raise Clarify("Повреждён черновик.")
    return d

def save(d):
    import base64
    p=file(d["key"])
    tmp=p.with_suffix(".tmp")
    data=dict(d,body=base64.b64encode(d["body"]).decode())
    with tmp.open("wb") as stream:
        stream.write(protect(json.dumps(data).encode()))
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(p)

def capture(app,expected):
    import pythoncom,win32process,psutil
    pythoncom.CoInitialize()
    try:
        if app=="блокнот":
            from .desktop10 import catalog,pattern
            import comtypes.client as client
            windows=[t for t in catalog() if t.app.casefold()=="notepad"]
            if len(windows)!=1:raise Clarify("Оставьте одно окно Блокнота.")
            t=windows[0]
            binding=[t.hwnd,t.pid,t.born,t.title.lstrip("*")]
            if expected and expected!=binding:raise Clarify("Окно изменилось.")
            ui=client.GetModule("UIAutomationCore.dll")
            api=client.CreateObject(ui.CUIAutomation,interface=ui.IUIAutomation)
            root=api.ElementFromHandle(t.hwnd)
            cond=api.CreateOrCondition(*[api.CreatePropertyCondition(30003,v) for v in (50004,50030)])
            rows=root.FindAll(4,cond)
            editors=[]
            for n in range(rows.Length):
                obj=rows.GetElement(n)
                if (obj.CurrentProcessId==t.pid and not obj.CurrentIsPassword and not obj.CurrentIsOffscreen
                        and obj.CurrentClassName.casefold() in ("edit","richeditd2dpt","richedit50w")):
                    editors.append(obj)
            if len(editors)!=1:raise Clarify("Нужен один видимый редактор.")
            text=pattern(editors[0],10014,ui.IUIAutomationTextPattern).DocumentRange.GetText(-1)
            if t not in catalog():raise Clarify("Окно изменилось.")
            return binding,text.encode("utf8")
        from win32com.client import GetActiveObject
        server=GetActiveObject(app+".Application")
        if app=="photoshop":
            from win32com.client import Dispatch
            if server.Documents.Count!=1:raise Clarify("Оставьте один документ Photoshop.")
            doc=server.ActiveDocument
            peers=[p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower()=="photoshop.exe"]
            if len(peers)!=1:raise Clarify("Нужен один экземпляр Photoshop.")
            binding=[peers[0].pid,peers[0].create_time(),int(doc.ID),str(doc.Name)]
            if expected and binding!=expected:raise Clarify("Сменился документ.")
            with tempfile.TemporaryDirectory(dir=base()) as td:
                p=Path(td)/"draft.psd"
                opts=Dispatch("Photoshop.PhotoshopSaveOptions")
                opts.Layers=True
                doc.SaveAs(str(p),opts,True)
                if p.stat().st_size>LIMIT:raise Clarify("Черновик больше 32 МиБ.")
                body=p.read_bytes()
                if not body.startswith(b"8BPS") or int(server.ActiveDocument.ID)!=binding[2]:
                    raise Clarify("Не удалось проверить PSD.")
                return binding,body
        ext,collection=TYPES[app]
        docs=getattr(server,collection)
        if docs.Count!=1 or server.Windows.Count!=1:raise Clarify("Оставьте один открытый документ.")
        doc=docs.Item(1)
        hwnd=int(server.Windows.Item(1).Hwnd if app=="word" else server.Hwnd)
        pid=win32process.GetWindowThreadProcessId(hwnd)[1]
        binding=[hwnd,pid,psutil.Process(pid).create_time(),str(doc.FullName)]
        if expected and binding!=expected:raise Clarify("Сменился документ.")
        if app=="word":
            body=doc.Content.Text.replace("\r","\n").encode("utf8")
        else:
            if doc.Path and Path(doc.FullName).suffix.lower()!=ext:raise Clarify("Поддерживаются только XLSX и PPTX.")
            if app=="excel" and doc.FileFormat!=51:raise Clarify("Нужен формат XLSX.")
            with tempfile.TemporaryDirectory(dir=base()) as td:
                p=Path(td)/("draft"+ext)
                if app=="excel":doc.SaveCopyAs(str(p))
                else:doc.SaveCopyAs(str(p),24)
                if p.stat().st_size>LIMIT:raise Clarify("Черновик больше 32 МиБ.")
                office44.validate(p)
                body=p.read_bytes()
        if docs.Count!=1 or doc._oleobj_!=docs.Item(1)._oleobj_ or str(doc.FullName)!=binding[-1]:
            raise Clarify("Документ изменился во время копирования.")
        return binding,body
    finally:pythoncom.CoUninitialize()

def snapshot(app,k=None,reader=capture):
    gen=svc.generation()
    if not gen:raise Clarify("Включите восстановление v46.")
    base().mkdir(parents=True,exist_ok=True)
    k=k or uuid.uuid4().hex[:12]
    with journal.lock(k):
        old=read(k) if file(k).exists() else None
        if old and (old["gen"]!=gen or old["state"]!="watch" or old["boot"]!=office44.boot()):return
        binding,body=reader(app,old["binding"] if old else None)
        if old and binding!=old["binding"]:raise Clarify("Сменился документ.")
        if not body.strip() or len(body)>LIMIT:raise Clarify("Пустой или слишком большой черновик.")
        sha=hashlib.sha256(body).hexdigest()
        if old and old["sha"]==sha:return k
        if gen!=svc.generation():return
        save(dict(key=k,app=app,binding=binding,body=body,sha=sha,boot=office44.boot(),
                  gen=gen,state="watch",stamp=int(time.time())))
        return k

def export(d):
    dest=journal.BASE.parent/("Draft-"+d["key"]+"-"+d["sha"][:12]+TYPES[d["app"]][0])
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=base()) as td:
            p=Path(td)/dest.name
            p.write_bytes(d["body"])
            if hashlib.sha256(p.read_bytes()).hexdigest()!=d["sha"]:raise Clarify("Ошибка записи.")
            p.rename(dest)
    if dest.is_symlink() or hashlib.sha256(dest.read_bytes()).hexdigest()!=d["sha"]:
        raise Clarify("Файл восстановления уже изменён.")
    return dest.name

def tick():
    for path in base().glob("*.draft"):
        try:
            k=path.stem
            d=read(k)
            if d["state"] not in ("watch","копирование остановлено") or d["gen"]!=svc.generation():continue
            if d["boot"]!=office44.boot():
                with journal.lock(k):
                    d=read(k)
                    if d["state"] in ("watch","копирование остановлено") and d["gen"]==svc.generation():
                        d["state"]="Results/"+export(d)
                        save(d)
            elif d["state"]=="watch":
                try:snapshot(d["app"],k)
                except Exception:
                    with journal.lock(k):
                        d=read(k)
                        if d["state"]=="watch":
                            d["state"]="копирование остановлено"
                            save(d)
        except Exception:continue

async def supervise(gen):
    while gen and svc.generation()==gen:
        if any(base().glob("*.draft")):
            script=Path(__file__).resolve().parents[2]/"scripts/recovery43.py"
            proc=await asyncio.create_subprocess_exec(sys.executable,"-I",str(script),"drafts",
                    creationflags=0x08000000 if os.name=="nt" else 0)
            try:await asyncio.wait_for(proc.wait(),45)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        await asyncio.sleep(20)

def command(session,text):
    text=text.strip().casefold()
    m=re.fullmatch(r"черновик (word|excel|powerpoint|photoshop|блокнот)",text)
    if m:
        try:key=snapshot(m[1])
        except Clarify:raise
        except Exception as exc:raise Clarify("Не удалось прочитать один открытый документ.") from exc
        session.notify("notice",message="Черновик · "+key)
        return True
    if text=="черновики":
        lines=[]
        for path in base().glob("*.draft"):
            try:
                d=read(path.stem)
                state=d["state"]
                if state=="watch":state="наблюдение" if d["gen"]==svc.generation() else "выключено"
                lines.append(f'{path.stem} · {d["app"]} · {time.strftime("%d.%m %H:%M",time.localtime(d["stamp"]))} · {state}')
            except Exception:lines.append(path.stem+" · ошибка чтения")
        session.notify("notice",message="\n".join(lines) or "Черновиков нет.")
        return True
    m=re.fullmatch(r"(верни|забудь) черновик ([0-9a-f]{12})",text)
    if not m:return False
    k=m[2]
    with journal.lock(k):
        if not file(k).exists():raise Clarify("Не найден черновик.")
        if m[1]=="верни":msg="Results/"+export(read(k))
        else:
            file(k).unlink()
            msg="Черновик удалён."
    session.notify("notice",message=msg)
    return True
