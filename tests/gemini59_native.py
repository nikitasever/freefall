"""Real Windows integration tests, isolated instances only."""
import subprocess, tempfile, time, os
from pathlib import Path
from freefall import map58
from freefall._win32 import ensure_dpi_aware
import psutil
ensure_dpi_aware()


def check(exe, args, parent=None):
    app = exe.name.lower()
    if any(p.info["name"].lower()==app for p in psutil.process_iter(["name"]) if p.info["name"]):
        raise RuntimeError("Close existing instance before testing " + app)
    info = subprocess.STARTUPINFO()
    info.dwFlags = subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 4
    with tempfile.TemporaryDirectory() as folder:
        child = subprocess.Popen([str(exe), *args], startupinfo=info)
        try:
            time.sleep(3)
            ui = map58.Reader(app,lambda:True)
            assert ui.win.proc.pid == child.pid
            if not parent:
                with tempfile.TemporaryDirectory() as d:
                    (Path(d)/"Sample"/"Nested").mkdir(parents=True)
                    check(Path(os.environ["ProgramFiles"])/"7-Zip"/"7zFM.exe",[d],child)
            else:
                assert map58.Reader("msinfo32.exe",lambda:True).win.proc.pid==parent.pid
                asyncio.run(test(Path(folder),ui))
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)


import asyncio,sys,wave
from types import SimpleNamespace
from freefall import gemini59 as g,work54
from freefall.config import load_config
from freefall.providers import get_provider
from freefall.audio.stt import make_stt
from unified_worker import Session


async def test(folder,ui):
    config=load_config()
    name="gemini:gemini-3.5-flash-lite"
    with wave.open(sys.argv[1],"rb") as wav:
        assert wav.getsampwidth()==2 and wav.getnchannels()==1
        text=await make_stt(name,config).transcribe(wav.readframes(wav.getnframes()),wav.getframerate())
    print(text,flush=True)
    from direct_worker import DirectPool
    events=[]
    pool=DirectPool(notify=lambda event,**kwargs:events.append(kwargs))
    noop=SimpleNamespace(interrupt=lambda:None)
    session=SimpleNamespace(provider=get_provider(name,config),provider_name=name,
            office=pool,project=noop,talk=noop,
            notify=lambda event,message:print(event,message,flush=True))
    async def ask(phrase,app,write):
        Session.accept(session,phrase)
        assert session.preview59[2]==app
        Session.accept(session,"Разрешаю анализ окна.")
        await session.planning59
        if write:
            assert session.preview59 and not pool.active
            goals=session.preview59[-1]
            assert [v[0] for v in goals]==["section","section"] and goals[0][1].casefold().endswith("мультимедиа")
            Session.accept(session,"Выполняй план.")
        _,worker=pool.active["Интерфейс/"+app]
        assert await worker, events[-1].get("message")
        assert events[-1]["state"]=="done"
        result=events[-1]["message"]
        print(result)
        return result
    focus=ui.win.gui.GetForegroundWindow()
    assert "Добавить" in await ask("Покажи, где в 7-Zip находится кнопка добавления в архив", "7zfm.exe",False)
    result=await ask(text,"msinfo32.exe",True)
    assert "Мультимедиа" in result and ui.win.gui.GetForegroundWindow()==focus


if __name__=="__main__":
    check(Path(os.environ["SystemRoot"])/"System32"/"msinfo32.exe",[])
