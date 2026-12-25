"""Run explicitly on Windows. Own disposable Edge profile, Word document, blank Paint only."""
import os,sys,time,tempfile,subprocess,asyncio
from pathlib import Path
from freefall import desktop10 as desk, map58
from freefall._win32 import ensure_dpi_aware
ensure_dpi_aware()


def wait_window(name):
    for _ in range(40):
        found=[t for t in desk.catalog() if t.app.lower()==name]
        if len(found)==1:
            time.sleep(1)
            if found[0] in desk.catalog():return found[0]
        time.sleep(.25)
    raise RuntimeError("no unique "+name)


def edge(folder):
    web=folder/"www"
    web.mkdir()
    page=web/"page.html"
    (web/"next.html").write_text("<title>Destination</title><h1>Local test passed</h1>")
    page.write_text('<title>Scroll Check 5903</title><a href="/next.html">Next page</a>' +"".join(
        f'<h1 style="padding:40px;background:#{i*13339%16777216:06x};color:white">Section {i}</h1>' for i in range(50)))
    from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
    import threading,functools
    server=ThreadingHTTPServer(("127.0.0.1",0),functools.partial(SimpleHTTPRequestHandler,directory=str(web)))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    exe=Path(os.environ["ProgramFiles(x86)"])/"Microsoft/Edge/Application/msedge.exe"
    child=subprocess.Popen([str(exe),"--user-data-dir="+str(folder/"profile"),"--disable-sync",
        "--no-first-run","--no-default-browser-check","--disable-background-networking",
        "--disable-backgrounding-occluded-windows","--disable-renderer-backgrounding","--disable-features=CalculateNativeWinOcclusion","--window-position=650,120","--window-size=760,600","--force-renderer-accessibility","--app=http://127.0.0.1:"+str(server.server_port)+"/page.html"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    t=wait_window("msedge")
    assert t.pid==child.pid and "Scroll Check 5903" in t.title
    return child,t


def close_browser(proc,t):
    import win32gui,win32process
    if proc.poll() is None and win32process.GetWindowThreadProcessId(t.hwnd)[1]==proc.pid:
        win32gui.PostMessage(t.hwnd,0x10,0,0)
        proc.wait(timeout=12)


from unified_worker import Session
from direct_worker import DirectPool
from freefall.config import load_config
from freefall.providers import get_provider
from types import SimpleNamespace
import win32gui,win32process


async def ask(text,target,op):
    name="gemini:gemini-3.5-flash-lite"
    if len(sys.argv)>2:
        import wave
        from freefall.audio.stt import make_stt
        with wave.open(sys.argv[2],"rb") as wav:
            assert wav.getnchannels()==1 and wav.getsampwidth()==2
            text=await make_stt(name,load_config()).transcribe(wav.readframes(wav.getnframes()),wav.getframerate())
        print(text,flush=True)
    events=[]
    def notify(event,**kwargs):
        events.append(kwargs)
        print(event,kwargs.get("state",""),kwargs["message"][:180],flush=True)
    pool=DirectPool(notify=notify)
    noop=SimpleNamespace(interrupt=lambda:None)
    session=SimpleNamespace(provider=get_provider(name,load_config()),provider_name=name,
                            project=noop,talk=noop,office=pool,notify=notify)
    Session.accept(session,text)
    assert session.preview59[3][0]==target.hwnd
    Session.accept(session,"Разрешаю анализ окна")
    await session.planning59
    assert session.preview59 and session.preview59[-1][0][0]==op
    Session.accept(session,"Рисуй мышью" if op=="draw" else "Выполняй план")
    task=next(iter(pool.active.values()))[1]
    ok=await task
    if not ok: raise RuntimeError(events[-1].get("message"))
    assert events[-1]["state"]=="done"


def test(folder,mode):
    from win32com.client import DispatchEx
    if any(t.app.lower()==("msedge" if mode=="link" else mode) for t in desk.catalog()):
        raise RuntimeError("Use separate windows")
    if mode=="winword":
        word=DispatchEx("Word.Application")
        doc=word.Documents.Add()
        word.Visible=True
        try:
            t=wait_window("winword")
            assert word.ActiveWindow.Hwnd==t.hwnd
            fg=subprocess.Popen(["charmap.exe"])
            try:
                time.sleep(2)
                asyncio.run(ask("В Ворде напиши два коротких предложения о весеннем лесе",t,"append"))
                assert len(doc.Content.Text)>25
            finally:
                fg.terminate()
                fg.wait()
        finally:
            doc.Close(0)
            word.Quit(0)
    if mode in ("msedge","link"):
        proc,t=edge(folder)
        try:
            time.sleep(4)
            print("Edge active",win32gui.GetForegroundWindow()==t.hwnd,flush=True)
            if mode=="link":
                asyncio.run(ask("В браузере открой ссылку Next page",t,"link"))
            else:
                asyncio.run(ask("Прокрути страницу в браузере вниз",t,"scroll"))
        finally:
            close_browser(proc,t)
    if mode=="mspaint":
        subprocess.Popen(["mspaint.exe"])
        t=wait_window("mspaint")
        assert "Без имени" in t.title or "Безымян" in t.title or "Untitled" in t.title
        asyncio.run(ask("В Paint нарисуй простой домик с треугольной крышей, окошком и дверью",t,"draw"))


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        test(Path(d),sys.argv[1])
