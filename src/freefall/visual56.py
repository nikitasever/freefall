"""Local goal execution over window-scoped UIA patterns. No input injection."""
import json, math, re, time
from pathlib import Path
from dataclasses import dataclass
from PIL import Image, ImageChops, ImageStat
from .voice_auto import Clarify
from .desktop10 import BLOCKED, SECRET

OPS={"включи":("toggle",True),"выключи":("toggle",False),"выбери":("select",True),
     "раскрой":("expand",True),"сверни":("expand",False),"заполни":("text",None),
     "установи":("range",None),"покажи":("show",True),"нажми":("invoke",None)}
PAT={"toggle":"Toggle","select":"SelectionItem","expand":"ExpandCollapse","text":"Value",
     "range":"RangeValue","invoke":"Invoke","show":"ScrollItem"}
def parse(text):
    m=re.fullmatch(r'(?:фон )?(?:интерфейс|в программе) "?([\w .-]{1,90}\.exe)"? (.+)',text.strip(),re.I)
    if not m:return
    app,body=m.groups()
    if app.lower()[:-4] in BLOCKED:raise Clarify("Это окно исключено из управления.")
    if body.lower()=="обзор":return dict(target=app,visual=[])
    goals=[]
    while body:
        q=re.match(r'(\w+) "([^"]{1,160})"(?: = "([^"]{0,500})")?(?: -> "([^"]{1,160})")?(?:\s*;\s*|$)',body)
        if not q or q[1].lower() not in OPS:raise Clarify("Проверьте команды интерфейса в START-RU.txt.")
        op,value=OPS[q[1].lower()]
        if (op in ("range","text"))!=(q[3] is not None) or (op=="invoke")!=(q[4] is not None):
            raise Clarify("Укажите значение поля или ожидаемый элемент после нажатия.")
        if op=="text":value=q[3]
        if op=="range":
            try:value=float(q[3].replace(",","."))
            except ValueError:raise Clarify("Нужно число.")
            if not math.isfinite(value):raise Clarify("Нужно конечное число.")
        if SECRET.search(q[2]) or not q[2].strip():raise Clarify("Недопустимый элемент.")
        goals.append(dict(op=op,key=q[2],value=value,expect=q[4]))
        if len(goals)>24:raise Clarify("Не более 24 целей.")
        body=body[q.end():]
    return dict(target=app,visual=goals)

@dataclass
class Node:
    name:str
    aid:str
    role:int
    box:tuple
    visible:bool
    element:object
    @property
    def identity(self):return (self.aid,self.role,self.name)

def norm(s):return " ".join(s.casefold().split())

def locate(nodes,key,frame):
    if key.startswith("png:"):
        p=Path(key[4:])
        if not p.is_absolute() or p.suffix.lower()!=".png" or p.stat().st_size>2000000:
            raise Clarify("Укажите полный путь к образцу PNG.")
        with Image.open(p,formats=["PNG"]) as ref:
            if min(ref.size)<6 or max(ref.size)>1024:raise Clarify("Проверьте размер образца.")
            ref=ref.convert("RGB")
            if max(ImageStat.Stat(ref).stddev)<8:raise Clarify("Однотонный образец.")
        hits=[]
        for n in nodes:
            if not n.visible:continue
            l,t,r,b=n.box
            if abs((r-l)/(b-t)-ref.width/ref.height)>.08:continue
            delta=ImageChops.difference(frame.crop(n.box).resize(ref.size),ref)
            if max(ImageStat.Stat(delta).mean)<5:hits.append(n)
    elif key.startswith("#"):hits=[n for n in nodes if n.aid and n.aid==key[1:]]
    else:hits=[n for n in nodes if norm(n.name)==norm(key)]
    if len(hits)>1:raise Clarify("Несколько совпадений. Укажите уникальный #AutomationId.")
    return hits[0] if hits else None

class UI:
    def __init__(self,target,alive,hwnd=None):
        from .control49 import Window
        self.win=Window(target,hwnd) if hwnd is not None else Window(target)
        self.alive=alive
        self.focus=self.win.gui.GetForegroundWindow()
        self.bounds=self.win.gui.GetWindowRect(self.win.h)
        self.guard()

    def guard(self):
        if not self.alive():raise InterruptedError
        w=self.win
        w.guard(True)
        if not self.focus or w.gui.GetForegroundWindow()!=self.focus or w.gui.GetWindowRect(w.h)!=self.bounds:
            raise Clarify("Фокус или границы окна изменились. Проверьте последний шаг.")

    def snapshot(self):
        self.guard()
        w=self.win
        root=w.api.ElementFromHandle(w.h)
        items=root.FindAll(4,w.api.CreatePropertyCondition(30016,True))
        if items.Length>1500:raise Clarify("Слишком много элементов для однозначного выбора.")
        frame=w.frame().convert("RGB")
        ox,oy=w.gui.ClientToScreen(w.h,(0,0))
        nodes=[]
        for i in range(items.Length):
            el=items.GetElement(i)
            if el.CurrentProcessId!=w.proc.pid or el.CurrentIsPassword or not el.CurrentIsEnabled:continue
            name,aid=el.CurrentName or "",el.CurrentAutomationId or ""
            if SECRET.search(name+" "+aid):continue
            rc=el.CurrentBoundingRectangle
            box=(rc.left-ox,rc.top-oy,rc.right-ox,rc.bottom-oy)
            l,t,r,b=box
            visible=not el.CurrentIsOffscreen and 0<=l<r<=frame.width and 0<=t<b<=frame.height
            nodes.append(Node(name,aid,el.CurrentControlType,box,visible,el))
        self.guard()
        return nodes,frame

    def pattern(self,n,op):
        ui=self.win.ui
        label=PAT[op]
        p=n.element.GetCurrentPattern(getattr(ui,"UIA_"+label+"PatternId"))
        if not p:raise Clarify("Элемент не поддерживает фоновое действие.")
        return p.QueryInterface(getattr(ui,"IUIAutomation"+label+"Pattern"))

    def ancestor(self,n,nodes):
        # Only expand a verified, visible parent of this exact element.
        api=self.win.api
        el=n.element
        for _ in range(10):
            el=api.ControlViewWalker.GetParentElement(el)
            if not el or el.CurrentProcessId!=self.win.proc.pid:return None
            if el.CurrentControlType not in (50003,50026,50024):continue
            for candidate in nodes:
                if candidate.visible and api.CompareElements(candidate.element,el):
                    if self.pattern(candidate,"expand").CurrentExpandCollapseState==0:
                        return candidate
        return None

    def satisfied(self,n,op,value):
        if op=="show":return n.visible
        if op=="invoke":return False
        p=self.pattern(n,op)
        if op=="text":return p.CurrentValue==value
        if op=="select":return bool(p.CurrentIsSelected)
        if op=="range":return math.isclose(p.CurrentValue,value,abs_tol=1e-6)
        if op=="expand":return p.CurrentExpandCollapseState==int(value)
        if op=="toggle":return p.CurrentToggleState==int(value)

    def perform(self,n,op,value):
        p=self.pattern(n,op)
        if op in ("range","text") and p.CurrentIsReadOnly:raise Clarify("Только чтение.")
        if op=="range" and not p.CurrentMinimum<=value<=p.CurrentMaximum:raise Clarify("Значение вне диапазона.")
        if op=="toggle" and p.CurrentToggleState not in (0,1):raise Clarify("Неоднозначное состояние.")
        if self.satisfied(n,op,value):raise Clarify("Элемент изменился перед действием.")
        self.guard()
        if op=="expand":(p.Expand if value else p.Collapse)()
        elif op=="toggle":p.Toggle()
        elif op=="select":p.Select()
        elif op=="show":p.ScrollIntoView()
        elif op in ("range","text"):p.SetValue(value)
        elif op=="invoke":p.Invoke()
        self.guard()

def changed(a,b,box):
    if a.size!=b.size:return False
    diff=ImageChops.difference(a.crop(box),b.crop(box)).convert("L")
    return sum(diff.histogram()[12:])>=3

def execute(ui,goals,report):
    if not goals:
        nodes,_=ui.snapshot()
        labels=[(n.name[:45] if n.role!=50004 else "Поле")+(" #"+n.aid[:60] if n.aid else "") for n in nodes if n.visible and (n.aid or n.name)]
        for i in range(0,len(labels),5):report("running"," · ".join(labels[i:i+5]))
        return f"Видимых элементов с именами или ID · {len(labels)}"
    for index,g in enumerate(goals,1):
        key,op,value,expect=(g[k] for k in ("key","op","value","expect"))
        for attempt in range(6):
            nodes,before=ui.snapshot()
            if expect:
                result=locate(nodes,expect,before)
                if result and result.visible:break
            n=locate(nodes,key,before)
            if not n:raise Clarify(f"Шаг {index} · цель не найдена.")
            lookup=key
            requested=value
            action=op if n.visible else "show"
            if not n.visible and hasattr(ui,"ancestor"):
                parent=ui.ancestor(n,nodes)
                if parent:
                    n=parent
                    lookup="#"+n.aid if n.aid else n.name
                    if not lookup:raise Clarify("Неизвестная группа.")
                    action,requested="expand",True
            auxiliary=lookup!=key or action!=op
            if not auxiliary and ui.satisfied(n,op,value):break

            fresh,frame=ui.snapshot()
            pinned=locate(fresh,lookup,frame)
            if not pinned or (pinned.identity,pinned.box,pinned.visible)!=(n.identity,n.box,n.visible):
                raise Clarify("Цель изменилась.")
            if n.visible and changed(before,frame,n.box):raise Clarify("Элемент ещё меняется.")
            ui.guard()
            ui.perform(pinned,action,requested)
            for _ in range(16):
                time.sleep(.09)
                ui.guard()
                latest,after=ui.snapshot()
                if action=="invoke":target=locate(latest,expect,after)
                elif lookup.startswith("png:"):
                    same=[x for x in latest if x.identity==n.identity and x.box==n.box]
                    target=same[0] if len(same)==1 else None
                else:target=locate(latest,lookup,after)
                if not target or not target.visible:continue
                if action!="invoke" and (target.identity!=n.identity or not ui.satisfied(target,action,requested)):continue
                if changed(frame,after,target.box):break
            else:raise Clarify(f"Шаг {index} не подтверждён. Автоповтор отключён.")
            if not auxiliary:break
        else:raise Clarify("Не удалось раскрыть путь к элементу.")
        ui.guard()
        report("running",f"Интерфейс · {index}/{len(goals)}")
    return f"Проверено целей · {len(goals)}"

def run(target,goals,alive,report):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        try:return execute(UI(target,alive),goals,report)
        except (Clarify,InterruptedError):raise
        except Exception as exc:raise Clarify("Нет безопасного доступа или результат неизвестен. Проверьте окно. "+type(exc).__name__) from exc
    finally:pythoncom.CoUninitialize()
