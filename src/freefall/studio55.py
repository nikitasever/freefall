"""Model-free drawing and guarded UI Automation lessons."""
import hashlib,json,os,re,time,uuid
from pathlib import Path
from PIL import Image,ImageDraw,ImageOps,ImageChops
from .voice_auto import Clarify
from . import work54 as w

SIZE=(120,100)
COLORS=dict(zip(("черный","красный","желтый","зеленый","голубой"),w.PALETTE))
COLORS["белый"]=w.WHITE

def parse(text):
    t=text.strip().rstrip(".!?")
    m=re.fullmatch(r'(?:фоном? |фон )?(?:нарисуй|продолжи рисунок) (?:по )?"([^"]+)" в (paint|пейнт|png)',t,re.I)
    if m:return dict(resume="продолжи рисунок" in t.lower().split(chr(34))[0],art=m[1],paint=m[2].lower()!="png")
    m=re.fullmatch(r'(?:фон )?(изучи интерфейс|запомни действия|повтори действия) "?([\w .-]{1,80}\.exe)"?(?: (\d+))?',t,re.I)
    if m:
        seconds=int(m[3] or 15)
        if not 1<=seconds<=180:raise Clarify("Запись от 1 до 180 секунд.")
        return dict(lesson=m[1].lower().split()[0],target=m[2].lower(),seconds=seconds)

def compose(path):
    if not path.is_absolute() or not path.is_file() or path.stat().st_size>16000000:
        raise Clarify("Нужен локальный файл до 16 МБ с полным путём.")
    out=Image.new("RGB",SIZE,w.WHITE)
    if path.suffix.lower()==".json":
        if path.stat().st_size>200000:raise Clarify("Слишком большое описание.")
        items=json.loads(path.read_text("utf-8-sig"))
        if not isinstance(items,list) or not 1<=len(items)<=500:raise Clarify("Нужно от 1 до 500 фигур.")
        d=ImageDraw.Draw(out)
        for obj in items:
            shape,xy,color=obj
            if shape not in ("линия","овал","прямоугольник","многоугольник") or color not in COLORS or not isinstance(xy,list) or not 4<=len(xy)<=1024 or len(xy)%2 or any(type(x)!=int or not 0<=x<SIZE[i%2] for i,x in enumerate(xy)):
                raise Clarify("Проверьте фигуру, координаты и цвет.")
            if shape in ("овал","прямоугольник") and (len(xy)!=4 or xy[0]>xy[2] or xy[1]>xy[3]):raise Clarify("Неверные границы фигуры.")
            if shape=="многоугольник" and len(xy)<6:raise Clarify("Нужно три вершины.")
            {"линия":d.line,"овал":d.ellipse,"прямоугольник":d.rectangle,"многоугольник":d.polygon}[shape](xy,fill=COLORS[color])
    else:
        with Image.open(path,formats=["PNG","JPEG","BMP","WEBP"]) as src:
            if src.width*src.height>16000000:raise Clarify("Слишком много пикселей.")
            small=ImageOps.contain(ImageOps.exif_transpose(src).convert("RGBA"),SIZE)
            out.paste(small,((120-small.width)//2,(100-small.height)//2),small)
        palette=Image.new("P",(1,1))
        palette.putpalette([v for col in COLORS.values() for v in col])
        out=out.quantize(palette=palette,dither=Image.Dither.NONE).convert("RGB")
    if out.tobytes()==Image.new("RGB",SIZE,w.WHITE).tobytes():raise Clarify("Пустой рисунок.")
    return out

def transfer(goal,read,draw,alive,report,resume=False):
    actual=read()
    blank=Image.new("RGB",SIZE,w.WHITE)
    if actual.tobytes()!=blank.tobytes() and not resume:raise Clarify("Нужен чистый холст или явная команда продолжения.")
    def pixels(img):return img.get_flattened_data() if hasattr(img,"get_flattened_data") else img.getdata()
    def validate(img):
        if img.size!=SIZE or any(a!=w.WHITE and a!=b for a,b in zip(pixels(img),pixels(goal))):
            raise Clarify("Холст содержит чужие пиксели. Остановлено.")
    validate(actual)
    if resume and actual.tobytes()==blank.tobytes():raise Clarify("Прежний рисунок отсутствует. Начните новый.")
    for row in range(0,100,10):
        for retry in range(2):
            before=read()
            if before.tobytes()!=actual.tobytes():raise Clarify("Холст изменился.")
            expected=actual.copy()
            expected.paste(goal.crop((0,row,120,row+10)),(0,row))
            for color,line in w.spans(actual,expected):
                if not alive():raise InterruptedError
                draw(color,line)
            actual=read()
            validate(actual)
            if actual.tobytes()==expected.tobytes():break
            report("running","Исправляю пропущенные участки")
        else:raise Clarify("Этап не подтверждён. Проверьте Paint.")
        report("running",f"Рисунок · {(row+10)}%")
    if read().tobytes()!=goal.tobytes():raise Clarify("Финальная проверка не пройдена.")
    return actual

def picture(art,paint,resume,root,alive,report):
    goal=compose(Path(art))
    if paint:
        read,draw=w.paint_adapter(alive)
    else:
        canvas=Image.new("RGB",SIZE,w.WHITE)
        read=canvas.copy
        draw=lambda c,line:ImageDraw.Draw(canvas).line(line,c)
    transfer(goal,read,draw,alive,report,resume and paint)
    root.mkdir(exist_ok=True,parents=True)
    file=root/("Drawing-"+uuid.uuid4().hex[:12]+".png")
    goal.save(file)
    with Image.open(file) as saved:
        if saved.convert("RGB").tobytes()!=goal.tobytes():raise Clarify("Ошибка записи PNG.")
    return "Проверено · Results/"+file.name

def scan(win):
    from comtypes import COMError
    api=win.api
    items=api.ElementFromHandle(win.h).FindAll(7,api.CreatePropertyCondition(win.ui.UIA_IsScrollPatternAvailablePropertyId,True))
    if items.Length>300:raise Clarify("Слишком много областей.")
    found={}
    for i in range(items.Length):
        el=items.GetElement(i)
        if el.CurrentProcessId!=win.proc.pid or el.CurrentIsPassword or el.CurrentIsOffscreen or not el.CurrentIsEnabled:continue
        aid=el.CurrentAutomationId
        key=json.dumps([el.CurrentControlType,aid,el.CurrentClassName])
        try:
            obj=el.GetCurrentPattern(10004)
            if not obj:continue
            scroll=obj.QueryInterface(win.ui.IUIAutomationScrollPattern)
            if not (scroll.CurrentHorizontallyScrollable or scroll.CurrentVerticallyScrollable):continue
            found[key]=None if key in found else scroll
        except COMError:continue
    return {k:v for k,v in found.items() if v is not None}

def pos(s):
    return [round(float(s.CurrentHorizontalScrollPercent),2),round(float(s.CurrentVerticalScrollPercent),2)]

def near(a,b):
    return len(a)==len(b)==2 and all(abs(x-y)<=.15 and (x==-1)==(y==-1) for x,y in zip(a,b))

def replay(data,lookup,frame,guard,report):
    steps=data["steps"]
    if not 1<=len(steps)<=300:raise Clarify("Нет подходящего урока.")
    current={k:pos(v) for k,v in lookup().items()}
    checkpoints=[dict(data["initial"])]
    for key,pair in steps:
        if key not in checkpoints[-1] or len(pair)!=2 or not all(type(v) in (float,int) and (v==-1 or 0<=v<=100) for v in pair):raise Clarify("Повреждён урок.")
        checkpoints.append({**checkpoints[-1],key:pair})
    def same(a,b):return a.keys()==b.keys() and all(near(a[k],b[k]) for k in a)
    matches=[i for i,state in enumerate(checkpoints) if same(state,current)]
    if not matches:raise Clarify("Исходное положение не совпадает с уроком.")
    start=0 if 0 in matches else matches[0]
    if start and len(matches)>1:raise Clarify("Неоднозначный этап для продолжения.")
    for i in range(start,len(steps)):
        guard()
        key,pair=steps[i]
        controls=lookup()
        before=frame().convert("RGB")
        if not same(checkpoints[i],{k:pos(v) for k,v in controls.items()}):raise Clarify("Пользователь изменил положение.")
        guard()
        controls[key].SetScrollPercent(*pair)
        for _ in range(20):
            time.sleep(.05)
            guard()
            if same(checkpoints[i+1],{k:pos(v) for k,v in lookup().items()}):
                after=frame().convert("RGB")
                if before.size==after.size and ImageChops.difference(before,after).getbbox():break
        else:raise Clarify("Нет визуального подтверждения. Повтор отключён.")
        report("running",f"Урок · {i+1}/{len(steps)}")
    guard()
    if not same(checkpoints[-1],{k:pos(v) for k,v in lookup().items()}):raise Clarify("Состояние изменилось.")

def lesson(mode,target,seconds,root,alive,report):
    from .control49 import Window
    win=Window(target)
    focus=win.gui.GetForegroundWindow()
    def guard():
        if not alive():raise InterruptedError
        win.guard(mode=="повтори")
        if mode=="повтори" and win.gui.GetForegroundWindow()!=focus:raise Clarify("Фокус изменился.")
    guard()
    path=root/"Lessons55"/hashlib.sha256(target.encode()).hexdigest()[:20]
    path.mkdir(exist_ok=True,parents=True)
    file=path/"lesson.json"
    if mode=="повтори":
        if not file.exists():raise Clarify("Сначала запишите урок.")
        data=json.loads(file.read_text("utf8"))
        if data["identity"]!=win.identity:raise Clarify("Другая программа.")
        replay(data,lambda:scan(win),win.frame,guard,report)
        return "Положение областей проверено"
    info=win.inspect()
    state={k:pos(v) for k,v in scan(win).items()}
    data=dict(identity=win.identity,initial=state,steps=[])
    if mode=="изучи":
        data["controls"]=info["controls"]
        file=path/"map.json"
    else:
        if not state:raise Clarify("Нет однозначных областей прокрутки. Установку и замену программы не выполняю.")
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            time.sleep(.25)
            guard()
            now={k:pos(v) for k,v in scan(win).items()}
            if now.keys()!=state.keys():raise Clarify("Структура окна изменилась.")
            for key,point in now.items():
                if not near(state[key],point):
                    data["steps"].append([key,point])
                    state={**state,key:point}
            if len(data["steps"])>300:raise Clarify("Слишком длинный урок.")
        if not data["steps"]:raise Clarify("Нет изменений для записи.")
    temp=path/uuid.uuid4().hex
    temp.write_text(json.dumps(data,allow_nan=False),encoding="utf8")
    os.replace(temp,file)
    return f"Областей {len(state)} · шагов {len(data['steps'])} · {file.name}"
