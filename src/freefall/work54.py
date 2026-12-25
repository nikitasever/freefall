"""Offline verified work units for the Unified process pool."""
import hashlib,json,os,re,time,uuid,zipfile
from pathlib import Path
from PIL import Image,ImageDraw,ImageChops
from .voice_auto import Clarify
ROOT=Path(__file__).resolve().parents[2]/"Results"
def handle(session,text):
    t=text.strip().rstrip(".!?")
    m=re.fullmatch(r'(?:фон(?:ом)? )?(?:продолжи |выполни )?серия "([^"]+)"',t,re.I)
    from . import studio55
    from . import visual56
    from . import vision57
    from . import map58
    spec=map58.parse(t) or vision57.parse(t) or visual56.parse(t) or studio55.parse(t)
    if spec:pass
    elif m:spec=dict(source=m[1])
    else:
        m=re.fullmatch(r'(?:фон(?:ом)? )?(?:нарисуй )?цветной дом в (paint|пейнт|png)',t,re.I)
        if not m:return False
        spec=dict(paint=m[1].lower()!="png")
    label="Серия" if "source" in spec else "Цветной дом"
    name=f"{label}/{session.office.seq+1}"
    if "art" in spec:name=f"Рисунок/{session.office.seq+1}"
    if "map58" in spec:name="Интерфейс/"+spec["map58"]["app"]
    if "vision57" in spec:
        details=spec["vision57"]
        from .voice_auto import Clarify as Issue
        try:
            app=details.get("app") or vision57.load(Path(details["profile"]))[0]
        except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:raise Issue("Проверьте профиль и образцы PNG.") from exc
        name="Интерфейс/"+app.casefold()
    if "visual" in spec:
        if "Маршрут/"+spec["target"].casefold() in getattr(session.office,"active",{}):raise Clarify("Окно занято маршрутом.")
        name="Интерфейс/"+spec["target"].casefold()
    if "lesson" in spec:name="Урок/"+spec["target"]
    if spec.get("paint"):
        name="Рисунок/Paint"
        if any(k.lower().startswith(("paint","mspaint")) for k in session.office.active):raise Clarify("Paint уже занят.")
    if "source" in spec:name="Серия/"+hashlib.sha256(os.path.normcase(spec["source"]).encode()).hexdigest()[:12]
    session.office.dispatch_group({name:dict(work54=spec)})
    return True

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def verify(folder):
    result={}
    for f in folder.iterdir():
        if f.is_symlink():raise Clarify("Неожиданная ссылка в результате.")
        if f.suffix in (".pptx",".docx",".xlsx"):
            with zipfile.ZipFile(f) as z:
                if z.testzip():raise Clarify("Ошибка контейнера Office.")
        elif f.suffix==".png":
            with Image.open(f) as im:im.verify()
        elif f.name=="layout.txt" and "нужно проверить" in f.read_text("utf8"):
            raise Clarify("Нужно проверить вёрстку в "+str(folder))
        result[f.name]=digest(f)
    if not any(k.endswith((".png",".docx",".xlsx",".pptx")) for k in result):raise Clarify("Нет готового результата.")
    return result

def batch(source,root,alive,report):
    from . import content48
    src=Path(source)
    if not src.is_absolute() or src.suffix.lower()!=".json" or src.stat().st_size>64000:raise Clarify("Укажите полный путь к JSON серии.")
    raw=src.read_bytes()
    jobs=json.loads(raw.decode("utf-8-sig"))["jobs"]
    if not isinstance(jobs,list) or not 1<=len(jobs)<=12:raise Clarify("Допустимо 1–12 документов.")
    folder=root/("Series-"+hashlib.sha256(str(src.resolve()).encode()+raw).hexdigest()[:24])
    folder.mkdir(exist_ok=True,parents=True)
    for i,job in enumerate(jobs,1):
        if not alive():raise InterruptedError
        file=(src.parent/job["source"]).resolve()
        if file.parent!=src.parent.resolve() or file.suffix.lower() not in (".json",".csv",".md") or (file.exists() and file.stat().st_size>3000000):raise Clarify("Данные должны лежать рядом с описанием серии.")
        def fingerprint():
            value=digest(file) if file.is_file() else "missing"
            if job.get("alternative"):
                other=(src.parent/job["alternative"]).resolve()
                if other.parent!=src.parent.resolve() or other.suffix.lower() not in (".json",".csv",".md") or (other.exists() and other.stat().st_size>3000000):raise Clarify("Неверный резервный файл.")
                value+=digest(other) if other.is_file() else "missing"
            return value
        key=fingerprint()
        state=folder/f"{i}.json"
        if state.exists():
            try:
                entry=json.loads(state.read_text())
                if re.fullmatch("Content-[a-f0-9]{12}",entry["dir"]) and entry["source"]==key and verify(folder/entry["dir"])==entry["files"]:
                    report("running",f"Документ {i} уже проверен")
                    continue
            except (OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile,Clarify):pass
        mode=job["mode"]
        if mode not in content48.KINDS.values():raise Clarify("Проверьте формат документа.")
        try:
            if not file.is_file():raise Clarify("Нет основного файла серии.")
            dest=content48.generate(mode,str(file),folder,alive,report)
        except (Clarify,ValueError,KeyError,TypeError) as error:
            alternative=job.get("alternative")
            if not alternative:raise
            backup=(src.parent/alternative).resolve()
            if backup.parent!=src.parent.resolve() or backup.suffix.lower() not in (".json",".csv",".md") or backup==file or backup.stat().st_size>3000000:raise Clarify("Проверьте резервный источник.") from error
            if not alive():raise InterruptedError
            report("running","Использую разрешённый резервный источник "+backup.name)
            dest=content48.generate(mode,str(backup),folder,alive,report)
        files=verify(dest)
        if not alive() or fingerprint()!=key:raise Clarify("Источник изменился или задание остановлено.")
        tmp=folder/uuid.uuid4().hex
        tmp.write_text(json.dumps(dict(source=key,dir=dest.name,files=files)))
        os.replace(tmp,state)
    return f"Проверено {len(jobs)} · Results/{folder.name}"

WHITE=(255,255,255)
PALETTE={(0,0,0):("black","черный"),(237,28,36):("red","красный"),(255,242,0):("yellow","желтый"),(34,177,76):("green","зеленый"),(0,162,232):("turquoise","бирюзовый")}
def scene():
    black,red,yellow,green,blue=PALETTE
    im=Image.new("RGB",(120,100),WHITE)
    d=ImageDraw.Draw(im)
    for fill in (False,True):
        def style(c):return dict(outline=black,fill=c if fill else None)
        d.ellipse((91,7,109,25),**style(yellow))
        d.polygon([(0,78),(28,71),(69,75),(119,68),(119,99),(0,99)],**style(green))
        d.rectangle((32,42,87,83),**style(yellow))
        d.rectangle((72,18,79,36),**style(red))
        d.polygon([(24,43),(59,12),(95,43)],**style(red))
        d.rectangle((53,58,66,83),**style(red))
        for x in (36,70):d.rectangle((x,51,x+12,65),**style(blue))
        yield ("Заливка" if fill else "Контуры"),im.copy()
    for x in (36,70):
        d.line((x+6,51,x+6,65),black);d.line((x,58,x+12,58),black)
    d.ellipse((61,69,63,71),yellow)
    d.polygon([(53,84),(66,84),(84,99),(40,99)],yellow,black)
    for x in (13,104):
        d.rectangle((x-1,64,x+1,82),black)
        d.polygon([(x-11,71),(x,42),(x+11,71)],green,black)
    yield "Детали",im.copy()

def spans(old,new):
    for color in PALETTE:
        for y in range(new.height):
            x=0
            while x<new.width:
                start=x
                while x<new.width and new.getpixel((x,y))==color and old.getpixel((x,y))!=color:x+=1
                if x>start:yield color,(start,y,x-1,y)
                else:x+=1

def render(read,draw,alive,report):
    previous=Image.new("RGB",(120,100),WHITE)
    for name,want in scene():
        if read().tobytes()!=previous.tobytes():raise Clarify("Холст изменён.")
        for attempt in range(2):
            if not alive():raise InterruptedError
            report("running",name if not attempt else "Локальная коррекция")
            for color,line in spans(previous,want):
                if not alive():raise InterruptedError
                draw(color,line)
            actual=read()
            if actual.tobytes()==want.tobytes():break
            def pixels(img):
                return img.get_flattened_data() if hasattr(img,"get_flattened_data") else img.getdata()
            if any(a!=b and a!=c for a,b,c in zip(pixels(actual),pixels(want),pixels(previous))):raise Clarify("Неожиданный цвет или постороннее изменение.")
            previous=actual
        else:raise Clarify("Не подтверждён этап "+name)
        previous=want
    return previous

def paint_adapter(alive,size=(120,100),extra_guard=lambda:None,palette=None):
    from . import desktop10,gestures17,windows7
    from .act import uia
    from .parallel23 import canvas_box
    import win32gui as gui
    targets=[t for t in desktop10.catalog() if t.app.lower()=="mspaint"]
    if len(targets)!=1:raise Clarify("Нужен один Paint в фоне. Для файла скажите «Цветной дом в PNG».")
    t=targets[0]
    front=gui.GetForegroundWindow()
    guard=desktop10.check_target(t,alive,painting=True)
    def check():
        extra_guard()
        guard()
        if not front or front==t.hwnd or gui.GetForegroundWindow()!=front:raise Clarify("Фокус изменился.")
    client=gestures17.Client(t,check)
    def box():
        check()
        return canvas_box(uia.window_nodes(t,limit=400),gui.ClientToScreen(t.hwnd,(0,0)),client.size)
    area=box()
    x,y=area[:2]
    if area[2]-x<size[0] or area[3]-y<size[1]:raise Clarify("Недостаточно места на холсте.")
    def read():
        time.sleep(.08)
        if box()!=area:raise Clarify("Размер холста изменился.")
        frame=windows7.capture(t.hwnd,full=True).convert("RGB")
        check()
        if frame.size!=client.size:raise Clarify("Нужен масштаб 1:1.")
        return frame.crop((x,y,x+size[0],y+size[1]))
    def select(names):
        nodes=uia.window_nodes(t,keep=True,limit=400)
        try:
            matches=[n for n in nodes if n.enabled and n.ptr and n.name.lower().replace("ё","е") in names]
            check()
            if len(matches)!=1 or not uia._invoke(matches[0].ptr):raise Clarify("Нет однозначной команды Paint. Использовать PNG? Скажите «Цветной дом в PNG».")
            time.sleep(.06)
            check()
        finally:
            for n in nodes:
                if n.ptr:uia._release(n.ptr)
    inline=False
    def hex_fields(nodes):
        return [n for n in nodes if n.enabled and n.automation_id.casefold() in
                ("hexcolorinput","hextextbox","hexcolortextbox") and n.role.casefold() in
                ("edit","поле","поле ввода") and re.fullmatch("#?[0-9a-fA-F]{6}",n.value)]
    if palette is not None:
        from .atelier63 import available
        nodes=uia.window_nodes(t,limit=400)
        palette.update(available(nodes))
        inline=len(hex_fields(nodes))==1
    else:palette=PALETTE
    def set_rgb(color):
        nodes=uia.window_nodes(t,keep=True,limit=400)
        try:
            fields=hex_fields(nodes)
            check()
            if len(fields)!=1 or not fields[0].ptr:raise Clarify("Поле цвета недоступно.")
            value=("#" if fields[0].value.startswith("#") else "")+bytes(color).hex()
            if not uia._set_value(fields[0].ptr,value):raise Clarify("Цвет не задан.")
            check()
            if str(uia._get_property(fields[0].ptr,uia.UIA_VALUE_VALUE_PROPERTY_ID)).casefold()!=value:
                raise Clarify("Цвет не подтверждён.")
        finally:
            for n in nodes:
                if n.ptr:uia._release(n.ptr)
    selected=None
    def draw(color,line):
        nonlocal selected
        if selected!=color:
            if selected is None:select(("карандаш","pencil"))
            if color in palette:select(palette[color])
            elif inline:set_rgb(color)
            else:raise Clarify("Цвет недоступен.")
            selected=color
            if box()!=area:raise Clarify("Холст перемещён.")
        a,b,c,_=line
        client.perform([(x+i,y+b) for i in range(a,c+1)],stroke=True)
    draw.exact=inline
    return read,draw

def run(alive,report,source=None,paint=False,root=ROOT,art=None,resume=False,lesson=None,target=None,seconds=15,visual=None,vision57=None,map58=None,edge59=None,parallel59=None,route60=None,plan61=None,studio62=None):
    if studio62 is not None:
        from .studio62 import run as run62
        return run62(studio62,root,alive,report)
    if plan61 is not None:
        from .plan61 import run as run61
        return run61(plan61,root,alive,report)
    if route60 is not None:
        from .route60 import run as run60
        return run60(route60,alive,report)
    if parallel59 is not None:
        from .parallel59 import run as parallel
        return parallel(parallel59,alive,report)
    if edge59 is not None:
        from .along59 import open_site
        return open_site(*edge59,alive,report)
    if map58 is not None:
        from .map58 import run as discover
        return discover(**map58,root=root,alive=alive,report=report)
    if vision57 is not None:
        from .vision57 import run as run57
        return run57(**vision57,root=root,alive=alive,report=report)
    if visual is not None:
        from . import visual56
        return visual56.run(target,visual,alive,report)
    from . import studio55
    if art:return studio55.picture(art,paint,resume,root,alive,report)
    if lesson:return studio55.lesson(lesson,target,seconds,root,alive,report)
    if source:return batch(source,root,alive,report)
    if paint:read,draw=paint_adapter(alive)
    else:
        im=Image.new("RGB",(120,100),WHITE)
        read=im.copy
        draw=lambda color,line:ImageDraw.Draw(im).line(line,color)
    final=render(read,draw,alive,report)
    root.mkdir(exist_ok=True,parents=True)
    path=root/("House-"+uuid.uuid4().hex[:12]+".png")
    final.save(path)
    with Image.open(path) as check:
        if check.tobytes()!=final.tobytes():raise Clarify("Не удалось проверить файл.")
    return "Проверено · Results/"+path.name
