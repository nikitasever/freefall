"""Opt-in local workers. No desktop input fallback."""
import asyncio, json, os, re, sys, time, uuid
from pathlib import Path
from .voice_auto import Clarify

ROOT=Path(__file__).resolve().parents[2]
RESULTS=ROOT/"Results"
OPS={"изучи":"scan","наблюдай":"watch","запомни":"learn","повтори":"play","рисуй":"draw"}

def choose(goal,available):
    preferences={
        "inspect":[("UIA","карта доступных элементов"),("visual","доступен только кадр")],
        "watch":[("visual","анализ изменений кадра")],
        "scroll":[("UIA","однозначная область ScrollPattern")],
        "smooth":[("MCP","локальная кисть"),("API","встроенное сглаживание")],
        "vector":[("DOM","редактируемые линии SVG")],
        "raster":[("API","внеэкранное рисование Pillow")],
        "fill":[("visual","поиск областей по пикселям")]}
    for method,reason in preferences[goal]:
        if method in available:return dict(route=method,reason=reason)
    raise Clarify("Нет безопасного фонового способа для выбранной операции.")

def handle(session,raw):
    m=re.fullmatch(r'фон (изучи|наблюдай|запомни|повтори|рисуй) (?:"([^"]+)"|([\w.-]+))(?: (\d+))?',raw.strip(),re.I)
    if not m:return False
    mode=OPS[m[1].lower()]
    target=m[2] or m[3]
    seconds=int(m[4] or (15 if mode=="learn" else 600))
    if not 1<=seconds<=86400:raise Clarify("Укажите длительность от 1 до 86400 секунд.")
    if mode!="draw" and not re.fullmatch(r'[\w .-]{1,90}\.exe',target,re.I):
        raise Clarify("Укажите имя процесса, например notepad.exe.")
    key="Холсты/"+str(session.office.seq+1) if mode=="draw" else "Фон/"+target.casefold()
    session.office.dispatch_group({key:dict(control49=dict(mode=mode,target=target,seconds=seconds))})
    return True

def write(path,body):
    tmp=path.with_name(uuid.uuid4().hex+".tmp")
    tmp.write_text(json.dumps(body,ensure_ascii=False,indent=2),"utf8")
    tmp.replace(path)

def preview(image,path,point=None,color="#F3485D"):
    from PIL import ImageDraw
    im=image.copy()
    if point:
        x,y=point
        ImageDraw.Draw(im).polygon([(x,y),(x+6,y+22),(x+10,y+13),(x+22,y+10)],fill=color,outline="white")
    tmp=path.with_suffix(".tmp")
    im.thumbnail((960,600))
    im.save(tmp,"PNG")
    tmp.replace(path)

class Window:
    def __init__(self,name,hwnd=None):
        import win32gui as gui,win32process,psutil
        import comtypes.client as client
        from .windows7 import capture
        self.gui=gui
        self.pid=lambda h:win32process.GetWindowThreadProcessId(h)[1]
        hits=[]
        def visit(h,_):
            if (hwnd is None or hwnd==h) and gui.IsWindowVisible(h) and not gui.GetWindow(h,4) and gui.GetWindowText(h):
                try:
                    p=psutil.Process(self.pid(h))
                    if p.name().casefold()==name.casefold():hits.append((h,p))
                except psutil.Error:pass
            return True
        gui.EnumWindows(visit,None)
        if len(hits)!=1:raise Clarify("Оставьте одно видимое окно выбранной программы.")
        self.h,self.proc=hits[0]
        self.identity=[self.proc.exe(),gui.GetClassName(self.h)]
        self.frame=lambda:capture(self.h,full=True)
        self.ui=client.GetModule("UIAutomationCore.dll")
        self.api=client.CreateObject(self.ui.CUIAutomation,interface=self.ui.IUIAutomation)

    def guard(self,write=False):
        import ctypes
        g,h=self.gui,self.h
        front=g.GetForegroundWindow()
        popup=ctypes.windll.user32.GetLastActivePopup
        popup.restype=ctypes.c_void_p
        if (not self.proc.is_running() or not g.IsWindow(h) or self.pid(h)!=self.proc.pid
            or not g.IsWindowEnabled(h) or g.IsIconic(h) or not g.IsWindowVisible(h)
            or popup(ctypes.c_void_p(h))!=h or (write and (not front or self.pid(front)==self.proc.pid))):
            raise Clarify("Окно изменилось, активно или занято. Выполнение остановлено.")

    def inspect(self):
        api=self.api
        root=api.ElementFromHandle(self.h)
        nodes=root.FindAll(4,api.CreatePropertyCondition(30016,True))
        controls={}
        for i in range(min(nodes.Length,300)):
            el=nodes.GetElement(i)
            if el.CurrentIsPassword or el.CurrentIsOffscreen:continue
            key=json.dumps([el.CurrentControlType,el.CurrentAutomationId,el.CurrentClassName],ensure_ascii=False)
            controls[key]=controls.get(key,0)+1
        self.scroll=None
        items=root.FindAll(7,api.CreatePropertyCondition(30016,True))
        candidates=[]
        for i in range(items.Length):
            el=items.GetElement(i)
            if el.CurrentIsOffscreen or el.CurrentIsPassword or not el.CurrentIsEnabled:continue
            from comtypes import COMError
            try:pattern=el.GetCurrentPattern(10004)
            except COMError:continue
            if not pattern:continue
            s=pattern.QueryInterface(self.ui.IUIAutomationScrollPattern)
            if s.CurrentVerticallyScrollable:
                candidates.append((el,s))
        if len(candidates)==1:
            el,self.scroll=candidates[0]
            self.signature=self.identity+[el.CurrentControlType,el.CurrentAutomationId,el.CurrentClassName]
            self.element=el
        return dict(identity=self.identity,controls=controls,scrollable=len(candidates),
                    signature=self.signature if self.scroll is not None else None)

    def pos(self):
        v=self.scroll.CurrentVerticalScrollPercent
        if not 0<=v<=100:raise Clarify("Прокрутка недоступна.")
        return round(v,2)

    def cursor(self):
        r=self.element.CurrentBoundingRectangle
        return self.gui.ScreenToClient(self.h,(r.right-12,int(r.top+(r.bottom-r.top-15)*self.pos()/100)))

    def move(self,value):
        self.guard(True)
        self.scroll.SetScrollPercent(-1.0,value)

def record(values):
    out=[]
    for x in values:
        if not 0<=x<=100:raise Clarify("Некорректная позиция.")
        if not out or abs(x-out[-1])>=1:out.append(x)
    if not 2<=len(out)<=300:raise Clarify("Покажите прокрутку от 2 до 300 позиций.")
    return out

def monitor(win,mode,seconds,folder,profile,alive,report):
    from PIL import ImageChops
    def guard():
        if not alive():raise InterruptedError()
        win.guard(mode=="play")
    guard()
    info=win.inspect() if mode!="watch" else {}
    available={"visual"}
    if info.get("controls") or info.get("signature"):available.add("UIA")
    plan=choose({"watch":"watch","scan":"inspect"}.get(mode,"scroll"),available)
    report("running",plan["route"]+" · "+plan["reason"])
    if mode=="scan":
        old=profile/"map.json"
        if old.exists():
            last=json.loads(old.read_text("utf8"))
            if last["identity"]==info["identity"]:
                info["new"]=sorted(set(info["controls"])-set(last["controls"]))
                info["missing"]=sorted(set(last["controls"])-set(info["controls"]))
        write(folder/"controls.json",info)
        profile.mkdir(exist_ok=True,parents=True)
        write(profile/"map.json",info)
    if mode in ("learn","play") and not info.get("signature"):
        raise Clarify("Нужна одна доступная область вертикальной прокрутки.")
    values=[]
    if mode=="play":
        lesson=json.loads((profile/"lesson.json").read_text("utf8"))
        if info["signature"]!=lesson["signature"]:raise Clarify("Программа или элемент изменились.")
        sequence=record(lesson["positions"])
    previous=None
    start=time.monotonic()
    index=changes=0
    while True:
        guard()
        if mode=="play":
            target=sequence[index]
            if win.inspect()["signature"]!=info["signature"]:raise Clarify("Изменился элемент.")
            guard()
            win.move(target)
            for _ in range(20):
                time.sleep(.05)
                guard()
                if abs(win.pos()-target)<=1:break
            else:raise Clarify("Позиция не подтверждена.")
        if mode=="learn":
            if win.inspect()["signature"]!=info["signature"]:raise Clarify("Изменился элемент.")
            values.append(win.pos())
        frame=win.frame()
        guard()
        small=frame.convert("L").resize((160,100))
        if previous is None or ImageChops.difference(small,previous).getbbox():changes+=1
        previous=small
        preview(frame,folder/"live.png",win.cursor() if mode in ("learn","play") else None)
        index+=1
        if index==1 or index%5==0:report("running",f"{folder.name} · кадров {index}, изменений {changes-1}")
        if mode=="scan" or (mode=="play" and index==len(sequence)):break
        if mode!="play" and time.monotonic()-start>=seconds:break
        time.sleep(.25 if mode in ("play","learn") else .6)
    tiny=small.resize((16,10))
    fingerprint=list(tiny.get_flattened_data() if hasattr(tiny,"get_flattened_data") else tiny.getdata())
    if mode=="play":
        saved=lesson["appearance"]
        if len(saved)!=160 or sum(abs(a-b) for a,b in zip(saved,fingerprint))/160>22:
            raise Clarify("Прокрутка выполнена, но итоговый вид отличается от образца.")
    if mode=="learn":
        lesson=dict(positions=record(values),signature=info["signature"],appearance=fingerprint)
        profile.mkdir(exist_ok=True,parents=True)
        write(profile/"lesson.json",lesson)
    write(folder/"status.json",dict(frames=index,changes=changes-1,mode=mode,method=plan))

def run(mode,target,seconds,alive,report):
    import hashlib
    folder=RESULTS/("Background-"+uuid.uuid4().hex[:12])
    folder.mkdir(parents=True)
    report("preview52",folder.name+" "+mode)
    if mode=="draw":
        from .canvas49 import paint
        path=Path(target)
        if not path.is_absolute() or path.suffix.lower()!=".json" or path.stat().st_size>500000:
            raise Clarify("Укажите полный путь к уроку JSON до 500 КБ.")
        paint(json.loads(path.read_text("utf-8-sig")),folder,alive,report)
    else:
        profile=RESULTS/"Profiles49"/hashlib.sha256(target.casefold().encode()).hexdigest()[:16]
        monitor(Window(target),mode,seconds,folder,profile,alive,report)
    return "Готово · Results/"+folder.name
