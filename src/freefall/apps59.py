"""Application-specific, verified operations for the Gemini planner."""
import hashlib
import re
import time
from .voice_auto import Clarify
from .visual56 import changed

BROWSERS = ("msedge.exe","chrome.exe")
LABEL = {"link":"открыть ссылку","append":"добавить в конец Word","draw":"нарисовать на чистом холсте",
         "scroll":"прокрутить страницу"}
RULES = {"link":r"перейди по ссылке|открой ссылку|перейди по ссылочке","append":r"напиши|допиши|добавь|вставь|составь|подготовь|создай|запиши",
         "draw":r"нарисуй|изобрази|нарисуйте|рисуй|начерти",
         "scroll":r"прокрути|пролистай|листай|полистай|проскролль|прокрутите"}
INSTRUCTIONS = {
    "link":"""Для перехода верни [["link","точная подпись видимой ссылки из списка links"]]. Не придумывай адрес.""",
    "append":"""В открытом Word допустима операция append. Верни [["append","готовый текст"]].
Напиши сам запрошенный текст на языке просьбы, до 2400 знаков, без Markdown. Для диктовки сохрани слова.
Текст будет только добавлен в конец без замены, сохранения и отправки. Не обещай другие операции.""",
    "draw":"""Для Paint верни [["draw","точное описание желаемого рисунка на русском"]].
Только рисунок на пустом холсте. Сохрани все пожелания, не подменяй объект.""",
    "scroll":"""Для прокрутки страницы верни [["scroll","вниз"]] или [["scroll","вверх"]].
Не планируй переход на другой сайт. Если направление не указано, выбери вниз."""}


def intent(app,text):
    if app in BROWSERS and re.search(RULES["link"],text,re.I):
        return "link"
    op = {"winword.exe":"append","mspaint.exe":"draw"}.get(app,"scroll" if app in BROWSERS else "")
    if op and re.search(r"\b(?:"+RULES[op]+r")\b",text,re.I):
        return op


def digest(value):
    return hashlib.sha256(str(value).encode("utf8")).hexdigest()


def word_token(hwnd):
    from .live.word36 import word_call
    token = word_call("snapshot")
    if token[0]!=hwnd:
        raise Clarify("Активный документ Word не совпадает с выбранным окном.")
    return token


def page(ui,site=None):
    nodes,frame=ui.snapshot()
    docs=[n for n in nodes if n.role==50030 and (n.visible or
          (site and not n.element.CurrentIsOffscreen and 0<=n.box[0]<n.box[2]<=frame.width
           and 0<=n.box[1]<frame.height-100 and n.box[3]>frame.height)) and "Scroll" in ui.patterns(n)]
    if len(docs)!=1:
        raise Clarify("Нет однозначной прокручиваемой страницы.")
    n=docs[0]
    def pattern(name):
        lib=ui.win.ui
        p=n.element.GetCurrentPattern(getattr(lib,"UIA_"+name+"PatternId"))
        return p.QueryInterface(getattr(lib,"IUIAutomation"+name+"Pattern"))
    scroll=pattern("Scroll")
    if not scroll.CurrentVerticallyScrollable:
        raise Clarify("Страница не поддерживает вертикальную прокрутку.")
    url=pattern("Value").CurrentValue
    if not url:
        raise Clarify("Не удалось проверить адрес страницы.")
    box=n.box
    if site:
        from urllib.parse import urlsplit
        parsed=urlsplit(url)
        if site!="YouTube" or parsed.scheme!="https" or parsed.hostname not in ("www.youtube.com","youtube.com"):
            raise Clarify("В выбранном окне не открыта страница YouTube.")
        box=(*box[:3],min(box[3],frame.height))
    return scroll, float(scroll.CurrentVerticalScrollPercent),digest((url,n.element.GetRuntimeId())),frame,box


def links(ui,nodes):
    from urllib.parse import urlsplit
    from .sections58 import safe
    docs=[n for n in nodes if n.visible and n.role==50030]
    if len(docs)!=1:
        return {}
    def url(node):
        try:
            return ui.pattern(node,"text").CurrentValue
        except Exception:
            return ""
    origin=urlsplit(url(docs[0]))
    if origin.scheme not in ("http","https") or not origin.netloc:
        return {}
    items={}
    for n in nodes:
        if n.visible and n.role==50005 and safe(n.name):
            value=url(n)
            dest=urlsplit(value)
            if ((dest.scheme,dest.netloc)==(origin.scheme,origin.netloc) and not dest.username
                    and not dest.password and not dest.query and value!=origin.geturl() and len(value)<=250):
                items[n.name]=None if n.name in items else (n,value)
    return {k:v for k,v in items.items() if v}


def follow(ui,name,stamp):
    if ui.focus!=ui.win.h:
        raise Clarify("Перейдите в браузер и повторите просьбу.")
    nodes,frame=ui.snapshot()
    target=links(ui,nodes).get(name)
    if not target or target[1]!=stamp:
        raise Clarify("Ссылка изменилась.")
    ui.guard()
    ui.pattern(target[0],"invoke").Invoke()
    for _ in range(15):
        time.sleep(.25)
        ui.guard()
        nodes,after=ui.snapshot()
        docs=[n for n in nodes if n.visible and n.role==50030]
        if len(docs)==1 and ui.pattern(docs[0],"text").CurrentValue==stamp and changed(frame,after,docs[0].box):
            ui.guard()
            return "Переход подтверждён · "+name
    raise Clarify("Адрес назначения не подтверждён. Нажатие не повторяю.")


def stamp(ui,op):
    if op=="append":
        return digest(word_token(ui.win.h))
    if op=="scroll":
        for attempt in range(10):
            try:
                return page(ui)[2]
            except Clarify:
                if attempt==9:
                    raise
                time.sleep(.35)
                ui.guard()
    return digest((ui.win.h,ui.win.gui.GetWindowText(ui.win.h)))


def validate(op,value):
    if not isinstance(value,str) or not value.strip() or len(value)>(2400 if op=="append" else 450):
        raise Clarify("Проверьте длину текста поручения.")
    if any(not c.isprintable() and c!="\n" for c in value):
        raise Clarify("Обнаружены служебные символы.")
    if op=="scroll" and value not in ("вверх","вниз"):
        raise Clarify("Не определено направление прокрутки.")


def scroll_page(ui,direction,expected,site=None):
    def read_page():
        return page(ui,site) if site else page(ui)
    scroll,before,identity,image,box=read_page()
    if identity!=expected:
        raise Clarify("Вкладка изменилась.")
    sign=1 if direction=="вниз" else -1
    if not 0<=before<=100 or (before==100 and sign==1) or (before==0 and sign==-1):
        raise Clarify("Граница страницы или позиция неизвестна.")
    ui.guard()
    active = ui.focus==ui.win.h
    # Absolute scroll targets make a retry idempotent if Chromium ignores the request.
    view=float(scroll.CurrentVerticalViewSize)
    if not 0<view<100:
        raise Clarify("Не удалось измерить область страницы.")
    goal=max(0.,min(100.,before+sign*view*70/(100-view)))
    if active:
        scroll.SetScrollPercent(-1.,goal)
    else:
        import win32gui as gui
        win=ui.win
        children=[]
        def visit(h,_):
            if gui.IsWindowVisible(h) and gui.GetClassName(h)=="Chrome_RenderWidgetHostHWND" and win.pid(h)==win.proc.pid:
                children.append(h)
            return True
        gui.EnumChildWindows(win.h,visit,None)
        l,t,r,b=box
        x,y=gui.ClientToScreen(win.h,((l+r)//2,(t+b)//2))
        if site:
            hit=gui.WindowFromPoint((x,y))
            if not hit or gui.GetAncestor(hit,2)!=win.h:
                raise Clarify("Вкладка перекрыта другим окном.")
            if not children and hit==win.h and gui.GetClassName(hit)=="Chrome_WidgetWin_1":
                children.append(hit)
        if len(children)!=1:
            raise Clarify("Не удалось определить область страницы.")
        a,c,d,e=gui.GetWindowRect(children[0])
        if not (a<=x<d and c<=y<e and -32768<=x<32768 and -32768<=y<32768):
            raise Clarify("Страница переместилась.")
        ui.guard()
        win.guard(True)
        gui.PostMessage(children[0],0x20A,((-360*sign)&65535)<<16,(x&65535)|((y&65535)<<16))
    last=None
    for attempt in range(10):
        time.sleep(.2)
        ui.guard()
        _,after,token,frame,_=read_page()
        if token!=identity:
            raise Clarify("Страница сменилась. Повтор отключён.")
        if last==after and 0<=after<=100 and (after-before)*sign>0 and changed(image,frame,box):
            ui.guard()
            return f"Прокрутка {direction} подтверждена · {before:.1f}% → {after:.1f}%"
        if active and attempt==4 and after==before and not changed(image,frame,box):
            ui.guard()
            scroll.SetScrollPercent(-1.,goal)
        last=after
    raise Clarify("Сдвиг страницы не подтверждён. Повтор отключён.")


def execute(ui,app,goals,confirmed,report,provider):
    if confirmed is not True or len(goals)!=1:
        raise Clarify("Нужно отдельное подтверждение поручения.")
    op,value,expected=goals[0]
    validate(op,value)
    ui.guard()
    if op in ("mouse","color","reference","resume") and app=="mspaint.exe" and stamp(ui,op)==expected and (provider.startswith(("gemini:","google:")) or (op in ("reference","resume") and provider=="offline")):
        return mouse_draw(ui,value,provider,report,op)
    if op=="link" and app in BROWSERS:
        return follow(ui,value,expected)
    if op=="scroll" and app in BROWSERS:
        return scroll_page(ui,value,expected)
    ui.win.guard(True)
    if op=="append" and app=="winword.exe":
        from .live.word36 import word_call
        token=word_token(ui.win.h)
        if digest(token)!=expected:
            raise Clarify("Документ изменился. Вставка отменена.")
        def valid():
            ui.guard()
            ui.win.guard(True)
            return True
        return word_call("append",token,value.replace("\n","\r"),valid)
    if op=="draw" and app=="mspaint.exe" and stamp(ui,op)==expected:
        from .desktop10 import catalog,check_target
        from .parallel23 import draw
        targets=[t for t in catalog() if t.hwnd==ui.win.h and t.pid==ui.win.proc.pid]
        if len(targets)!=1 or not provider.startswith(("gemini:","google:")):
            raise Clarify("Окно или провайдер Paint недоступны.")
        target=targets[0]
        guard=check_target(target,ui.alive,painting=True,independent=True,report=report)
        return draw(dict(provider=provider,value=value),target,guard,report)
    raise Clarify("План не соответствует выбранному приложению.")


def mouse_draw(ui,description,provider,report,mode='mouse'):
    import asyncio
    import win32gui as gui
    import win32api as api
    from . import parallel23,paint
    from .act.uia import window_nodes
    from .config import load_config
    from .desktop10 import catalog
    from .providers import get_provider
    from .ink59 import prepare
    hwnd=ui.win.h
    matches=[t for t in catalog() if t.hwnd==hwnd and t.pid==ui.win.proc.pid]
    if len(matches)!=1:
        raise Clarify("Не удалось привязать холст.")
    def canvas():
        ui.guard()
        frame=ui.win.frame()
        area=parallel23.canvas_box(window_nodes(matches[0],limit=320),
                                   gui.ClientToScreen(hwnd,(0,0)),frame.size)
        image=frame.crop(area).convert("L")
        if mode!="resume" and image.getextrema()[0]<235:
            raise Clarify("Требуется пустой белый холст.")
        return area,image
    gate=getattr(ui,"paint_gate",None)
    if gate:
        gate.acquire(ui.alive)
    if gate and mode!="resume":
        from .live import side36
        ui.guard()
        if side36.foreground()!=hwnd:
            side36.refocus(hwnd,ui.focus)
            time.sleep(.2)
        if side36.foreground()!=hwnd:
            raise Clarify("Не удалось активировать Paint.")
        ui.focus=hwnd
        ui.guard()
        bounds=side36.layout(hwnd)
        if bounds and ui.bounds[2]>bounds[2]+8:
            side36.prepare(hwnd)
            time.sleep(.3)
            ui.bounds=gui.GetWindowRect(hwnd)
    area,before=canvas()
    report("running","Готовлю и проверяю эскиз. Мышь пока свободна.")
    from . import color59,ink59
    from .providers.base import ProviderError
    from pathlib import Path
    from uuid import uuid4
    from PIL import Image,ImageDraw,ImageChops
    folder=Path(__file__).resolve().parents[2]/"Results"
    folder.mkdir(exist_ok=True)
    job=uuid4().hex
    target=None
    tools=paint.locate(matches[0])
    from .paint_resume59 import Progress,plan_id,rebuild
    progress=Progress(folder,(hwnd,ui.win.proc.pid,ui.win.proc.create_time()),area)
    def finish(read,tool,click,count=0):
        def update(state,message):
            report(state,message)
            if gate:
                gate.boundary(ui,read)
        result=color59.finish(target,preview,read,tools,tool,click,area,update,
            folder/("paint-"+job+".png"),
            lambda image,n:progress.record(job,target,preview,image,n),count)
        progress.complete()
        return result
    offset=0
    if mode=="resume":
        if gui.GetForegroundWindow()!=hwnd or not tools or not tools.fill or not tools.pencil:
            raise Clarify("Для продолжения оставьте Paint активным и откройте палитру.")
        screen=ui.win.frame().crop(area).convert("RGB")
        saved=progress.restore(screen,allow_outline=True)
        job,target,preview,count=saved[:4]
        if len(saved)==4:
            ui.guard()
            report("running",f"Холст совпал. Продолжаю после {count} заливок.")
            move,click,tool,check,*_=mouse_controls(ui,hwnd,True)
            def read():
                check(False)
                return ui.win.frame().crop(area).convert("RGB")
            if read().tobytes()!=screen.tobytes():
                raise Clarify("Холст изменился.")
            return finish(read,tool,click,count)
        generated,local_paths=rebuild(folder,saved,tools.colors,report)
        offset=count
        before=Image.new("L",screen.size,255)
        report("running",f"Проверено контуров · {offset}/{len(local_paths)}")
    if gate and not offset:
        gate.release()
    async def generate():
        config=load_config()
        model=get_provider(provider,config)
        if mode=="color":
            if not tools or not tools.fill or not tools.pencil or len(tools.colors)<5:
                raise Clarify("Разверните палитру Paint.")
            return await color59.source(description,model,config,report,(before.size,tools.colors))
        return await prepare(model,description,area,report)
    try:
        if not offset and mode=="reference":
            source=folder/"Reference.png"
            if provider=="offline" and not source.exists():
                source=folder.parent/"examples"/"rocket5905.png"
            if not source.is_file():
                raise Clarify("Добавьте образец Results/Reference.png.")
            with Image.open(source) as original:
                if original.width*original.height>16000000 or original.format!="PNG":
                    raise Clarify("Нужен PNG до 16 мегапикселей.")
                rgba=original.convert("RGBA")
                generated=Image.new("RGB",rgba.size,"white")
                generated.paste(rgba,mask=rgba.getchannel("A"))
        elif not offset:
            generated=asyncio.run(asyncio.wait_for(generate(),180))
    except ProviderError as exc:
        status=re.search(r"HTTP [45]\d\d",str(exc))
        raise Clarify("Не получен эскиз Gemini. "+(status[0] if status else "Проверьте подключение.")) from exc
    if mode!="mouse":
        if not tools or not tools.fill or not tools.pencil or len(tools.colors)<5:
            raise Clarify("Разверните Paint, чтобы были видны инструменты и палитра.")
        if not offset:
            if mode=="color":
                generated,target,local_paths,preview=generated
            else:
                target,local_paths,preview=color59.plan(generated,before.size,tools.colors,report)
            generated.save(folder/("source-"+job+".png"))
            target.save(folder/("target-"+job+".png"))
        paths=[[(x+area[0],y+area[1]) for x,y in run] for run in local_paths]
    else:
        paths=generated
        preview=ink59.preview(paths,area)
    proof=folder/("ink-"+job+".png")
    if not offset:
        preview.save(proof)
    report("running","Проверенный контур · Results/"+proof.name)
    if gate and not gate.held:
        gate.acquire(ui.alive)
    if area!=canvas()[0]:
        raise Clarify("Размер холста изменился.")
    if gui.GetForegroundWindow()!=hwnd:
        try:
            gui.SetForegroundWindow(hwnd)
        except Exception:
            raise Clarify("Выведите Paint на передний план и повторите просьбу.")
        time.sleep(.35)
    if gui.GetForegroundWindow()!=hwnd:
        raise Clarify("Paint не на переднем плане.")
    ui.focus=hwnd
    if area!=canvas()[0]:
        raise Clarify("Холст изменился.")
    if gate:
        gate.ev.SetEvent(gate.ready)
    report("running","Рисую мышью. Esc или движение мыши остановит рисунок.")
    move,click,tool,check,backend,_mouse_input=mouse_controls(ui,hwnd,target is not None)
    if target is not None:
        tool(tools.pencil)
        tool(tools.colors["000000"])
        if canvas()[0]!=area:
            raise Clarify("После выбора карандаша изменился холст.")

    if offset and ui.win.frame().crop(area).convert("RGB").tobytes()!=screen.tobytes():
        raise Clarify("Холст изменился.")
    digest=plan_id(local_paths) if target is not None and before.getextrema()==(255,255) else None
    allowed=Image.new("L",before.size)
    baseline=ui.win.frame().crop(area).convert('RGB') if digest else None
    for index,path in enumerate(paths):
        local=[(x-area[0],y-area[1]) for x,y in path]
        pen=ImageDraw.Draw(allowed)
        pen.line(local,fill=255,width=20,joint="curve")
        for x,y in (local[0],local[-1]):
            pen.ellipse((x-10,y-10,x+10,y+10),fill=255)
        if index<offset:
            continue
        def stroke():
            move(path[0],False)
            try:
                backend._dispatch([_mouse_input(2)])
                time.sleep(.012)
                for point in path[1:]:
                    move(point,True)
            finally:
                backend._dispatch([_mouse_input(4)])
        def read_stroke():
            check(False)
            return ui.win.frame().crop(area).convert("RGB")
        def verify(frame):
            current=frame.convert("L")
            excess=ImageChops.subtract(ImageChops.difference(before,current),allowed)
            if sum(excess.histogram()[30:])>12:
                raise Clarify("Линии за пределами плана. Проверьте Paint.")
            return all(current.crop((x-4,y-4,x+5,y+5)).getextrema()[0]<200 for x,y in local)
        def prepare_retry():
            move(gui.ScreenToClient(hwnd,tools.pencil),False)
            time.sleep(.15)
            if gui.GetForegroundWindow()!=hwnd:
                raise Clarify("Paint потерял фокус.")
            ui.guard()
        checked_stroke(stroke,read_stroke,verify,prepare_retry,report,time.sleep,baseline)
        if digest:
            move(gui.ScreenToClient(hwnd,tools.pencil),False)
            time.sleep(.09)
            check(False)
            snapshot=ui.win.frame().crop(area).convert("RGB")
            if sum(ImageChops.subtract(ImageChops.difference(before,snapshot.convert("L")),allowed).histogram()[30:])>12:
                raise Clarify("Изменения за пределами контура.")
            baseline=snapshot
            progress.record(job,target,preview,snapshot,index+1,digest)
            report("running",f"Контуры · {index+1}/{len(paths)}")
        if gate:
            gate.boundary(ui,read_stroke)
    ui.guard()
    time.sleep(.25)
    after=ui.win.frame().crop(area).convert("L")
    coverage=paint.verify_strokes(before,after,area,paths)
    ui.guard()
    if target is not None:
        move(gui.ScreenToClient(hwnd,tools.pencil),False)
        time.sleep(.2)
        def read():
            check(False)
            return ui.win.frame().crop(area).convert("RGB")
        return finish(read,tool,click)
    return f"Рисунок проверен в Paint · покрытие линий {coverage:.0%}"


def mouse_controls(ui,hwnd,color):
    import win32gui as gui
    import win32api as api
    from .act.windows import WindowsBackend,_mouse_input
    backend=WindowsBackend()
    left,top,width,height=backend._virtual_screen()
    last=api.GetCursorPos()
    def check(held):
        ui.guard()
        if api.GetCursorPos()!=last:
            raise Clarify("Курсор переместился. Рисование остановлено.")
        if (api.GetAsyncKeyState(27)&0x8000 or
                any(api.GetAsyncKeyState(k)&0x8000 for k in (2,4,16,17,18)) or
                bool(api.GetAsyncKeyState(1)&0x8000)!=held):
            raise Clarify("Мышь или клавиатура заняты. Рисование остановлено.")
    def move(point,held):
        nonlocal last
        check(held)
        pos=gui.ClientToScreen(hwnd,point)
        hit=gui.WindowFromPoint(pos)
        if not hit or (hit!=hwnd and not gui.IsChild(hwnd,hit)):
            raise Clarify("Холст перекрыт.")
        dx=int((pos[0]-left+.5)*65536/width)
        dy=int((pos[1]-top+.5)*65536/height)
        backend._dispatch([_mouse_input(0xC001|0x2000,dx,dy)])
        last=pos
        time.sleep(.005 if color else .009)
        check(held)
    def click(pos):
        move(pos,False)
        time.sleep(.055)
        check(False)
        try:
            backend._dispatch([_mouse_input(2)])
            time.sleep(.045)
        finally:
            backend._dispatch([_mouse_input(4)])
        time.sleep(.15)
        check(False)
    def tool(pos):
        click(gui.ScreenToClient(hwnd,pos))
    time.sleep(.6)
    return move,click,tool,check,backend,_mouse_input

def checked_stroke(draw,read,verify,prepare_retry,report,sleep,baseline):
    """Retry once only when every observed frame matches the last checkpoint."""
    unchanged=baseline.tobytes() if baseline is not None else None
    for attempt in range(2):
        draw()
        for _ in range(4):
            sleep(.09)
            frame=read()
            if verify(frame):
                return
            if unchanged is not None and frame.tobytes()!=unchanged:
                unchanged=None
        if attempt or unchanged is None:
            break
        prepare_retry()
        report("running","Штрих не появился. Проверяю холст перед одним повтором.")
        if read().tobytes()!=unchanged:
            break
    raise Clarify("Линия не подтверждена. Проверьте кисть и холст.")
