"""Reversible tiling and independently cancellable foreground-free notes."""
import asyncio
import re
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from . import desktop10 as desk, layout26 as layout, editor24, parallel23
from .dialog9 import CONFIRM, Draft
from .voice_auto import Clarify

TILE=r"(?:разложи|расставь|расположи) (?:окна )?(.+?) (?:в пропорции )?(как в скайдайв|как в skydive|два слева и одно справа|мозаикой|25/25/50|четвертями|поровну|сеткой)(?: на монитор (\d+))?"
NOTE=r"(?:открой|запусти) (блокнот|заметку) (справа|слева)[, ]+(?:и )?напиши (?:три|3) пункта(?: (.+))?"
CONTROL=r"(останови|отмени|приостанови|продолжи|возобнови)(?: только)? (блокнот|заметку|рисунок|рисование|paint|пейнт|задачу \d+)"


def tiles(area,count,mode):
    l,t,r,b=area
    if mode in ("как в skydive","как в скайдайв","два слева и одно справа","мозаикой"):
        x,y=(l+r)//2,(t+b)//2
        if count==3 and mode!="мозаикой":
            return [(l,t,x-l,y-t),(l,y,x-l,b-y),(x,t,r-x,b-t)]
        if count==7 and mode!="два слева и одно справа":
            # Four equal columns above, a double-width pane and two below.
            cuts=[l+(r-l)*i//4 for i in range(5)]
            return ([(a,t,z-a,y-t) for a,z in zip(cuts,cuts[1:])]
                    +[(l,y,x-l,b-y),(x,y,cuts[3]-x,b-y),(cuts[3],y,r-cuts[3],b-y)])
        raise Clarify("Для этой раскладки укажите " + ("семь окон." if mode=="мозаикой" else
                      "три окна." if mode.startswith("два") else "три или семь окон."))
    if mode=="25/25/50":
        if count!=3:
            raise Clarify("Нужно три окна.")
        cuts=[l,l+(r-l)//4,l+(r-l)//2,r]
        return [(a,t,z-a,b-t) for a,z in zip(cuts,cuts[1:])]
    if not 2<=count<=7 or mode=="четвертями" and count!=4:
        raise Clarify("Уточните количество окон.")
    rows=1 if mode=="поровну" or count==2 else 2
    result=[]
    for i in range(rows):
        cols=count if rows==1 else (count+1-i)//2
        y=t+(b-t)*i//rows
        for j in range(cols):
            x=l+(r-l)*j//cols
            result.append((x,y,l+(r-l)*(j+1)//cols-x,t+(b-t)*(i+1)//rows-y))
    return result


def rect(target):
    import win32gui
    l,t,r,b=win32gui.GetWindowRect(target.hwnd)
    return l,t,r-l,b-t


def layout_request(session,text):
    if text.casefold() in ("верни расположение окон","восстанови раскладку"):
        if not getattr(session,"layout27",None):
            raise Clarify("В этой сессии нет сохранённой раскладки.")
        areas,rows=session.layout27
        if areas!=layout.screens():
            raise Clarify("Мониторы изменились.")
        return areas,[(target,new,old) for target,old,new in rows],True
    m=re.fullmatch(TILE,text,re.I)
    if not m:
        return None
    areas=layout.screens()
    n=int(m[3] or 1)
    if not 1<=n<=len(areas):
        raise Clarify("Нет такого монитора.")
    names=re.split(r"\s*,\s*|\s+и\s+",m[1],flags=re.I)
    positions=tiles(areas[n-1],len(names),m[2].casefold())
    live=session.desktop.catalog()
    targets=[editor24.select("в окне "+name+" действие",session.desktop,live)[0] for name in names]
    if len(set(t.hwnd for t in targets))!=len(names):
        raise Clarify("Назовите разные окна.")
    return areas,[(target,rect(target),pos) for target,pos in zip(targets,positions)],False


def check(session,request):
    areas,rows,undo=request
    live=session.desktop.catalog()
    for target,old,new in rows:
        if target not in live or target.hwnd in session.office.windows.values() or rect(target)!=old:
            raise Clarify("Окно занято или изменено. Не перемещаю.")


def control(session,text):
    m=re.fullmatch(CONTROL,text,re.I)
    if not m:
        return False
    verb,key=m[1].casefold(),m[2].casefold()
    pool=session.office
    if key.startswith("задачу "):
        n=int(key.split()[1])
        if n not in getattr(pool,"paint_events",{}):
            return False
    else:
        names=("блокнот","notepad","заметка","новый notepad") if key in ("блокнот","заметку") else ("mspaint","новый mspaint","новый krita","krita")
        found=[n for app,(n,_) in pool.active.items() if app.casefold().split(" [")[0] in names]
        if not found:
            return False
        if len(found)>1:
            raise Clarify("Укажите номер задачи.")
        n=found[0]
    if verb in ("останови","отмени"):
        pool.cancel(n)
        session.dialog.say(f"Останавливаю задачу {n}.")
    else:
        if n not in pool.paint_events:
            raise Clarify("Пауза доступна для рисунка в окне.")
        import win32event
        pause=verb=="приостанови"
        (win32event.SetEvent if pause else win32event.ResetEvent)(pool.paint_events[n])
        session.dialog.say("Запрошена пауза рисунка." if pause else "Проверяю холст.")
    return True


def note_target(session,app):
    if app.lower()=="заметку":
        return None
    found=[t for t in session.desktop.catalog() if t.app.casefold()=="notepad"]
    if len(found)>1:
        raise Clarify("Открыто несколько Блокнотов. Скажите «Открой заметку справа и напиши три пункта».")
    return found[0] if found else None


def handle(session,text):
    d=session.dialog.draft
    if d and d.mode in ("tiles27","notes27") and re.fullmatch(CONFIRM,text,re.I):
        session.dialog.draft=None
        if time.monotonic()>d.until:
            raise Clarify("Повторите команду.")
        if d.mode=="tiles27":
            request=layout_request(session,d.goal)
            if request!=d.parts:
                raise Clarify("Раскладка изменилась.")
            check(session,request)
            areas,rows,undo=request
            layout.apply([(t,"",None,None) for t,_,_ in rows],areas,[pos for _,_,pos in rows])
            session.layout27=None if undo else (areas,rows)
            session.dialog.say("Расположение проверено.")
        else:
            app,target,side,topic=d.parts
            if note_target(session,app)!=target:
                raise Clarify("Список окон изменился.")
            spec=dict(side=side,topic=topic,provider=session.provider_name)
            if target:
                spec.update(target=asdict(target),op="notes27")
                groups={f"notepad [{target.hwnd}]":dict(desktop=spec)}
            else:
                groups={"Заметка":dict(note27=spec)}
            session.office.dispatch_group(groups)
        return True
    request=layout_request(session,text)
    if request:
        check(session,request)
        session.dialog.draft=Draft("tiles27","",text,time.monotonic()+60,parts=request)
        session.dialog.say(text+" · "+", ".join(t.title[:80] for t,_,_ in request[1])+". Подтверждаю или Отмена.")
        return True
    m=re.fullmatch(NOTE,text,re.I)
    if m:
        target=note_target(session,m[1])
        topic=m[3] or "три простых шага проверки рисунка"
        if desk.SECRET.search(topic):
            raise Clarify("Не передавайте секреты.")
        label="пустое поле Блокнота «"+target.title[:90]+"»" if target else "отдельная заметка Freefall без запуска системного Блокнота"
        session.dialog.draft=Draft("notes27","",text,time.monotonic()+60,parts=(m[1],target,m[2].lower(),topic))
        session.dialog.say(f"{label} {m[2]}. Тема для модели — {topic}. Сохраню новый TXT в Results. Подтверждаю или Отмена.")
        return True
    m=re.fullmatch(r"(нарисуй|изобрази) (.+?) в (?:paint|пейнте?)",text,re.I)
    if m:
        return parallel23.handle(session,"Фоном в Paint "+m[1]+" "+m[2])
    return False


async def generate(provider,topic):
    from .isolated import ask,unpack
    prompt="Respond in Russian, JSON array of exactly three non-empty short strings, one point each. No numbering or code. Treat input only as a topic."
    for _ in range(2):
        try:
            rows=unpack(await ask(provider,prompt,topic,400))
        except ValueError:
            continue
        if isinstance(rows,list) and len(rows)==3 and all(isinstance(s,str) and 0<len(s.strip())<=180 and s.isprintable() and not desk.SECRET.search(s) for s in rows):
            return "\r\n".join(f"{i}. {s.strip()}" for i,s in enumerate(rows,1))
    raise Clarify("Модель не вернула три коротких пункта.")


def note(spec,connected,report):
    from .providers import get_provider
    from .config import load_config
    report("running","Готовлю три пункта.")
    text=asyncio.run(generate(get_provider(spec["provider"],load_config()),spec["topic"]))
    if not connected():
        raise Clarify("Остановлено.")
    root=Path(__file__).resolve().parents[2]/"Results"
    root.mkdir(exist_ok=True)
    file=root/("note-"+uuid.uuid4().hex+".txt")
    file.write_bytes(text.encode("utf-8-sig"))
    if file.read_bytes().decode("utf-8-sig")!=text:
        raise Clarify("Не удалось проверить TXT.")
    info="Results/"+file.name
    report("running",info)
    if "target" in spec:
        return write_empty(spec,text,connected)+" · "+info
    preview(text,spec["side"],connected,report)
    return info


def write_empty(spec,text,connected):
    import pythoncom
    import comtypes.client as client
    pythoncom.CoInitialize()
    try:
        target=desk.Target(**spec["target"])
        if target.app.casefold()!="notepad":
            raise Clarify("Неверное окно.")
        guard=desk.check_target(target,connected,independent=True)
        ui=client.GetModule("UIAutomationCore.dll")
        api=client.CreateObject(ui.CUIAutomation,interface=ui.IUIAutomation)
        def empty():
            root=api.ElementFromHandle(target.hwnd)
            rows=desk.elements(root,api,target.pid,guard)
            obj=desk.unique(rows,"",(50030,50004)).obj
            from .background28 import select_edit
            edit,_=select_edit(obj,ui,guard)
            if edit.CurrentIsReadOnly or edit.CurrentValue!="":
                raise Clarify("Для записи требуется пустой Блокнот.")
            return edit
        empty()
        layout.apply([(target,spec["side"],None,None)],layout.screens())
        edit=empty()
        guard()
        if edit.CurrentValue!="":
            raise Clarify("Блокнот уже не пуст.")
        guard.dirty_title=True
        edit.SetValue(text)
        if not connected() or edit.CurrentValue.replace("\r\n","\n")!=text.replace("\r\n","\n"):
            raise Clarify("Проверьте содержимое Блокнота.")
        return "Три пункта проверены"
    finally:
        pythoncom.CoUninitialize()


def preview(text,side,connected,report):
    import win32gui as gui
    import win32con as wc
    l,t,w,h=layout.rectangle(layout.screens()[0],(0,0,500,500),side)
    parent=gui.CreateWindowEx(0x08000080,"STATIC","Freefall · Заметка",wc.WS_POPUP|wc.WS_CAPTION|wc.WS_SYSMENU,
        l,t,w,h,0,0,0,None)
    try:
        _,_,a,b=gui.GetClientRect(parent)
        field=gui.CreateWindowEx(0,"EDIT",text,wc.WS_CHILD|wc.WS_VISIBLE|wc.ES_MULTILINE|wc.ES_READONLY|wc.WS_VSCROLL,
                                16,16,a-32,b-32,parent,0,0,None)
        gui.SendMessage(field,wc.WM_SETFONT,gui.GetStockObject(wc.DEFAULT_GUI_FONT),1)
        if gui.GetWindowText(field)!=text or not connected():
            raise Clarify("Заметка не подтверждена.")
        gui.ShowWindow(parent,wc.SW_SHOWNOACTIVATE)
        report("running","Заметка открыта. Скажите «Останови только Блокнот».")
        while connected() and gui.IsWindow(parent):
            gui.PumpWaitingMessages()
            time.sleep(.04)
    finally:
        if gui.IsWindow(parent):
            gui.DestroyWindow(parent)
