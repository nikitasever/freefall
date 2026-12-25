"""Visual goal planning for non-UIA windows. No system input or focus calls."""
import ctypes, hashlib, heapq, json, os, re, time, uuid
from pathlib import Path
from PIL import Image, ImageChops, ImageStat
from .voice_auto import Clarify
from .desktop10 import BLOCKED, SECRET

def parse(text):
    naked=re.fullmatch(r'(?:фон )?зрение "?([\w .-]{1,72}\.exe)"? контуры',text.strip(),re.I)
    if naked:
        app=naked[1].lower()
        if app[:-4] in BLOCKED:raise Clarify("Исключённая программа.")
        return dict(vision57=dict(app=app,op="контуры"))
    m=re.fullmatch(r'(?:фон )?зрение "([^"]+)" (обзор|забыть|план .+|цель .+)',text.strip(),re.I)
    if not m:return
    file=Path(m[1])
    if not file.is_absolute() or file.suffix.lower()!=".json":raise Clarify("Укажите полный путь к профилю JSON.")
    op,_,goal=m[2].partition(" ")
    return dict(vision57=dict(profile=str(file),op=op.lower(),goal=goal.strip()))

def digest(data):return hashlib.sha256(data).hexdigest()

def load(path):
    if path.stat().st_size>64000:raise Clarify("Слишком большой профиль.")
    raw=path.read_bytes()
    obj=json.loads(raw.decode("utf-8-sig"))
    app=obj["app"].lower()
    if not re.fullmatch(r"[\w .-]{1,80}\.exe",app) or app[:-4] in BLOCKED:raise Clarify("Недопустимая программа.")
    if not 1<=len(obj["states"])<=32 or len(obj["edges"])>96:raise Clarify("Проверьте размер карты.")
    images={}
    signature=hashlib.sha256(raw)
    for name,value in obj["states"].items():
        if not isinstance(name,str) or not name.strip() or len(name)>80:raise Clarify("Нужно название состояния.")
        p=(path.parent/value).resolve()
        if p.parent!=path.parent.resolve() or p.suffix.lower()!=".png" or p.stat().st_size>1000000:
            raise Clarify("Укажите локальный PNG рядом с профилем.")
        signature.update(p.read_bytes())
        with Image.open(p,formats=["PNG"]) as im:
            if min(im.size)<8 or max(im.size)>320:raise Clarify("Образец должен быть от 8 до 320 пикселей.")
            ref=im.convert("RGB")
            if ImageStat.Stat(ref.convert("L")).stddev[0]<8:raise Clarify("Образец слишком однотонный.")
            images[name]=ref
    for edge in obj["edges"]:
        if not isinstance(edge,list) or len(edge)!=3:raise Clarify("Нужны исходный экран, меню и результат.")
        a,command,b=edge
        if a==b or a not in images or b not in images or not isinstance(command,str) or not 1<=len(command)<=160 or SECRET.search(command):
            raise Clarify("Недопустимый переход.")
    return app,images,obj["edges"],signature.hexdigest()

def find(frame,template,scales=(1,1.25,1.5,2,.8)):
    """Sparse luminance anchors filter translations. Verify every candidate in RGB."""
    gray=frame.convert("L")
    hits=[]
    for scale in scales:
        w,h=(round(v*scale) for v in template.size)
        if w>frame.width or h>frame.height:continue
        ref=template.resize((w,h))
        mono=ref.convert("L")
        hist=gray.histogram()
        step=max(1,min(w,h)//12)
        anchors=sorted((sum(hist[max(0,v-10):v+11]),x,y,v)
            for x in range(1,w-1,step) for y in range(1,h-1,step)
            for v in [mono.getpixel((x,y))])
        mask=None
        used=[]
        for _,x,y,v in anchors:
            if any(abs(x-i)+abs(y-j)<max(2,min(w,h)//5) for i,j in used):continue
            used.append((x,y))
            region=gray.crop((x,y,x+gray.width-w+1,y+gray.height-h+1))
            part=region.point([255 if abs(k-v)<=12 else 0 for k in range(256)])
            mask=part if mask is None else ImageChops.darker(mask,part)
            if not mask.getbbox() or len(used)>=10:break
        if mask is None or not mask.getbbox():continue
        maskbytes=mask.tobytes()
        if maskbytes.count(b'\xff')>3000:raise Clarify("Слишком много похожих мест. Уточните образец.")
        pos=maskbytes.find(b'\xff')
        while pos>=0:
            y,x=divmod(pos,mask.width)
            box=(x,y,x+w,y+h)
            delta=ImageChops.difference(frame.crop(box),ref)
            if max(ImageStat.Stat(delta).rms)<7:
                if hits and any(abs(a-b)>2 for a,b in zip(hits[0],box)):
                    raise Clarify("Найдено несколько совпадений. Команда не отправлена.")
                hits.append(box)
            pos=maskbytes.find(b'\xff',pos+1)
    return hits[0] if hits else None

def observe(frame,images):
    return {name:box for name,ref in images.items() if (box:=find(frame,ref)) is not None}

def route(visible,goal,edges,allowed,history,excluded):
    pending=[(0,[],s) for s in visible]
    heapq.heapify(pending)
    seen=set()
    while pending:
        cost,path,state=heapq.heappop(pending)
        if state==goal:return path
        if state in seen:continue
        seen.add(state)
        for i,(a,cmd,b) in enumerate(edges):
            if a==state and i not in excluded and (path or cmd in allowed):
                heapq.heappush(pending,(cost+10-min(3,history.get(str(i),0)),path+[i],b))
    raise Clarify("Безопасный маршрут не найден. Проверьте меню и образцы.")

def execute(port,images,edges,goal,op,history,save,report):
    if op!="обзор" and goal not in images:raise Clarify("Цель отсутствует в карте.")
    excluded=set()
    def scan():
        port.guard()
        view=observe(port.frame(),images)
        port.guard()
        return view
    current=scan()
    if op=="обзор":
        return "Образцы · "+(", ".join(f"{k} {v}" for k,v in current.items()) or "совпадений нет")+" · Меню · "+", ".join(port.menu())[:800]
    if goal in current:
        if goal not in scan():raise Clarify("Нестабильная цель.")
        return "Цель уже достигнута · "+goal
    for _ in range(24):
        menu=port.menu()
        plan=route(current,goal,edges,menu,history,excluded)
        if op=="план":return " → ".join(edges[i][1] for i in plan)
        i=plan[0]
        start,cmd,end=edges[i]
        stable=scan()
        if stable!=current:
            if goal in stable and goal in scan():return "Цель подтверждена · "+goal
            current=stable
            continue
        if end in current:raise Clarify("Неоднозначный переход.")
        if port.menu().get(cmd)!=menu[cmd]:
            excluded.add(i)
            continue
        report("running","Зрение · "+cmd)
        port.guard()
        port.send(cmd,menu[cmd])
        excluded.add(i)
        deadline=time.monotonic()+4
        while True:
            port.guard()
            after=scan()
            if after and (end in after or set(after)-set(current)):
                time.sleep(.12)
                if scan()==after:break
            if time.monotonic()>deadline:raise Clarify("Результат не подтверждён. Повтор отключён.")
            time.sleep(.12)
        if end in after:
            history[str(i)]=min(100,history.get(str(i),0)+1)
            save(history)
        else:
            report("running","Другой экран · ищу обходной путь")
            excluded.update(j for j,e in enumerate(edges) if e[1]==cmd)
        current=after
        if goal in current:return "Цель подтверждена · "+goal
    raise Clarify("Исчерпан лимит перепланирования.")

class Port:
    def __init__(self,app,alive):
        import win32gui,psutil
        from .desktop10 import catalog,check_target
        candidates=[t for t in catalog() if t.app.lower()+".exe"==app]
        if len(candidates)!=1:raise Clarify("Оставьте одно обычное окно программы в фоне.")
        t=candidates[0]
        self.h=t.hwnd
        self.gui=win32gui
        self.focus=win32gui.GetForegroundWindow()
        self.bounds=win32gui.GetWindowRect(self.h)
        self.check=check_target(t,alive)
        exe=Path(psutil.Process(t.pid).exe())
        stat=exe.stat()
        self.identity=[str(exe),stat.st_size,stat.st_mtime_ns,win32gui.GetClassName(self.h)]
        self.guard()

    def guard(self):
        self.check()
        if not self.focus or self.gui.GetForegroundWindow()!=self.focus or self.gui.GetWindowRect(self.h)!=self.bounds:
            raise Clarify("Изменился фокус или положение окна.")

    def frame(self):
        from .windows7 import capture
        return capture(self.h,full=True)

    def menu(self):
        self.guard()
        found={}
        user=ctypes.WinDLL("user32")
        get=user.GetMenuStringW
        user.GetSubMenu.restype=user.GetMenu.restype=ctypes.c_void_p
        def walk(h,prefix,depth):
            if not h or depth>6:return
            for index in range(user.GetMenuItemCount(ctypes.c_void_p(h))):
                flags=user.GetMenuState(ctypes.c_void_p(h),index,0x400)
                if flags & 3:continue
                buf=ctypes.create_unicode_buffer(256)
                n=get(ctypes.c_void_p(h),index,buf,len(buf),0x400)
                if not n or n>=255:continue
                label=buf.value.split("\t")[0].replace("&","").strip()
                if not label or "/" in label:continue
                name=prefix+label
                sub=user.GetSubMenu(ctypes.c_void_p(h),index)
                if sub:walk(sub,name+"/",depth+1)
                else:
                    if flags & (0x800|0x100):continue
                    ident=user.GetMenuItemID(ctypes.c_void_p(h),index)
                    if 0<ident<65536:found[name]=ident if name not in found else None
        walk(user.GetMenu(ctypes.c_void_p(self.h)),"",0)
        return {k:v for k,v in found.items() if v and list(found.values()).count(v)==1}

    def send(self,cmd,ident):
        if self.menu().get(cmd)!=ident:raise Clarify("Команда меню изменилась.")
        self.guard()
        result=ctypes.c_size_t()
        if not ctypes.windll.user32.SendMessageTimeoutW(ctypes.c_void_p(self.h),0x111,ident,0,0x23,750,ctypes.byref(result)):
            raise Clarify("Нет ответа от программы. Повтор отключён.")
        self.guard()

def run(op,root,alive,report,profile=None,goal="",app=None):
    if op=="контуры":
        port=Port(app,alive)
        items=regions(port.frame())
        port.guard()
        for i in range(0,len(items),4):
            report("running"," · ".join(f"{k} {box}" for k,box in items[i:i+4]))
        return f"Найдено возможных элементов · {len(items)}"

    app,images,edges,key=load(Path(profile))
    folder=root/"Vision57"/key
    if op=="забыть":
        if folder.is_dir():
            for f in folder.glob("*.json"):f.unlink()
        return "Статистика профиля удалена"
    port=Port(app,alive)
    folder.mkdir(parents=True,exist_ok=True)
    file=folder/(digest(json.dumps(port.identity).encode())+".json")
    history={}
    if file.exists():
        try:
            stats=json.loads(file.read_text())
            history={k:v for k,v in stats.items() if type(v)==int and 0<v<=100}
        except (ValueError,AttributeError):pass
    def save(data):
        tmp=folder/uuid.uuid4().hex
        tmp.write_text(json.dumps(data))
        os.replace(tmp,file)
    return execute(port,images,edges,goal,op,history,save,report)

def regions(frame):
    """Propose bordered controls without clicking or retaining screen content."""
    from PIL import ImageFilter
    mono=frame.convert("L")
    factor=max(1,frame.width/900,frame.height/700)
    mono=mono.resize((round(frame.width/factor),round(frame.height/factor)))
    lo=mono.filter(ImageFilter.MinFilter(3))
    hi=mono.filter(ImageFilter.MaxFilter(3))
    edge=ImageChops.subtract(hi,lo).point([0 if x<40 else 255 for x in range(256)])
    w,h=edge.size
    buf=bytearray(edge.tobytes())
    boxes=[]
    for i in range(len(buf)):
        if not buf[i]:continue
        queue=[i]
        buf[i]=0
        l=r=i%w
        t=b=i//w
        for p in queue:
            y,x=divmod(p,w)
            l=min(l,x);r=max(r,x);t=min(t,y);b=max(b,y)
            for k in (p-1,p+1,p-w,p+w):
                if 0<=k<len(buf) and buf[k] and abs(k%w-x)<=1:
                    buf[k]=0
                    queue.append(k)
        dx,dy=r-l,b-t
        if not (9<=dy<=110 and 9<=dx<=500 and .5<=dx/dy<=20):continue
        perimeter=sum(bool(edge.getpixel((x,y))) for x in range(l,r+1) for y in (t,b))
        perimeter+=sum(bool(edge.getpixel((x,y))) for y in range(t,b+1) for x in (l,r))
        if perimeter<1.1*(dx+dy):continue
        kind="поле" if dx>4*dy else "инструмент" if dx<1.4*dy else "кнопка"
        boxes.append((kind,tuple(round(z*factor) for z in (l,t,r+1,b+1))))
    return boxes[:80]
