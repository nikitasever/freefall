"""Background visual routes. One preview, a pinned window and verified transitions."""
import hashlib,io,re,time
from pathlib import Path
from PIL import Image,ImageStat
from . import sight59,universal59,vision57,visual56,desktop10
from .voice_auto import Clarify

def icon(path,expected=None):
    if not path.is_absolute() or path.suffix.lower()!=".png" or str(path).startswith(("//","\\\\")):
        raise Clarify("Нужен абсолютный локальный путь к PNG.")
    with path.open("rb") as f:raw=f.read(1000001)
    if len(raw)>1000000:raise Clarify("PNG больше 1 МБ.")
    stamp=hashlib.sha256(raw).hexdigest()
    if expected and stamp!=expected:raise Clarify("Образец изменился после подтверждения.")
    with Image.open(io.BytesIO(raw),formats=["PNG"]) as im:
        if min(im.size)<8 or max(im.size)>320:raise Clarify("Размер образца от 8 до 320 пикселей.")
        rgb=im.convert("RGB")
        if ImageStat.Stat(rgb.convert("L")).stddev[0]<8:raise Clarify("Недостаточный контраст пиктограммы.")
        return stamp,rgb

def check_label(label):
    sight59.parse("визуально найди «"+label+"»")

def token(label):
    if label.casefold().startswith("значок:"):
        from .glyph60 import KINDS
        kind=label[7:].strip().lower()
        if kind not in KINDS:raise Clarify("Укажите PNG или поддерживаемый значок.")
        return {"glyph":kind}
    if label.lower().startswith("png:"):
        p=Path(label[4:])
        return {"path":str(p),"sha":icon(p)[0]}
    check_label(label)
    return {"text":label}

def steps(body):
    parts=re.split(r'\s*;\s*',body)
    if not 1<=len(parts)<=12:raise Clarify("Допустимо 1–12 шагов.")
    out=[]
    for part in parts:
        m=re.fullmatch(r'(?:визуально )?(найди|нажми) «([^»]{2,320})»(?: через меню «([^»]{2,160})»)?(?:,? (?:проверь|дождись) «([^»]{2,320})»)?',part,re.I)
        if not m or (m[1].lower()=="нажми")!=bool(m[4]) or (m[3] and not m[4]):
            raise Clarify("Для каждого нажатия укажите новую подпись или пиктограмму после «проверь».")
        if m[3]:
            for segment in m[3].split("/"):check_label(segment)
        a,b=token(m[2]),token(m[4]) if m[4] else None
        if b and (a==b or (a.get("sha") and a["sha"]==b.get("sha")) or
                  ("text" in a and "text" in b and sight59.norm(a["text"])==sight59.norm(b["text"]))):
            raise Clarify("Нужен отдельный признак результата.")
        out.append(dict(source=a,expect=b,menu=m[3]))
    return out

def handle(session,text):
    t=text.strip().rstrip(".!?")
    from . import studio62,conductor63
    if conductor63.handle(session,text):return True
    if studio62.handle(session,text.strip()):return True
    from . import plan61
    if plan61.handle(session,t):return True
    stop=re.fullmatch(r"останови маршрут (.+)",t,re.I)
    if stop:
        name=stop[1].casefold()
        if not name.endswith(".exe"):name+=".exe"
        office=session.office
        task=office.active.get("Маршрут/"+name)
        if not task:raise Clarify("Нет такого активного маршрута.")
        if hasattr(office,"cancel"):office.cancel(task[0])
        elif "Маршрут/"+name in getattr(office,"plans61",set()):task[1].cancel()
        else:task[0].set()
        session.notify("notice",message="Остановка маршрута · "+name)
        return True
    pending=getattr(session,"preview60",None)
    if pending:
        session.preview60=None
        if t.casefold()=="отмена":
            session.notify("notice",message="Маршрут отменён.")
            return True
        if t.casefold() in ("выполняй план","выполняй маршрут"):
            deadline,spec=pending
            if time.monotonic()>deadline:raise Clarify("Истекло время подтверждения.")
            office=session.office
            h=spec["binding"][0]
            key="Маршрут/"+spec["app"].casefold()
            if "Интерфейс/"+spec["app"].casefold() in office.active:raise Clarify("Окно уже занято.")
            if key in office.active or h in getattr(office,"windows",{}).values():raise Clarify("Окно уже занято.")
            office.dispatch_group({key:dict(work54=dict(route60=spec))})
            return True
    if re.match(r"^в (активном|текущем) окне[, ]+визуально\s",t,re.I):
        raise Clarify("Для фонового маршрута назовите конкретное окно.")
    if not re.match(r"^в (?:окне|приложении|программе) .+?[, ]+визуально\s",t,re.I):return False
    if hasattr(session,"preview59"):
        from .gemini59 import reset
        reset(session)
    resolved=universal59.resolve(t)
    if not resolved:raise Clarify("Уточните окно, например «В окне notepad визуально найди «Файл»».")
    app,binding,body=resolved
    route=steps(body)
    import win32gui
    spec=dict(app=app,binding=binding,stamp=hashlib.sha256(win32gui.GetWindowText(binding[0]).encode()).hexdigest(),route=route)
    session.preview60=(time.monotonic()+60,spec)
    session.notify("notice",message=f"{app} [{binding[0]}] · {len(route)} шагов · {body}. «Выполняй маршрут» или «Отмена» за 60 секунд.")
    return True

class Match:
    def __init__(self,frame,cache,report):
        self.frame=frame
        self.cache=cache
        self.report=report
        self.ocr={}
    def point(self,key):
        if "glyph" in key:
            from .glyph60 import find
            return find(self.frame,key["glyph"])
        if "path" in key:
            sha=key["sha"]
            if sha not in self.cache:self.cache[sha]=icon(Path(key["path"]),sha)[1]
            box=vision57.find(self.frame,self.cache[sha])
            if box:return ((box[0]+box[2])//2,(box[1]+box[3])//2)
            return None
        label=key["text"]
        lang="ru" if re.search("[а-яё]",label,re.I) else "en-US"
        for scale in (2,3):
            if (lang,scale) not in self.ocr:self.ocr[lang,scale]=sight59.read(self.frame,lang,scale)
            p=sight59.locate(*self.ocr[lang,scale],label)
            if p:return p
        return None

def choose(nodes,point):
    x,y=point
    options=[]
    for n in nodes:
        l,t,r,b=n.box
        if not n.visible or not l<=x<r or not t<=y<b:continue
        action={50000:"invoke",50019:"select",50007:"select",50024:"select",50011:"invoke",50002:"toggle",50013:"select"}.get(n.role)
        if action:
            if not n.name or desktop10.SECRET.search(n.name+" "+n.aid) or universal59.DENY.search(n.aid):
                raise Clarify("Не удалось подтвердить назначение элемента.")
            check_label(n.name)
            options.append((n,action))
    if len(options)!=1:raise Clarify("Нет однозначного фонового получателя. Глобальный ввод отключён.")
    return options[0]

class Window(visual56.UI):
    def __init__(self,spec,alive):
        self.spec=spec
        super().__init__(spec["app"],alive,spec["binding"][0])
    def guard(self):
        super().guard()
        w=self.win
        if [w.h,w.proc.pid,w.proc.create_time()]!=self.spec["binding"] or hashlib.sha256(w.gui.GetWindowText(w.h).encode()).hexdigest()!=self.spec["stamp"]:
            raise Clarify("Окно изменилось. Нужен новый план.")
    def snap(self,need):
        self.guard()
        if need:
            nodes,frame=self.snapshot()
        else:nodes,frame=[],self.win.frame().convert("RGB")
        self.guard()
        return nodes,frame
    def menu_id(self,cmd):
        port=vision57.Port.__new__(vision57.Port)
        port.h=self.win.h
        port.gui=self.win.gui
        port.guard=self.guard
        self.port=port
        ident=port.menu().get(cmd)
        if not ident:raise Clarify("Нет однозначной команды меню.")
        return ident
    def act(self,item):
        if item[0]=="menu":
            self.port.send(item[1],item[2])
            return
        n,op=item
        if op=="toggle":
            state=self.pattern(n,op).CurrentToggleState
            if state not in (0,1):raise Clarify("Неопределённое состояние.")
            self.perform(n,op,not state)
        else:self.perform(n,op,True)

def execute(ui,route,report):
    cache={}
    for i,step in enumerate(route,1):
        for ref in (step["source"],step["expect"]):
            if ref and "path" in ref and ref["sha"] not in cache:
                cache[ref["sha"]]=icon(Path(ref["path"]),ref["sha"])[1]
    for i,step in enumerate(route,1):
        source,expect,cmd=step["source"],step["expect"],step["menu"]
        previous=None
        for attempt in range(2):
            nodes,frame=ui.snap(bool(expect and not cmd))
            view=Match(frame,cache,report)
            point=view.point(source)
            if not point:raise Clarify(f"Шаг {i} · цель не найдена.")
            if expect and view.point(expect):raise Clarify(f"Шаг {i} · результат уже виден. Действие пропущено, маршрут остановлен.")
            ui.guard()
            if not expect:
                signature=(point,)
            elif cmd:
                action=("menu",cmd,ui.menu_id(cmd))
                signature=(point,action)
            else:
                node,op=action=choose(nodes,point)
                signature=(point,node.identity,node.box,op)
            if previous is not None and previous!=signature:raise Clarify("Цель сдвинулась или изменилась.")
            previous=signature
        if expect:
            # OCR can be slow. Refresh the actual window immediately before sending.
            _,live=ui.snap(False)
            if live.size!=frame.size or live.tobytes()!=frame.tobytes():raise Clarify("Кадр изменился во время поиска.")
            ui.guard()
            ui.act(action)
            confirmed=None
            for _ in range(6):
                time.sleep(.15)
                _,after=ui.snap(False)
                p=Match(after,cache,report).point(expect)
                ui.guard()
                if p and p==confirmed and after.size==frame.size:
                    x,y=p
                    box=(max(0,x-18),max(0,y-18),min(x+18,frame.width),min(y+18,frame.height))
                    if visual56.changed(frame,after,box):break
                confirmed=p
            else:raise Clarify(f"Шаг {i} не подтверждён. Повтор отключён.")
        ui.guard()
        report("running",f"Маршрут · {i}/{len(route)} · {point}")
    return f"Подтверждено шагов · {len(route)}"

def run(spec,alive,report):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        try:return execute(Window(spec,alive),spec["route"],report)
        except (Clarify,InterruptedError):raise
        except Exception as exc:raise Clarify("Маршрут остановлен. Проверьте окно. "+type(exc).__name__) from exc
    finally:pythoncom.CoUninitialize()
