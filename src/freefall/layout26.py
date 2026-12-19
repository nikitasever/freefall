"""Reposition explicit background targets using Win32 work areas, without activation."""
import re
import time
from . import desktop10,editor24
from .dialog9 import Draft,CONFIRM
from .voice_auto import Clarify

ORD=["первый","второй","третий","четвёртый","пятый","шестой"]
CASES=["первом","втором","третьем","четвёртом","пятом","шестом"]
MON=r"(?:на )?(\d+|"+"|".join(ORD+CASES)+r") монитор(?:е)?"
SIDE=r"(слева|справа|налево|направо|сверху|снизу|по центру|на весь экран)"
PAT=re.compile(r"(?:поставь|перенеси|перемести|размести|расположи|измени размер)(?: окно| окна)? (.+?) (?:"+SIDE+r"|(?:размером |до )?(\d{2,5}) (?:на|x|х|×) (\d{2,5})|"+MON+r")(?: "+MON+r")?",re.I)


def screens():
    import win32api
    rows=[win32api.GetMonitorInfo(m) for m,_,_ in win32api.EnumDisplayMonitors()]
    return [r["Work"] for r in sorted(rows,key=lambda a:(not (a["Flags"]&1),a["Work"]))]


def rectangle(area,current,side,size=None):
    l,t,r,b=area
    x,y,u,v=current
    w,h=r-l,b-t
    if size and (min(size)<100 or size[0]>w or size[1]>h):
        raise Clarify("Размер не помещается на выбранном мониторе.")
    a,d=size or (min(w,u-x),min(h,v-y))
    if side in ("слева","налево"): return l,t,w//2,h
    if side in ("справа","направо"): return l+w//2,t,w-w//2,h
    if side=="сверху": return l,t,w,h//2
    if side=="снизу": return l,t+h//2,w,h-h//2
    if side=="на весь экран": return l,t,w,h
    return l+(w-a)//2,t+(h-d)//2,a,d


def plan(session,text):
    parts=re.split(r"\s+и\s+(?=(?:размести|поставь|перенеси|перемести|расположи|измени размер) )",text,flags=re.I)
    live=session.desktop.catalog()
    result=[]
    for part in parts:
        m=PAT.fullmatch(part)
        if not m or len(parts)>6:
            raise Clarify("Например, «Поставь Блокнот слева на второй монитор».")
        name,side,w,h,one,two=m.groups()
        if one and two:
            raise Clarify("Назовите один монитор.")
        key=(one or two or "").lower()
        if key in CASES:
            key=ORD[CASES.index(key)]
        n=int(key) if key.isdigit() else ORD.index(key)+1 if key else None
        if n==0:
            raise Clarify("Нумерация с единицы.")
        target,_=editor24.select("в окне "+name+" действие",session.desktop,live)
        if any(t.hwnd==target.hwnd for t,*_ in result) or target.hwnd in session.office.windows.values():
            raise Clarify("Окно занято или повторяется.")
        result.append((target,(side or "").lower(),(int(w),int(h)) if w else None,n))
    return result


def apply(rows,areas,positions=None):
    import win32gui as gui
    import win32api
    import win32con as wc
    operations=[]
    for target,side,size,n in rows:
        guard=desktop10.check_target(target,lambda:True)
        if gui.GetWindowPlacement(target.hwnd)[1]==wc.SW_SHOWMAXIMIZED:
            raise Clarify("Сначала верните окно к обычному размеру.")
        if n and n>len(areas):
            raise Clarify("Нет такого монитора.")
        area=areas[n-1] if n else win32api.GetMonitorInfo(win32api.MonitorFromWindow(target.hwnd,2))["Work"]
        pos=positions[len(operations)] if positions else rectangle(area,gui.GetWindowRect(target.hwnd),side,size)
        operations.append((guard,target.hwnd,pos))
    for guard,hwnd,pos in operations:
        guard()
        gui.SetWindowPos(hwnd,0,*pos,wc.SWP_NOACTIVATE|wc.SWP_NOZORDER|wc.SWP_NOOWNERZORDER|0x4000)
        for _ in range(12):
            guard()
            x,y,r,b=gui.GetWindowRect(hwnd)
            if (x,y,r-x,b-y)==pos:
                break
            time.sleep(.025)
        else:
            raise Clarify("Не подтверждён размер окна. Проверьте уже выполненные перемещения.")


def handle(session,text):
    d=session.dialog.draft
    if d and d.mode=="layout26" and re.fullmatch(CONFIRM,text,re.I):
        session.dialog.draft=None
        rows,areas=d.parts
        if time.monotonic()>d.until or plan(session,d.goal)!=rows or screens()!=areas:
            raise Clarify("Цель или мониторы изменились. Повторите команду.")
        apply(rows,areas)
        session.dialog.say("Расположение окон проверено.")
        return True
    if not PAT.fullmatch(text) and not PAT.fullmatch(text.split(" и ")[0]):
        return False
    rows=plan(session,text)
    areas=screens()
    if any(n and n>len(areas) for _,_,_,n in rows):
        raise Clarify("Нет такого монитора.")
    session.dialog.draft=Draft("layout26","",text,time.monotonic()+60,parts=(rows,areas))
    session.dialog.say(text+" · "+", ".join(t.title[:80] for t,*_ in rows)+". Проверьте окна. «Подтверждаю» или «Отмена».")
    return True
