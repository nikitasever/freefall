"""Resolve names locally. No shell, user-supplied arguments, focus repair or global input."""
import asyncio,os,re,subprocess,time
from pathlib import Path
from .voice_auto import Clarify

NAMES={
 "winword":("ворд","ворде","word","майкрософт ворд","microsoft word"),
 "excel":("эксель","экселе","эксэль","ексель","excel","microsoft excel","икс эль"),
 "mspaint":("пэйнт","пейнт","пейнте","пэинт","paint","пэйнте","пэйнд"),
 "msedge":("браузер","браузере","эдж","edge","microsoft edge"),
 "chrome":("хром","хроме","гугл хром","google chrome"),
 "firefox":("фаерфокс","файрфокс","мазила","mozilla firefox"),
 "notepad":("блокнот","блокноте","notepad"),
 "powerpnt":("пауэрпоинт","powerpoint","пауэр поинт"),
 "photoshop":("фотошоп","adobe photoshop"),"blender":("блендер",),
 "krita":("крита",),"inkscape":("инкскейп",),"code":("визуал студио код","vs code","visual studio code"),
 "calculatorapp":("калькулятор",),"soffice":("либре офис","libreoffice"),
}
def norm(text):
    return " ".join(text.casefold().replace("ё","е").strip(" ,.?!").split())

def name(text,names=None):
    text=norm(text)
    found=[k for k,v in (names or NAMES).items() if text in (k,*v)]
    if len(found)!=1:raise Clarify("Неизвестное или неоднозначное приложение. Скажите «Поток приложения».")
    return found[0]

def trusted(path,app):
    if app not in NAMES or os.name!="nt":return False
    roots=[Path(os.environ[k]).resolve() for k in ("ProgramFiles","ProgramFiles(x86)") if os.getenv(k)]
    system=Path(os.environ["SystemRoot"])/"System32"
    return (path.name.casefold()==app+".exe" and path.is_file() and
            (any(path.is_relative_to(r) for r in roots) or
             (app in ("mspaint","notepad") and path.parent==system.resolve())))

def installed():
    if os.name!="nt":return {}
    import winreg
    found={}
    for app in NAMES:
        paths=[Path(os.environ["SystemRoot"])/"System32"/(app+".exe")]
        for flag in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\"+app+".exe",0,winreg.KEY_READ|flag) as k:
                    raw=os.path.expandvars(winreg.QueryValueEx(k,None)[0].strip('"'))
                    if not raw.startswith("\\\\") and Path(raw).is_absolute():paths.append(Path(raw))
            except OSError:pass
        for key in ("ProgramFiles","ProgramFiles(x86)"):
            if not os.getenv(key):continue
            base=Path(os.environ[key])
            for sub in ("Microsoft Office/root/Office16","Microsoft Office/Office16","Microsoft/Edge/Application",
                        "Google/Chrome/Application","Mozilla Firefox","Microsoft VS Code","LibreOffice/program","Krita (x64)/bin","Inkscape/bin"):
                paths.append(base/sub/(app+".exe"))
            if app in ("blender","photoshop"):
                paths.extend(base.glob(("Blender Foundation/Blender */" if app=="blender" else "Adobe/Adobe Photoshop */")+app+".exe"))
        for candidate in paths:
            try:
                p=candidate.resolve(strict=True)
                if trusted(p,app):
                    found[app]=p
                    break
            except OSError:continue
    return found

def front():
    import win32gui
    return win32gui.GetForegroundWindow()

def spawn(app,path):
    if not trusted(path.resolve(strict=True),app) or path.resolve()!=path:
        raise Clarify("Установка изменилась.")
    si=subprocess.STARTUPINFO()
    si.dwFlags|=subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow=4
    args={"winword":["/w"],"excel":["/x"]}.get(app,[])
    return subprocess.Popen([str(path),*args],cwd=path.parent,startupinfo=si,shell=False)

def owner(target,path):
    import psutil
    try:
        proc=psutil.Process(target.pid)
        return proc.create_time()==target.born and Path(proc.exe()).resolve()==path
    except (OSError,psutil.Error):return False

async def ensure(app,focus,path,windows,timeout=22):
    def check():
        if not focus or front()!=focus:raise Clarify("Активное окно изменилось. Дальнейшие действия остановлены.")
    check()
    existing=[w for w in windows if w.app.casefold()==app]
    if len(existing)>1:raise Clarify("Оставьте одно окно приложения.")
    if existing:return existing[0]
    if not path:raise Clarify("Не найден доверенный путь для "+app+". Откройте приложение вручную.")
    from .desktop10 import catalog
    check()
    process=spawn(app,path)
    deadline=time.monotonic()+timeout
    previous=None
    since=0
    while time.monotonic()<deadline:
        await asyncio.sleep(.12)
        check()
        current=await asyncio.to_thread(catalog)
        check()
        matches=[w for w in current if w.app.casefold()==app]
        if len(matches)>1:raise Clarify("После запуска появилось несколько окон.")
        target=matches[0] if matches else None
        if target!=previous:
            previous=target
            since=time.monotonic()
        if target and time.monotonic()-since>.65 and owner(target,path):
            check()
            return target
    raise Clarify("Запуск окна не подтверждён. Повторного запуска не будет.")
