"""One independent supervised process per Studio job. No desktop-wide input."""
import json,os,re,time,uuid,tempfile,shutil,hashlib,math
from pathlib import Path
from dataclasses import asdict
from .voice_auto import Clarify
from . import art62
NAMES={"paint":"Paint","word":"Word","excel":"Excel","browser":"Браузер","png":"PNG"}
APPS={"paint":"mspaint","word":"winword","excel":"excel"}
def atomic(path,data):
    temp=path.with_name(uuid.uuid4().hex)
    temp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
    os.replace(temp,path)

def local(base,name):
    f=(base/name).resolve()
    if not f.is_relative_to(base) or not f.is_file() or f.stat().st_size>32000000:raise Clarify("Нужен файл из папки проекта до 32 МБ.")
    return f

def validate(kind,items):
    if not isinstance(items,list) or not items or len(items)>500:raise Clarify("Нужно от 1 до 500 абзацев или строк.")
    for row in items:
        if kind=="excel" and (not isinstance(row,list) or not 1<=len(row)<=60 or len(row)!=len(items[0])):
            raise Clarify("Проверьте ширину строк Excel.")
        for v in (row if kind=="excel" else [row]):
            if kind=="excel" and type(v) in (float,int) and math.isfinite(v) and abs(v)<1e14:continue
            if not isinstance(v,str) or not v.strip() or len(v)>8000 or not v.isprintable():raise Clarify("Нужен непустой текст без управляющих символов.")
            if kind=="excel" and v.lstrip().startswith(("=","+","-","@")):raise Clarify("В Excel разрешены только данные без формул.")

def bind(job,windows,used):
    kind=job["kind"]
    if kind=="png":return
    app=APPS.get(kind,job.get("app","msedge").lower().removesuffix(".exe"))
    if kind=="browser" and app not in ("msedge","chrome","firefox","brave"):raise Clarify("Неизвестный браузер.")
    choices=[w for w in windows if w.app.lower()==app and (not job.get("title") or job["title"]==w.title)]
    if len(choices)!=1 or choices[0].hwnd in used:raise Clarify("Нужно однозначное отдельное окно "+app+". Для нескольких окон задайте точный title.")
    w=choices[0]
    used.add(w.hwnd)
    return dict(binding=[w.hwnd,w.pid,w.born],target=asdict(w))

def prepare(path,windows=None):
    if not path.is_absolute() or path.suffix.lower()!=".json" or path.stat().st_size>500000:raise Clarify("Нужен полный путь к JSON до 500 КБ.")
    base=path.resolve().parent
    data=json.loads(path.read_text("utf-8-sig"))
    return prepare_jobs(data["jobs"],base,bool(data.get("tile",True)),windows)

def prepare_jobs(jobs,base,tile,windows=None):
    if not 1<=len(jobs)<=8:raise Clarify("Студия принимает 1–8 заданий.")
    if windows is None and all(j["kind"]=="png" for j in jobs):windows=[]
    if windows is None:
        from .desktop10 import catalog
        windows=catalog()
    used=set()
    out=[]
    for job in jobs:
        kind=job["kind"]
        if kind not in NAMES:raise Clarify("Неизвестная задача.")
        spec=dict(job=job,base=str(base),files={})
        for item in job.get("layers",[]):
            if item.get("type")=="photo":
                f=local(base,item["file"])
                spec["files"][item["file"]]=hashlib.sha256(f.read_bytes()).hexdigest()
        if kind in ("word","excel"):validate(kind,job["items"])
        if kind in ("paint","png"):
            art62.size_of(job.get("size",[1920,1080]))
            if not 1<=len(job["layers"])<=128:raise Clarify("Проверьте число слоёв.")
        if kind=="browser":
            if job.get("direction","down") not in ("up","down") or type(job.get("steps",10))!=int or not 0<=job.get("steps",10)<=100000:raise Clarify("Проверьте направление и число прокруток.")
        if not 0.05<=job.get("delay",.35)<=10:raise Clarify("Интервал от 0,05 до 10 секунд.")
        spec.update(bind(job,windows,used) or {})
        out.append(spec)
    tile=tile and len(used)>1
    if tile and len(used) not in (2,4,6,8):raise Clarify("Для сетки нужны 2, 4, 6 или 8 окон. Иначе укажите tile=false.")
    return out,tile

def position(specs,tile,office):
    from .desktop10 import catalog
    from .act.window_grid import GridSpec,tile_windows
    bound=[s for s in specs if "binding" in s]
    if not bound:return
    import win32gui as gui,win32process
    now={t.hwnd:asdict(t) for t in catalog()}
    focus=gui.GetForegroundWindow()
    handles=[]
    for s in bound:
        h,pid,_=s["binding"]
        if not focus or pid==win32process.GetWindowThreadProcessId(focus)[1] or now.get(h)!=s["target"] or h in getattr(office,"windows",{}).values():
            raise Clarify("Цель занята или изменилась.")
        handles.append(h)
        s["focus"]=focus
    if tile:
        n=len(handles)
        result=tile_windows(GridSpec(2 if n==2 else n//2,1 if n==2 else 2),hwnds=handles,strict=True)
        if not result["ok"] or gui.GetForegroundWindow()!=focus:raise Clarify("Раскладка не подтверждена.")
    for s in bound:s["bounds"]=list(gui.GetWindowRect(s["binding"][0]))

class Gate:
    def __init__(self,spec,alive,report):
        self.spec=spec
        self.job=spec["job"]
        self.folder=Path(spec["channel"])
        self.alive=alive
        self.report=report
        self.version=-1
        self.last=0
        self.delay=self.job.get("delay",.35)
        self.direction=self.job.get("direction","down")
        self.add=[]
        self.paused=False
    def progress_state(self,state,message):
        atomic(self.folder/"state",dict(state=state,message=message))
        self.report(state,message)
    def check(self):
        while self.alive():
            data=json.loads((self.folder/"command").read_text("utf8"))
            if data["stop"]:raise InterruptedError
            if self.version!=data["rev"]:
                self.version=data["rev"]
                self.delay=data.get("delay",self.delay)
                self.direction=data.get("direction",self.direction)
                self.add=data.get("add",[])
                if self.add:validate(self.job["kind"],self.job["items"]+self.add)
                if self.paused!=data["pause"]:
                    self.paused=data["pause"]
                    self.progress_state("paused" if self.paused else "running","Пауза" if self.paused else "Продолжаю")
                    self.last=time.monotonic()
            if time.monotonic()-self.last>20:
                self.last=time.monotonic()
                self.progress_state("paused" if self.paused else "running","Пауза" if self.paused else "Проверка задания")
            if not self.paused:return
            time.sleep(.1)
        raise InterruptedError
    def rest(self):
        start=time.monotonic()
        while True:
            self.check()
            if time.monotonic()-start>=self.delay:return
            time.sleep(.04)

def preview65(gate,step):
    if not hasattr(gate,"spec") or "bounds" not in gate.spec:return
    gate.progress_state("running","@65 "+step)
    if step.endswith(" 1") or step.startswith("paint "):
        time.sleep(.22)
        gate.check()
    from . import marker27
    x,y,r,b=gate.spec["bounds"]
    if r-x>90 and b-y>130:
        marker27.get().point(gate.spec["binding"][0],(r-56,y+90),"activity")

def write_items(gate,guard,write,verify):
    done=gate.job["items"][:getattr(gate,"resumed66",0)]
    while True:
        gate.check()
        items=gate.job["items"]+gate.add
        if len(done)>=len(items):break
        guard()
        verify(done)
        if hasattr(gate,"checkpoint66"):gate.checkpoint66(items,len(done))
        else:preview65(gate,gate.job.get("kind","item")+" "+str(len(done)+1))
        guard()
        write(len(done),items[len(done)])
        guard()
        done.append(items[len(done)])
        verify(done)
        if hasattr(gate,"checkpoint66"):
            gate.checkpoint66(items,len(done))
            gate.mark66(len(done))
        else:gate.progress_state("running",f"Проверено · {len(done)}/{len(items)}")
        gate.rest()
    guard()
    verify(done)
    return len(done)

def office(gate,guard):
    from win32com.client import GetActiveObject
    job=gate.job
    from . import office66 as loc
    recovery=gate.spec.get("resume66")
    word=job["kind"]=="word"
    app=GetActiveObject("Word.Application" if word else "Excel.Application")
    docs=app.Documents if word else app.Workbooks
    if docs.Count!=1 or app.Windows.Count!=1 or not app.Visible:raise Clarify("Оставьте один видимый пустой документ.")
    doc=docs.Item(1)
    if doc.ReadOnly or doc.Path:raise Clarify("Для Студии нужен новый несохранённый документ.")
    window=app.Windows.Item(1)
    guard()
    if word:
        if doc.TrackRevisions or doc.Tables.Count or doc.Shapes.Count or doc.InlineShapes.Count or (recovery is None and doc.Content.Text!="\r"):raise Clarify("Word не пуст или включены исправления.")
        if recovery is not None:
            current=doc.Content.Text
            gate.resumed66=loc.reconcile(job["items"],recovery,[] if current=="\r" else current[:-1].split("\r"))
        def mark(i):
            end=doc.Content.End-1
            loc.show(gate,checked,f"word {i} {end}",lambda:loc.word_point(window,doc.Range(max(0,end-1),end)))
        def verify(rows):
            if doc.Content.Text!="\r".join(rows)+"\r":raise Clarify("Word изменён или текст не подтверждён.")
        def write(i,value):
            end=doc.Content.End-1
            doc.Range(end,end).InsertAfter(("\r" if i else "")+value)
    else:
        sheet=doc.Worksheets.Item(1)
        if sheet.ProtectContents or (recovery is None and app.WorksheetFunction.CountA(sheet.UsedRange)):raise Clarify("Первый лист не пуст или защищён.")
        width=len(job["items"][0])
        if recovery is not None:
            n=app.WorksheetFunction.CountA(sheet.UsedRange)
            if n%width or n>width*len(job["items"]):raise Clarify("Содержимое изменилось.")
            n=int(n//width)
            data=sheet.Range(sheet.Cells(1,1),sheet.Cells(n,width)).Value2 if n else ()
            gate.resumed66=loc.reconcile(job["items"],recovery,[[data]] if n*width==1 else [list(row) for row in data])
        def mark(i):
            loc.show(gate,checked,f"excel A{i}:{loc.column(width)}{i}",
                     lambda:loc.excel_point(window,sheet,sheet.Cells(i,width)))
        def verify(rows):
            if not rows:return
            cells=sheet.Range(sheet.Cells(1,1),sheet.Cells(len(rows),width))
            actual=cells.Value2
            actual=[[actual]] if len(rows)*width==1 else [list(row) for row in actual]
            if cells.HasFormula!=False or actual!=rows:raise Clarify("Данные Excel не совпали с образцом.")
        def write(i,row):
            cells=sheet.Range(sheet.Cells(i+1,1),sheet.Cells(i+1,width))
            if cells.MergeCells or app.WorksheetFunction.CountA(cells):raise Clarify("Строка занята.")
            for j,value in enumerate(row,1):
                if isinstance(value,str):sheet.Cells(i+1,j).NumberFormat="@"
            cells.Value2=row[0] if width==1 else (tuple(row),)
    def checked():
        guard()
        if docs.Count!=1 or app.Windows.Count!=1 or int(app.Windows.Item(1).Hwnd if word else app.Hwnd)!=gate.spec["binding"][0] or doc.Path or doc.ReadOnly:
            raise Clarify("Изменился документ.")
        if not word and (sheet.ProtectContents or app.ActiveSheet.Name!=sheet.Name):raise Clarify("Защита листа изменилась.")
    gate.mark66=mark
    gate.checkpoint66=lambda items,n:loc.store(job["kind"],gate.spec["binding"],items,n)
    try:count=write_items(gate,checked,write,verify)
    except InterruptedError:
        if (gate.folder/"command").is_file() and json.loads((gate.folder/"command").read_text("utf8"))["stop"]:
            (loc.root()/job["kind"]).unlink(missing_ok=True)
        raise
    (loc.root()/job["kind"]).unlink(missing_ok=True)
    return f"Проверено записей · {count}. Документ оставлен открытым без сохранения."

def art(gate,guard,root):
    job=gate.job
    def source(name):
        p=local(Path(gate.spec["base"]),name)
        if hashlib.sha256(p.read_bytes()).hexdigest()!=gate.spec["files"][name]:raise Clarify("Фото изменилось.")
        return p
    def tick(n,total):
        gate.check()
        gate.progress_state("running",f"Композиция · {n}/{total}")
    image=art62.compose(job,source,tick)
    gate.check()
    path=art62.publish(image,root)
    gate.check()
    gate.progress_state("running","PNG проверен · Results/"+path.name)
    if job["kind"]=="paint":
        from .work54 import paint_adapter
        from . import atelier63
        size=art62.size_of(job.get("paint_size",[320,180]))
        if size[0]*size[1]>2073600:raise Clarify("Слишком большой холст.")
        gate.check()
        guard()
        palette={}
        read,draw=paint_adapter(gate.alive,size,guard,palette)
        from PIL import Image,ImageOps
        source=ImageOps.pad(image,size,Image.Resampling.LANCZOS,color="white")
        goal=source if getattr(draw,"exact",False) else atelier63.projection(image,size,palette)
        mode="RGB" if goal.tobytes()==source.tobytes() else "Приближение палитрой Paint"
        gate.progress_state("running",mode)
        def check():
            gate.check()
            guard()
        def progress(state,msg):
            gate.progress_state(state,msg)
            gate.rest()
        preview65(gate,"paint "+str(goal.width)+"×"+str(goal.height))
        atelier63.transfer(goal,read,draw,check,progress)
        return mode+" · холст проверен · Results/"+path.name
    return "Проверено · Results/"+path.name

def scroll(gate,guard):
    from .act.motion54 import Motion
    from .act.window_group import Window,_scroll
    limit=gate.job.get("steps",10)
    class Control(Motion):
        finite62=bool(limit)
        def ready_step(self):
            if self.steps and self.steps>=limit>0:return False
            if self.steps:gate.rest()
            gate.check()
            guard()
            preview65(gate,gate.direction+" "+str(self.steps+1))
            guard()
            self.direction62=1 if gate.direction=="down" else -1
            return True
        def verified(self):
            super().verified()
            gate.progress_state("running",f"Прокрутка · {self.steps}")
    c=Control()
    ok,msg=_scroll(Window.pin(gate.spec["binding"][0]),1,0,c)
    if not limit or c.steps!=limit:raise Clarify(msg)
    guard()
    return f"Проверено прокруток · {c.steps}"

def run(spec,root,alive,report):
    gate=Gate(spec,alive,report)
    gate.check()
    kind=gate.job["kind"]
    if kind=="png":return art(gate,lambda:None,root)
    import pythoncom,win32gui as gui
    from .desktop10 import Target,check_target
    pythoncom.CoInitialize()
    try:
        target=Target(**spec["target"])
        validate_target=check_target(target,alive,painting=kind in ("paint","word","excel"))
        def guard():
            validate_target()
            if gui.GetForegroundWindow()!=spec["focus"] or list(gui.GetWindowRect(target.hwnd))!=spec["bounds"]:raise Clarify("Фокус или окно изменены.")
        guard()
        if kind=="paint":return art(gate,guard,root)
        if kind=="browser":return scroll(gate,guard)
        return office(gate,guard)
    finally:pythoncom.CoUninitialize()

def finish(record,task):
    cancelled=task.cancelled() or record["command"]["stop"]
    success=not cancelled and not task.exception() and task.result() is True
    record["final"]="Отменено" if cancelled else "Проверено" if success else "Не подтверждено"
    shutil.rmtree(record["folder"],ignore_errors=True)
    for k in ("spec","task","command"):record.pop(k,None)

def start(session,specs,tile):
    office=session.office
    jobs=session.jobs62
    used={rec["spec"]["binding"][0] for rec in jobs.values() if "binding" in rec.get("spec",{})}
    if len(office.active)+len(specs)>8 or any(s.get("binding",[None])[0] in used for s in specs):
        raise Clarify("Лимит исполнителей или окно занято.")
    position(specs,tile,office)
    records={}
    groups={}
    try:
        for i,spec in enumerate(specs,max(jobs,default=0)+1):
            key=f'Студия {i} · {NAMES[spec["job"]["kind"]]}'
            folder=Path(tempfile.mkdtemp(prefix="Freefall62-"))
            spec["channel"]=str(folder)
            command=dict(rev=0,pause=False,stop=False)
            records[i]=dict(key=key,folder=folder,command=command,spec=spec)
            atomic(folder/"command",command)
            groups[key]=dict(work54=dict(studio62=spec))
        office.dispatch_group(groups)
    finally:
        for i,r in records.items():
            if r["key"] not in office.active:
                shutil.rmtree(r["folder"],ignore_errors=True)
                continue
            number,task=office.active[r["key"]]
            r.update(number=number,task=task)
            jobs[i]=r
            task.add_done_callback(lambda task,rec=r:finish(rec,task))
    for i in list(jobs)[:-64]:
        if "final" in jobs[i]:del jobs[i]

def dashboard(session):
    lines=[]
    keys=set()
    for r in session.jobs62.values():
        keys.add(r["key"])
        state=r.get("final")
        if not state:
            try:state=json.loads((r["folder"]/"state").read_text("utf8"))["message"]
            except OSError:state="Запуск"
        lines.append(r["key"]+" — "+state)
    lines.extend(k+" — активно" for k in session.office.active if k not in keys)
    return "\n".join(lines) or "Задач нет"

def change(r,text):
    if not r or "final" in r or r["task"].done() or r["command"]["stop"]:raise Clarify("Нет такой активной задачи.")
    job=r["spec"]["job"]
    kind=job["kind"]
    cmd=dict(r["command"],rev=r["command"]["rev"]+1)
    op,_,arg=text.partition(" ")
    op=op.lower().rstrip(".!?")
    if op in ("пауза","приостанови"):cmd["pause"]=True
    elif op in ("продолжи","возобнови"):cmd["pause"]=False
    elif op in ("отмени","останови"):cmd["stop"]=True
    elif kind=="browser" and op in ("вверх","вниз"):cmd["direction"]="up" if op=="вверх" else "down"
    elif kind in ("word","excel") and op=="добавь":
        cmd["add"]=cmd.get("add",[])+[arg if kind=="word" else json.loads(arg)]
        validate(kind,job["items"]+cmd["add"])
    elif op=="интервал" and kind!="png":
        cmd["delay"]=float(arg.replace(",","."))
        if not .05<=cmd["delay"]<=10:raise Clarify("Интервал 0,05–10 секунд.")
    else:raise Clarify("Эта команда не подходит для задачи.")
    atomic(r["folder"]/"command",cmd)
    r["command"]=cmd

def handle(session,text):
    preview=re.fullmatch(r'студия "([^"]+)"',text,re.I)
    edit=re.fullmatch(r'студия (\d+) (.+)',text,re.I)
    action=text.casefold().rstrip(".!?")
    if action!="запусти студию" and getattr(session,"preview62",None):session.preview62=None
    if not preview and not edit and action not in ("запусти студию","диспетчер","диспетчер задач студии"):return False
    if not hasattr(session,"jobs62"):session.jobs62={}
    if preview:
        session.preview62=None
        for attr in ("preview59","preview60","preview61"):
            if hasattr(session,attr):setattr(session,attr,None)
        specs,tile=prepare(Path(preview[1]))
        session.preview62=(time.monotonic()+60,specs,tile)
        names=", ".join(NAMES[s["job"]["kind"]] for s in specs)
        message=names+(" · окна будут перемещены" if tile else "")+". Изменятся указанные холсты и пустые документы Office. Проверьте JSON. Для подтверждения в течение минуты — «Запусти студию»."
    elif action=="запусти студию":
        pending=getattr(session,"preview62",None)
        session.preview62=None
        if not pending or pending[0]<time.monotonic():raise Clarify("Повторите выбор проекта.")
        start(session,*pending[1:])
        message=dashboard(session)
    elif edit:
        change(session.jobs62.get(int(edit[1])),edit[2])
        message="Команда передана. Применяется на следующем шаге, пока исполнитель активен."
    else:message=dashboard(session)
    session.notify("notice",message=message)
    return True
