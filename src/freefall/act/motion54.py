"""Per-window scroll controls. No synthetic system input or focus restoration."""
import threading,time,re,asyncio
from pathlib import Path
from ..voice_auto import Clarify

NAMES={"один":1,"два":2,"три":3,"четыре":4,"пять":5,"шесть":6,"семь":7,"восемь":8}
NUM=r"(?:[1-8]|"+"|".join(NAMES)+")"
def slot(v):return NAMES.get(v,int(v) if v and v.isdigit() else None)

def parse(text):
    t=" ".join(text.lower().replace("ё","е").strip(" .!?").split())
    t=re.sub(r"^(?:фон|фоном|пожалуйста) ","",t)
    m=re.fullmatch(rf"(?:листай|прокручивай|прокрути|листаем) (?:все окна|({NUM}) ок(?:на|он))(?: (?:edge|эдж|youtube|ютуб))?(?: (вверх|вниз))?(?: до остановки| непрерывно| без остановки)?",t)
    if m and (m[1] or t.startswith(("листай","прокручивай","листаем")) or t.endswith(("остановки","непрерывно"))):
        return "start",slot(m[1]),-1 if m[2]=="вверх" else 1
    m=re.fullmatch(rf"(?:в окне ({NUM})[, ]+)?(еще быстрее|быстрее|ускорь|медленнее|замедли|(?:прям )?максимально быстро|продолжи|возобнови|приостанови|пауза|останови|стоп)(?: прокрутку)?(?: (?:в окне|окно) №?({NUM}))?",t)
    if not m or (m[1] and m[3]):return
    op=m[2]
    action=("max" if "максимально" in op else "faster" if "быстрее" in op or op=="ускорь" else
            "slower" if op in ("медленнее","замедли") else "pause" if op in ("пауза","приостанови") else
            "resume" if op in ("продолжи","возобнови") else "stop")
    return action,slot(m[1] or m[3]),None

class Motion(threading.Event):
    def __init__(self):
        super().__init__()
        self.delay=.35
        self.paused=False
        self.steps=0
        self.first=None
        self.started=time.monotonic()
        self.changed=threading.Event()
        self.notice=lambda *a:None

    def change(self,op):
        if op=="stop":self.set()
        elif op=="pause":self.paused=True
        elif op=="resume":self.paused=False
        elif op=="max":self.delay=.055
        elif op=="faster":self.delay=max(.055,self.delay*.6)
        elif op=="slower":self.delay=min(4,self.delay*1.7)
        else:raise ValueError(op)
        self.changed.set()

    def ready_step(self):
        then=time.monotonic()
        while not self.is_set():
            self.changed.clear()
            left=self.delay-(time.monotonic()-then) if self.steps else 0
            if not self.paused and left<=0:return True
            self.changed.wait(.06 if self.paused else min(.06,left))
        return False

    def verified(self):
        self.steps+=1
        if self.first is None:self.first=round((time.monotonic()-self.started)*1000)
        if self.steps==1 or self.steps%5==0:self.notice(self.steps,self.first)

def snapshot(h):
    from ..windows7 import capture
    img=capture(h,full=True)
    return img.crop((0,img.height//5,img.width,img.height)).convert("L").resize((96,72))

def different(a,b):
    from PIL import ImageChops
    hist=ImageChops.difference(a,b).histogram()
    return sum(hist[12:])>=a.width*a.height*.003

def cycle(window,scroll,ui,direction,control,frame=snapshot,front=None):
    if front is None:
        import win32gui
        front=win32gui.GetForegroundWindow
    while control.ready_step():
        direction=getattr(control,"direction62",direction)
        if not window.ready():return False,"Окно изменилось"
        focus=front()
        if not focus or focus==window.hwnd:return False,"Окно выбрано пользователем"
        old=scroll.CurrentVerticalScrollPercent
        if not 0<=old<=100:return False,"Нет позиции прокрутки"
        if (direction>0 and old>=100) or (direction<0 and old<=0):
            if getattr(control,"finite62",False):return False,"Достигнута граница страницы."
            if control.wait(.35):break
            continue
        before=frame(window.hwnd)
        if control.is_set() or control.paused:continue
        if not window.ready() or focus!=front():return False,"Смена активного окна"
        scroll.Scroll(ui.ScrollAmount_NoAmount,ui.ScrollAmount_SmallIncrement if direction>0 else ui.ScrollAmount_SmallDecrement)
        until=time.monotonic()+1.3
        while not control.wait(.04):
            if not window.ready() or front()!=focus:return False,"Смена окна во время шага"
            new=scroll.CurrentVerticalScrollPercent
            if 0<=new<=100 and (new-old)*direction>0 and different(before,frame(window.hwnd)):
                control.verified()
                break
            if time.monotonic()>=until:return False,"Шаг не подтверждён одновременно по UIA и изображению"
    return False,"Остановлено"

def bind_edge(n):
    from .window_group import _visible_apps,Window
    from .window_grid import GridSpec,tile_windows
    import win32gui as gui,win32con as wc
    candidates=[Window.pin(h) for h,title,exe in _visible_apps() if exe.lower()=="msedge.exe" and gui.GetClassName(h).startswith("Chrome_WidgetWin")]
    if len(candidates)!=n or n not in (2,4,6,8):raise Clarify("Оставьте ровно 2, 4, 6 или 8 отдельных окон Edge по запросу.")
    candidates.sort(key=lambda w:(gui.GetWindowRect(w.hwnd)[1],gui.GetWindowRect(w.hwnd)[0]))
    focus=gui.GetForegroundWindow()
    if not focus or any(not w.ready() or w.hwnd==focus or gui.GetWindowPlacement(w.hwnd)[1]!=wc.SW_SHOWNORMAL for w in candidates):
        raise Clarify("Оставьте обычные несвёрнутые окна Edge в фоне.")
    result=tile_windows(GridSpec(n//2 if n>2 else 2,2 if n>2 else 1),hwnds=[w.hwnd for w in candidates],strict=True)
    if not result["ok"] or focus!=gui.GetForegroundWindow() or any(not w.ready() for w in candidates):
        raise Clarify("Не подтверждена безопасная раскладка.")
    return candidates

class Fleet:
    def __init__(self,session):
        self.s=session
        self.active={}
        self.seq=80000

    def handle(self,text):
        match=re.fullmatch(r"(приостанови|продолжи) задачу (\d+)",text.strip(),re.I)
        if match and int(match[2]) in self.active:
            text=match[1]+" окно "+str(self.active[int(match[2])][0])
        speed=re.fullmatch(r"(?:скорость|темп) (?:прокрутки )?(?:окна (\d) )?([1-9]|10)",text.strip(),re.I)
        if speed:
            selected=[c for i,c,_ in self.active.values() if not speed[1] or int(speed[1])==i]
            if not selected:raise Clarify("Нет такой прокрутки.")
            for c in selected:
                c.delay=round(1.5*(.7**(int(speed[2])-1)),3)
                c.changed.set()
            self.s.notify("notice",message=f"Скорость {speed[2]} · окон {len(selected)}")
            return True
        if text.lower().strip()=="статус прокрутки":
            self.s.notify("notice",message=" · ".join(f"№{i} {'пауза' if c.paused else 'шагов '+str(c.steps)}" for i,c,_ in self.active.values()) or "Нет активных окон")
            return True
        request=parse(text)
        if request is None:return False
        op,n,direction=request
        if op!="start":
            if not self.active and n is None and "прокрут" not in text:return False
            targets=[x for x in self.active.values() if n is None or x[0]==n]
            if not targets:raise Clarify("Нет такой активной прокрутки.")
            for key,(i,control,task) in self.active.items():
                if n is not None and n!=i:continue
                control.change(op)
                if op in ("pause","resume"):
                    self.s.notify("progress",number=key,app=f"Edge · окно {i}",state="paused" if control.paused else "running",message="Пауза" if control.paused else "Продолжаю")
            self.s.notify("notice",message=f"Прокрутка · окон {len(targets)} · интервал {targets[0][1].delay:.2f} с")
            return True
        if self.active:raise Clarify("Сначала остановите предыдущую группу.")
        if n is None:
            import sys
            from .window_group import _visible_apps
            n=sum(e.lower()=="msedge.exe" for _,_,e in _visible_apps()) if sys.platform=="win32" else 0
        if n not in (2,4,6,8):raise Clarify("Назовите число окон Edge — 2, 4, 6 или 8.")
        import sys
        if sys.platform!="win32":raise Clarify("Нужна Windows.")
        import pythoncom,comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        windows=bind_edge(n)
        for i,w in enumerate(windows,1):
            self.seq+=1
            control=Motion()
            self.active[self.seq]=(i,control,asyncio.create_task(self.run(self.seq,i,w,direction,control)))
        return True

    async def run(self,key,i,window,direction,control):
        from .window_group import scroll_window
        loop=asyncio.get_running_loop()
        def report(state,msg):
            if key in self.active:self.s.notify("progress",number=key,app=f"Edge · окно {i}",state=state,message=msg)
        control.notice=lambda steps,first:loop.call_soon_threadsafe(report,"running",f"Подтверждено {steps} · первый шаг {first} мс")
        report("running","Проверяю окно")
        try:
            ok,msg=await asyncio.to_thread(scroll_window,window,direction,0,control)
            report("cancelled" if control.is_set() else "done" if ok else "failed",msg)
        except Exception as e:report("failed","Окно недоступно · "+type(e).__name__)
        finally:self.active.pop(key,None)

    async def close(self):
        jobs=list(self.active.values())
        for _,c,_ in jobs:c.change("stop")
        await asyncio.gather(*(j for _,_,j in jobs),return_exceptions=True)
