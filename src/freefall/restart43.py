"""Opt-in recovery after sign-in. Never infer a new target from PID or title alone."""
import asyncio, os, re, time
from dataclasses import asdict
from pathlib import Path
from . import resume42 as journal
from .desktop10 import Target, catalog
from .voice_auto import Clarify

def marker():
    return journal.BASE/"enabled43"

def generation():
    try:
        s=marker().read_text("ascii")
        if re.fullmatch("[0-9a-f]{32}",s):return s
    except (OSError,UnicodeError):pass

def stopped(key):
    return journal.BASE/(key+".stop43")

def suspend(key):
    if re.fullmatch("[0-9a-f]{12}",key):
        stopped(key).touch()

def signature(target):
    import win32gui,win32process,psutil
    p=psutil.Process(target.pid)
    if p.create_time()!=target.born or win32process.GetWindowThreadProcessId(target.hwnd)[1]!=target.pid:
        raise Clarify("Процесс изменился.")
    exe=os.path.normcase(os.path.realpath(p.exe()))
    stat=os.stat(exe)
    return [exe,stat.st_size,stat.st_mtime_ns,win32gui.GetClassName(target.hwnd)]

def enroll(data):
    g=generation()
    if not g:return
    try:
        t=Target(**data["spec"]["target"])
        data["identity43"]=signature(t)
        data["generation43"]=g
        if t.app.casefold()=="notepad" and (journal.BASE/"notepad43").is_file():
            data["text43"]=text_file(t)
    except Exception:
        # Manual v42 recovery remains available for inaccessible applications.
        return

def eligible(data,g):
    return bool(g and data.get("generation43")==g and data.get("identity43")
        and (not data["pending"] or journal.possible(data)) and data["frame"] and not stopped(data["key"]).exists())

def select(data,windows,identify=None):
    identify=identify or signature
    old=Target(**data["spec"]["target"])
    if old in windows:return None
    choices=[w for w in windows if w.app.casefold()==old.app.casefold() and w.title==old.title]
    if len(choices)!=1 or identify(choices[0])!=data["identity43"]:return None
    return choices[0]

def inactive(t):
    import win32gui
    from .background28 import root_owner
    front=win32gui.GetForegroundWindow()
    return bool(front and root_owner(front)!=root_owner(t.hwnd))

def verify(data,spec):
    t=Target(**spec["target"])
    if (not eligible(data,generation()) or dict(spec,target=data["spec"]["target"])!=data["spec"]
            or select(data,catalog())!=t or not inactive(t)):
        raise Clarify("Не удалось однозначно определить фоновое окно.")
    from .windows7 import capture
    full=spec["op"] not in ("monitor","visual16")
    if data.get("text43") and text_file(t)!=data["text43"]:
        raise Clarify("Документ изменился.")
    if (not journal.possible(data) and journal.digest(capture(t.hwnd,full=full))!=data["frame"]) or not inactive(t):
        raise Clarify("Кадр изменился. Автоматическое продолжение остановлено.")

def plan(key,g,windows):
    with journal.lock(key):
        d=journal.load(key)
        if not eligible(d,g):return
        t=select(d,windows)
        if not t and d.get("text43"):reopen(key,d,windows)
        if t and inactive(t):
            return dict(d["spec"],target=asdict(t),resume42=key,automatic43=True)

def status(key,msg):
    path=journal.BASE/(key+".status43")
    try:
        if not path.exists() or path.read_text("utf8")!=msg:
            path.write_text(msg,"utf8")
    except OSError:pass

async def restore(key,spec):
    from direct_worker import launch
    def report(state,message):
        if state in ("done","failed","paused","running"):
            status(key,{"done":"готово","failed":"требуется проверка","paused":"пауза","running":"выполняется"}[state])
    try:
        await asyncio.wait_for(launch(spec["target"]["app"],dict(desktop=spec),report),
                               None if spec["op"]=="monitor" else 900)
    except Exception:
        status(key,"обработка прервана")

async def supervise(g):
    active={}
    retry={}
    try:
        while g and generation()==g:
            for k,(job,h) in list(active.items()):
                if stopped(k).exists():job.cancel()
                if job.done():
                    await asyncio.gather(job,return_exceptions=True)
                    del active[k]
            keys={p.stem for p in journal.BASE.glob("*.state") if re.fullmatch("[a-f0-9]{12}",p.stem)}
            retry={k:v for k,v in retry.items() if k in keys}
            if keys-active.keys():
                try:windows=catalog()
                except Exception:
                    await asyncio.sleep(4)
                    continue
                for key in sorted(keys-active.keys()):
                    if len(active)>=6:break
                    try:
                        if stopped(key).exists():continue
                        spec=plan(key,g,windows)
                        if not spec:continue
                        t=Target(**spec["target"])
                        if any(h==t.hwnd for _,h in active.values()):continue
                        prior,count,deadline=retry.get(key,(None,0,0))
                        if prior!=t:count=0
                        elif count>=3 or time.monotonic()<deadline:continue
                        retry[key]=(t,count+1,time.monotonic()+[15,60,180][count])
                        active[key]=(asyncio.create_task(restore(key,spec)),t.hwnd)
                    except (Clarify,FileNotFoundError):continue
                    except Exception:status(key,"ошибка проверки")
            await asyncio.sleep(4)
    finally:
        tasks=[j for j,_ in active.values()]
        for job in tasks:job.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)

def command(session,text):
    text=text.casefold().strip().rstrip(".!?")
    m=re.fullmatch(r"останови восстановление ([0-9a-f]{12})",text)
    if m:
        if not (journal.BASE/(m[1]+".state")).exists():raise Clarify("Нет такой записи.")
        suspend(m[1])
        session.notify("notice",message="Автовосстановление этой задачи отключено.")
        return True
    if text!="статус восстановления":return False
    g=generation()
    lines=["Автовосстановление включено" if g else "Автовосстановление выключено"]
    for path in sorted(journal.BASE.glob("*.state")):
        try:
            d=journal.load(path.stem)
            f=path.with_suffix(".status43")
            state=(f.read_text("utf8") if f.exists() else "ожидание окна") if eligible(d,g) else "только вручную"
        except Exception:state="ошибка чтения"
        lines.append(path.stem+" · "+state)
    done=[p for p in journal.BASE.glob("*.status43") if not p.with_suffix(".state").exists()]
    for path in sorted(done,key=lambda f:f.stat().st_mtime,reverse=True)[:5]:
        lines.append(path.stem+" · "+path.read_text("utf8"))
    session.notify("notice",message="\n".join(lines))
    return True

def classic(t):
    # Only the Windows 10 inbox editor supports this launch contract here.
    import sys,win32api
    exe=Path(win32api.GetSystemDirectory())/"notepad.exe"
    return (sys.getwindowsversion().build<22000 and t.app.casefold()=="notepad"
            and not t.title.startswith("*") and exe.is_file() and exe)

def text_file(t):
    import psutil
    exe=classic(t)
    if not exe:return
    p=psutil.Process(t.pid)
    if p.create_time()!=t.born or not os.path.samefile(exe,p.exe()):return
    args=p.cmdline()
    if len(args)!=2:return
    path=Path(args[1])
    if not re.fullmatch("[a-zA-Z]:",path.drive) or not path.is_absolute():return
    if path.suffix.casefold()!=".txt" or ":" in str(path)[2:] or not t.title.startswith(path.name+" - "):return
    import ctypes
    if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))!=3:return
    if path.resolve(strict=True)!=path or not path.is_file() or path.stat().st_size>4_000_000:return
    import hashlib
    return [str(path),hashlib.sha256(path.read_bytes()).hexdigest()]

def reopen(key,data,windows):
    import hashlib,subprocess,psutil
    t=Target(**data["spec"]["target"])
    if not data.get("text43") or not (journal.BASE/"notepad43").is_file():return
    if any(w.app.casefold()==t.app.casefold() for w in windows):return
    if any((p.info["name"] or "").casefold()=="notepad.exe" for p in psutil.process_iter(["name"])):return
    exe=classic(t)
    if not exe:return
    name,checksum=data["text43"]
    path=Path(name)
    if (path.suffix.casefold()!=".txt" or path.resolve(strict=True)!=path or path.stat().st_size>4_000_000
            or hashlib.sha256(path.read_bytes()).hexdigest()!=checksum):return
    info=exe.stat()
    if [os.path.normcase(os.path.realpath(exe)),info.st_size,info.st_mtime_ns]!=data["identity43"][:3]:return
    stamp=journal.BASE/(key+".opened43")
    boot=str(int(psutil.boot_time()))
    if stamp.exists() and stamp.read_text()==boot:return
    if not eligible(data,generation()):return
    stamp.write_text(boot)
    startup=subprocess.STARTUPINFO()
    startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow=4  # SW_SHOWNOACTIVATE
    subprocess.Popen([str(exe),name],startupinfo=startup,cwd=exe.parent)
