"""Model-free planner with one guarded, independently supervised worker per window."""
import asyncio,ctypes,hashlib,json,os,re,time,uuid
from pathlib import Path
from . import route60 as visual, visual56 as controls, vision57 as graph
from .voice_auto import Clarify

OPS={"включи":("toggle",True),"выключи":("toggle",False),"выбери":("select",True),
     "покажи":("show",True),"раскрой":("expand",True),"сверни":("expand",False)}

def split(text,word):
    # Separators inside quoted labels or file names are literal.
    chunks=re.split(r'(«[^»]*»|"[^"]*")',text)
    out=[""]
    for i,chunk in enumerate(chunks):
        parts=[chunk] if i%2 else re.split(r"\s+"+word+r"\s+",chunk,flags=re.I)
        out[-1]+=parts[0]
        out.extend(parts[1:])
    if any(not x.strip() for x in out):raise Clarify("Пустая часть плана.")
    return [x.strip() for x in out]

ROOT=Path(__file__).resolve().parents[2]/"Results"

def lesson_file(root,app,name):
    return root/"Routes61"/"Lessons"/(graph.digest((app.lower()+"|"+name.casefold()).encode())+".json")

def record(root,app,name,identity,text,steps):
    path=lesson_file(root,app,name)
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(uuid.uuid4().hex)
    tmp.write_text(json.dumps(dict(identity=identity,text=text,stamp=graph.digest(json.dumps(steps).encode()))))
    os.replace(tmp,path)

def recall(root,app,name):
    path=lesson_file(root,app,name)
    if not path.is_file() or path.stat().st_size>64000:raise Clarify("Нет сохранённого маршрута.")
    data=json.loads(path.read_text())
    text=data["text"]
    if not isinstance(text,str) or len(text)>1200 or not text.isprintable():raise Clarify("Повреждён маршрут.")
    steps=visual.steps(text)
    if graph.digest(json.dumps(steps).encode())!=data["stamp"]:raise Clarify("Изменились образцы. Запишите маршрут заново.")
    return dict(kind="visual",steps=steps,identity=data["identity"],preview=text)

def subtask(text,app):
    lesson=re.fullmatch(r'повтори «([^»]{1,60})»',text,re.I)
    if lesson:return recall(ROOT,app,lesson[1])
    teach=re.fullmatch(r'(.+) запомни как «([^»]{1,60})»',text,re.I)
    if teach:
        return dict(kind="visual",steps=visual.steps(teach[1]),save=teach[2],text=teach[1])

    m=re.fullmatch(r'цель «([^»]{1,80})»(?: по "([^"]+)")?',text,re.I)
    if m:
        if not m[2] and app.lower()!="canvaslab.exe":
            visual.check_label(m[1])
            return dict(kind="control",op="auto",keys=[m[1]],value=True)
        path=Path(m[2]) if m[2] else Path(__file__).resolve().parents[2]/"examples/Vision57/map.json"
        if not path.is_absolute() or path.suffix.lower()!=".json" or str(path).startswith(("//","\\\\")):
            raise Clarify("Укажите полный локальный путь к карте.")
        name,images,edges,key=graph.load(path)
        if name!=app.lower() or m[1] not in images:raise Clarify("Карта не соответствует цели или программе.")
        for _,cmd,_ in edges:
            for label in cmd.split("/"):visual.check_label(label)
        return dict(kind="map",path=str(path),goal=m[1],key=key)
    if re.match(r"(?:визуально )?(найди|нажми) ",text,re.I):
        return dict(kind="visual",steps=visual.steps(text))
    m=re.fullmatch(r'(\w+) «([^»]{1,100})»((?: или «[^»]{1,100}»){0,3})',text,re.I)
    if not m or m[1].lower() not in OPS:raise Clarify("Уточните действие по примерам V61-RU.md.")
    op,value=OPS[m[1].lower()]
    keys=[m[2]]+re.findall("«([^»]+)»",m[3])
    for key in keys:visual.check_label(key)
    return dict(kind="control",op=op,value=value,keys=keys)

def compile_plan(text):
    import win32gui
    groups=split(text,"параллельно")
    if len(groups)>4:raise Clarify("До четырёх окон в одном плане.")
    jobs={}
    seen=set()
    for part in groups:
        result=visual.universal59.resolve(part)
        if not result:raise Clarify("Начните каждую ветку словами «в окне» и назовите программу.")
        app,binding,body=result
        name="Маршрут/"+app.casefold()
        if binding[0] in seen or name in jobs:raise Clarify("Для одной программы соедините цели словом «затем».")
        seen.add(binding[0])
        goals=[subtask(t,app) for t in split(body,"затем")]
        if sum(len(g.get("steps",[1])) for g in goals)>12:raise Clarify("Не более 12 целей на окно.")
        stamp=hashlib.sha256(win32gui.GetWindowText(binding[0]).encode()).hexdigest()
        jobs[name]=dict(work54=dict(plan61=dict(app=app,binding=binding,stamp=stamp,goals=goals)))
    peers=[v["work54"]["plan61"]["binding"] for v in jobs.values()]
    for job in jobs.values():job["work54"]["plan61"]["peers"]=peers
    return jobs

def handle(session,t):
    pending=getattr(session,"preview61",None)
    if pending:
        session.preview61=None
        if t.casefold()=="отмена":
            session.notify("notice",message="План отменён до запуска.")
            return True
        if t.casefold()=="выполняй план":
            deadline,jobs=pending
            if time.monotonic()>deadline:raise Clarify("План истёк.")
            pool=session.office
            occupied=set(getattr(pool,"windows",{}).values())
            for key,cmd in jobs.items():
                spec=cmd["work54"]["plan61"]
                if key in pool.active or "Интерфейс/"+spec["app"].casefold() in pool.active or spec["binding"][0] in occupied:
                    raise Clarify("Окно занято. План не запущен.")
            pool.dispatch_group(jobs)
            return True
    if not t.lower().startswith("автономно "):return False
    session.preview60=None
    if hasattr(session,"preview59"):
        from .gemini59 import reset
        reset(session)
    try:jobs=compile_plan(t.split(maxsplit=1)[1])
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as e:
        raise Clarify("Проверьте карту и файлы образцов.") from e
    session.preview61=(time.monotonic()+60,jobs)
    summary=" · ".join(f"{key.split('/')[-1]} × {len(v['work54']['plan61']['goals'])}" for key,v in jobs.items())
    for job in jobs.values():
        for g in job["work54"]["plan61"]["goals"]:
            if "preview" in g:summary+=" · "+g["preview"]
    session.notify("notice",message=f"{summary}. {t}. Разрешены переходы указанных карт. «Выполняй план» или «Отмена» за 60 секунд.")
    return True

def wait_dialog(blocked,ready,alive,report,seconds=90):
    if not blocked():return False
    deadline=time.monotonic()+seconds
    report("waiting","Диалог · закройте его вручную и вернитесь к исходному окну.")
    while blocked() or not ready():
        if not alive():raise InterruptedError
        if time.monotonic()>=deadline:raise Clarify("Время ожидания диалога истекло.")
        time.sleep(.15)
    report("running","Диалог закрыт · повторная проверка")
    return True

class Window(visual.Window):
    def __init__(self,spec,alive,report):
        self.report=report
        self.epoch=0
        self.deadline=time.monotonic()+600
        super().__init__(spec,alive)
    def guard(self):
        if not self.alive():raise InterruptedError
        if time.monotonic()>self.deadline:raise Clarify("Лимит времени ветки.")
        w=self.win
        popup=ctypes.windll.user32.GetLastActivePopup
        popup.restype=ctypes.c_void_p
        def blocked():
            if not w.gui.IsWindow(w.h) or not w.proc.is_running():raise Clarify("Цель закрыта.")
            if not w.gui.IsWindowEnabled(w.h) or popup(ctypes.c_void_p(w.h))!=w.h:return True
            front=w.gui.GetForegroundWindow()
            if front and front!=self.focus:
                for h,pid,_ in self.spec.get("peers",[]):
                    if h!=w.h and w.gui.IsWindow(h) and w.pid(h)==pid and front!=h and popup(ctypes.c_void_p(h))==front:
                        return True
            return False
        if wait_dialog(blocked,lambda:w.gui.GetForegroundWindow()==self.focus,self.alive,self.report):
            self.epoch+=1
        super().guard()
    def perform(self,n,op,value):
        epoch=self.epoch
        self.guard()
        if self.epoch!=epoch:raise Clarify("Цель изменилась перед выполнением.")
        super().perform(n,op,value)
    def menu(self):
        self.port=graph.Port.__new__(graph.Port)
        self.port.h=self.win.h
        self.port.guard=self.guard
        return self.port.menu()
    def send(self,cmd,ident):
        self.port.send(cmd,ident)
    def frame(self):return self.snap(False)[1]

def stable(ui,images):
    for _ in range(3):
        ui.guard()
        epoch=ui.epoch
        a=graph.observe(ui.frame(),images)
        time.sleep(.08)
        b=graph.observe(ui.frame(),images)
        ui.guard()
        if a==b and a and ui.epoch==epoch:return b
    raise Clarify("Экран неизвестен или нестабилен.")

def navigate(ui,images,edges,goal,history,report):
    visited=set()
    excluded=set()
    learned=[]
    for _ in range(24):
        state=stable(ui,images)
        if goal in state:return learned
        token=tuple(sorted(state))
        if token in visited:raise Clarify("Цикл переходов. Повтор остановлен.")
        menu=ui.menu()
        path=graph.route(state,goal,edges,menu,history,excluded)
        index=path[0]
        source,cmd,expected=edges[index]
        report("running",f"Осталось переходов {len(path)} · {cmd}")
        epoch=ui.epoch
        if stable(ui,images)!=state or ui.epoch!=epoch:continue
        if ui.menu().get(cmd)!=menu[cmd]:
            excluded.add(index)
            continue
        ui.guard()
        if ui.epoch!=epoch:continue
        visited.add(token)
        ui.send(cmd,menu[cmd])
        excluded.add(index)
        for poll in range(12):
            ui.guard()
            time.sleep(.15)
            after=graph.observe(ui.frame(),images)
            if set(after)-set(state):
                after=stable(ui,images)
                if set(after)-set(state):break
        else:raise Clarify("Нет подтверждения изменения экрана. Повтор запрещён.")
        if expected in after:
            learned.append(str(index))
            report("running","Подтверждён переход · "+expected)
        else:
            report("running","Непредвиденный экран · меняю маршрут")
            excluded.update(i for i,e in enumerate(edges) if e[1]==cmd)
    raise Clarify("Лимит попыток планирования.")

def memory(root,identity,key):
    path=root/"Routes61"/(graph.digest(json.dumps([identity,key]).encode())+".json")
    history={}
    if path.exists():
        try:
            raw=json.loads(path.read_text())
            history={k:v for k,v in raw.items() if type(v)==int and 0<v<=100}
        except (ValueError,AttributeError):pass
    def commit(steps):
        if not steps:return
        for k in steps:history[k]=min(100,history.get(k,0)+1)
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_name(uuid.uuid4().hex)
        tmp.write_text(json.dumps(history))
        os.replace(tmp,path)
    return history,commit

def control(ui,g,history,report):
    nodes,frame=ui.snapshot()
    keys=sorted(g["keys"],key=lambda k:-history.get(k,0))
    for key in keys:
        node=controls.locate(nodes,key,frame)
        if not node:continue
        op=g["op"]
        if op=="auto":
            if node.role in (50019,50007,50013,50024):op="select"
            elif node.role in (50003,50026):op="expand"
            else:raise Clarify("Для этой цели укажите действие и способ проверки.")
        if op!="show":
            try:ui.pattern(node,op)
            except Clarify:continue
        break
    else:raise Clarify("Нет доступного элемента для цели.")
    if key!=keys[0]:report("running","Доступен другой путь · "+key)
    task=dict(key=key,op=op,value=g["value"],expect=None)
    controls.execute(ui,[task],report)
    for _ in range(2):
        nodes,frame=ui.snapshot()
        current=controls.locate(nodes,key,frame)
        if not current or not current.visible or current.identity!=node.identity or not ui.satisfied(current,op,g["value"]):
            raise Clarify("Состояние элемента не подтверждено.")
        time.sleep(.08)
    return [key]

def execute(ui,spec,root,identity,report):
    goals=spec["goals"]
    if not goals:raise Clarify("Пустой план.")
    maps={}
    for g in goals:
        if "identity" in g and g["identity"]!=identity:raise Clarify("Программа изменилась. Запишите маршрут заново.")
        if g["kind"]=="map":
            app,images,edges,key=graph.load(Path(g["path"]))
            if key!=g["key"] or app!=spec["app"].lower():raise Clarify("Карта изменилась.")
            maps[key]=(images,edges)
    for i,g in enumerate(goals,1):
        ui.guard()
        report("running",f"План · {i}/{len(goals)}")
        history,commit=memory(root,identity,g.get("key") or graph.digest(json.dumps(g,sort_keys=True).encode()))
        if g["kind"]=="map":
            images,edges=maps[g["key"]]
            verified=navigate(ui,images,edges,g["goal"],history,report)
            if g["goal"] not in stable(ui,images):raise Clarify("Итоговый экран изменился.")
        elif g["kind"]=="control":verified=control(ui,g,history,report)
        elif g["kind"]=="visual":
            visual.execute(ui,g["steps"],report)
            verified=[]
        else:raise Clarify("Неподдерживаемая цель.")
        ui.guard()
        commit(verified)
        if "save" in g:record(root,spec["app"],g["save"],identity,g["text"],g["steps"])
        report("running",f"Проверено · {i}/{len(goals)}")
    ui.guard()
    return f"{spec['app']} · проверено целей {len(goals)}"

def run(spec,root,alive,report):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        ui=Window(spec,alive,report)
        exe=Path(ui.win.proc.exe())
        stat=exe.stat()
        return execute(ui,spec,root,[str(exe),stat.st_size,stat.st_mtime_ns,ui.win.gui.GetClassName(ui.win.h)],report)
    except (Clarify,InterruptedError):raise
    except Exception as exc:raise Clarify("Неопределённый результат. Проверьте окно. "+type(exc).__name__) from exc
    finally:pythoncom.CoUninitialize()

async def supervised(proc,report,timeout=125):
    while True:
        try:line=await asyncio.wait_for(proc.stdout.readline(),timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise Clarify("Зависание исполнителя. Последний шаг не подтверждён.")
        if not line:raise Clarify("Нет итогового подтверждения.")
        event=json.loads(line)
        if event["state"] not in ("waiting","running","paused","failed","done"):raise Clarify("Неизвестный ответ исполнителя.")
        report(event["state"],event["message"])
        if event["state"] in ("failed","done"):return
