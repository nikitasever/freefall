"""User-controlled sign-in entry for the current build only."""
import asyncio,subprocess,sys,uuid
from pathlib import Path
from freefall import restart43 as service,resume42

async def watch():
    from freefall import office44,studio45,drafts46
    generation=service.generation()
    await asyncio.gather(service.supervise(generation),office44.supervise(generation),studio45.supervise(generation),drafts46.supervise(generation))

def configure(enable,notepad=False):
    import win32com.client
    shell=win32com.client.Dispatch("WScript.Shell")
    path=Path(shell.SpecialFolders("Startup"))/"Freefall v53 Recovery.lnk"
    script=Path(__file__).resolve()
    exe=script.parents[1]/"runtime/pythonw.exe"
    args='-I -X utf8 "'+str(script)+'" watch'
    if path.exists() and shell.CreateShortcut(str(path)).Arguments!=args:
        raise RuntimeError("Отключите восстановление в предыдущей папке Freefall v53.")
    if not enable:
        service.marker().unlink(missing_ok=True)
        (resume42.BASE/"office44.enabled").unlink(missing_ok=True)
        (resume42.BASE/"notepad43").unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        print("Автовосстановление отключено.")
        return
    resume42.BASE.mkdir(parents=True,exist_ok=True)
    (resume42.BASE/"office44.enabled").touch()
    flag=resume42.BASE/"notepad43"
    if notepad:flag.touch()
    else:flag.unlink(missing_ok=True)
    link=shell.CreateShortcut(str(path))
    link.TargetPath=str(exe)
    link.WorkingDirectory=str(script.parents[1])
    link.Arguments=args
    link.Save()
    if not service.generation():service.marker().write_text(uuid.uuid4().hex,"ascii")
    subprocess.Popen([str(exe),"-I","-X","utf8",str(script),"watch"],cwd=script.parents[1])
    print("Автовосстановление включено для новых задач окон.")

if __name__=="__main__":
    if sys.argv[1]=="drafts":
        from freefall.drafts46 import tick
        tick()
    elif sys.argv[1]=="studio":
        from freefall.studio45 import execute
        execute(sys.argv[2])
    elif sys.argv[1]=="office":
        from freefall.office44 import execute
        execute(sys.argv[2])
    elif sys.argv[1]=="watch":
        from freefall._win32 import ensure_dpi_aware
        ensure_dpi_aware()
        with resume42.lock("430043004300"):
            asyncio.run(watch())
    elif sys.argv[1] in ("enable","disable","notepad"):
        configure(sys.argv[1]!="disable",sys.argv[1]=="notepad")
