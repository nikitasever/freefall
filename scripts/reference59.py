"""Explicit local Paint demo. No cloud requests."""
from pathlib import Path
import time
from freefall import map58,apps59
from freefall.voice_auto import Clarify


ROOT=Path(__file__).resolve().parents[1]


def main():
    import win32gui,win32api
    from freefall._win32 import ensure_dpi_aware
    from freefall.desktop10 import catalog
    ensure_dpi_aware()
    folder=ROOT/"Results"
    source=folder/"Reference.png"
    if not source.exists():
        source=ROOT/"examples"/"rocket5905.png"
    print("Образец",source)
    print("Разверните палитру Paint. Для старта нужен белый холст, для продолжения — прежний рисунок.")
    print("После подтверждения у вас будет 8 секунд для перехода в Paint.")
    print("Мышь будет занята. Движение мыши или Esc остановит рисование.")
    reply=input("ДА — начать, ПРОДОЛЖИТЬ — продолжить рисунок на том же холсте > ").strip().casefold()
    if reply not in ("да","продолжить"):
        return
    for i in range(8,0,-1):
        if win32api.GetAsyncKeyState(27)&0x8000:
            return
        print(i,flush=True)
        time.sleep(1)
    h=win32gui.GetForegroundWindow()
    targets=[t for t in catalog() if t.hwnd==h and t.app.lower()=="mspaint"]
    if len(targets)!=1:
        raise Clarify("Активное окно не Paint.")
    target=targets[0]
    reader=map58.Reader("mspaint.exe",lambda:True,h)
    token=apps59.stamp(reader,"draw")
    print(map58.run("mspaint.exe","goal",0,folder,lambda:True,lambda *a:print(*a,flush=True),
        confirmed=True,binding=[h,target.pid,target.born],goals=[["resume" if reply=="продолжить" else "reference","Paint",token]],app_provider="offline"))


if __name__=="__main__":
    try:
        main()
    except Clarify as exc:
        print("Остановлено ·",exc)
        raise SystemExit(1)
