"""Coordinate Edge and a live Paint worker at mouse-up boundaries."""
import os
import re
import subprocess
import time
from pathlib import Path
from .voice_auto import Clarify


def website(phrase):
    from .live.intent36 import ALIASES,SITE_URLS
    m=re.fullmatch(r"(?:открой(?:те)?|покажи) (?:мне )?(.+?)(?: в (?:microsoft |майкрософт )?(?:edge|эдж|эдже))?",phrase.strip().rstrip(".!?" ),re.I)
    if m:
        return next((site for site in SITE_URLS if m[1].casefold() in ALIASES[site]),None)


class Gate:
    def __init__(self,name):
        import win32event as ev
        if not re.fullmatch("[a-f0-9]{32}",name):
            raise Clarify("Некорректный канал Paint.")
        self.held=False
        self.ev=ev
        self.ready=ev.CreateEvent(None,True,False,r"Local\FreefallReady-"+name)
        key="Local\\FreefallPaint-"+name
        self.lock=ev.CreateMutex(None,False,key)
        self.request=ev.CreateEvent(None,True,False,key+"-request")

    def acquire(self,alive):
        deadline=time.monotonic()+15
        while alive():
            result=self.ev.WaitForSingleObject(self.lock,50)
            if result==0:
                self.held=True
                return
            if result!=258 or time.monotonic()>deadline:
                raise Clarify("Не удалось дождаться безопасной границы штриха.")
        raise InterruptedError

    def release(self):
        if self.held:
            self.ev.ReleaseMutex(self.lock)
            self.held=False

    def boundary(self,ui,read):
        ev=self.ev
        if ev.WaitForSingleObject(self.request,0)!=0:
            return
        before=read().tobytes()
        self.release()
        try:
            ev.WaitForSingleObject(self.request,500)
        finally:
            self.acquire(ui.alive)
        if read().tobytes()!=before:
            raise Clarify("Холст изменился при открытии браузера.")


def open_site(site,channel,paint,alive,report):
    import pythoncom
    from .live.intent36 import SITE_URLS
    if site not in SITE_URLS:
        raise Clarify("Неизвестный сайт.")
    pythoncom.CoInitialize()
    gate=None
    try:
        if channel:
            gate=Gate(channel)
            gate.ev.SetEvent(gate.request)
            try:
                gate.acquire(alive)
            finally:
                gate.ev.ResetEvent(gate.request)
        try:
            if not alive():
                raise InterruptedError
            report("running","Ищу вкладку "+site+" в Microsoft Edge.")
            return show_site(site,paint,alive)
        finally:
            if gate:
                gate.release()
    finally:
        pythoncom.CoUninitialize()


def show_site(site,paint,alive):
    import win32gui as gui
    from .live import intent36 as tabs,side36 as side
    from .capture.windows import list_windows,_exe_matches
    def edge(h):
        import win32process
        return gui.IsWindow(h) and _exe_matches(win32process.GetWindowThreadProcessId(h)[1],"msedge")
    def matches():
        return [t for t in tabs.browser_tabs(site) if edge(t[0])]
    def restore():
        fg=side.foreground()
        if paint and fg and fg!=paint and edge(fg):
            side.refocus(paint,fg)
            time.sleep(.06)
    if paint:
        bounds=side.layout(paint)
        if not bounds or gui.GetWindowRect(paint)[2]>bounds[2]+8 or side.foreground()!=paint:
            raise Clarify("Справа от Paint нет места или изменился фокус.")
    found=matches()
    if not found:
        for w in list_windows():
            if w.minimized and not w.cloaked and edge(w.hwnd) and alive():
                gui.ShowWindow(w.hwnd,4)
                time.sleep(.25)
                restore()
                found=matches()
                if found:
                    break
                gui.ShowWindow(w.hwnd,7)
    if not found and alive():
        exe=next((p for key in ("ProgramFiles(x86)","ProgramFiles","LOCALAPPDATA") if os.getenv(key)
                  and (p:=Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()),None)
        if not exe or (paint and side.foreground()!=paint):
            raise Clarify("Edge недоступен или изменился фокус.")
        subprocess.Popen([str(exe),tabs.SITE_URLS[site]])
        for _ in range(45):
            time.sleep(.16)
            restore()
            if not alive():
                raise InterruptedError
            found=matches()
            if found:
                break
    restore()
    if not alive():
        raise InterruptedError
    if found:
        if paint:
            ok=side.show(paint,site,alive,found)
        else:
            ok=tabs.activate_tab(found,site,alive)
        if ok:
            return site+" · Microsoft Edge"+(" рядом с Paint" if paint else "")
    raise Clarify("Не удалось подтвердить вкладку "+site+". Повторный запуск отключён.")
