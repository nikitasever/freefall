"""Explicit, local window operations. One disposable process per application."""
import re
import time
import uuid
from pathlib import Path
from .voice_auto import Clarify

EXES = dict(Word="winword", Excel="excel", PowerPoint="powerpnt", Chrome="chrome",
            Edge="msedge", Firefox="firefox", Photoshop="photoshop", Illustrator="illustrator")
BROWSERS = ("Chrome","Edge","Firefox")
EDITORS = ("Photoshop","Illustrator")
DIRECTIONS = {"вниз":3, "вверх":1}


def parse_window(text):
    watch = re.fullmatch(r"(снимок|наблюдай) (\w+)[.!?]*", text, re.I)
    action = re.fullmatch(r"(\w+)[,:]? (.+)", text)
    name = watch[2] if watch else action[1] if action else text
    app = next((a for a in EXES if a.lower()==name.lower()), None)
    if watch:
        if not app:
            raise Clarify("Назовите одно поддерживаемое окно.")
        return app, ("watch", 12 if watch[1].lower()=="наблюдай" else 1)
    if app in BROWSERS + EDITORS:
        body = action[2].strip() if action else ""
        scroll = re.fullmatch(r"(?:прокрути )?(вниз|вверх)[.!?]*", body, re.I)
        layer = re.fullmatch(r"новый слой ([\w .-]{1,60})", body, re.I)
        if app in BROWSERS and scroll:
            return app, ("scroll", DIRECTIONS[scroll[1].lower()])
        if app in EDITORS and layer and layer[1].strip():
            return app, ("layer", layer[1].strip())
        if body.lower()=="статус":
            return app, ("status", None)
        raise Clarify("Примеры — Chrome вниз, Photoshop новый слой Свет.")
    return None


def bind(app, connected):
    import ctypes
    import win32gui as gui
    import win32process as process
    import psutil
    def pid(h):
        return process.GetWindowThreadProcessId(h)[1]
    def windows():
        found = []
        def visit(h, _):
            if gui.IsWindowVisible(h) and gui.GetWindowText(h) and not gui.GetWindow(h,4):
                try:
                    owner = psutil.Process(pid(h))
                    if owner.name().lower()==EXES[app]+".exe":
                        found.append((h,owner))
                except psutil.Error:
                    pass
            return True
        gui.EnumWindows(visit,None)
        return found
    matches = windows()
    if len(matches)!=1:
        raise Clarify("Оставьте ровно одно видимое окно выбранной программы.")
    h, owner = matches[0]
    popup=ctypes.windll.user32.GetLastActivePopup
    popup.restype=ctypes.c_void_p
    def guard():
        front = gui.GetForegroundWindow()
        if (not connected() or not owner.is_running() or not gui.IsWindow(h)
                or pid(h)!=owner.pid or not gui.IsWindowEnabled(h) or gui.IsIconic(h)
                or not gui.IsWindowVisible(h) or not front or pid(front)==owner.pid
                or popup(ctypes.c_void_p(h))!=h):
            raise Clarify("Окно активно, свёрнуто, занято или изменилось. Проверьте результат.")
    guard()
    return h,owner,guard


def capture(h,*,full=False):
    import ctypes
    import win32gui as gui
    import win32ui
    from PIL import Image
    _,_,w,height=gui.GetClientRect(h)
    if not (64<=w and 64<=height and w*height<=16000000):
        raise Clarify("Неподходящий размер окна.")
    dc=gui.GetDC(h)
    try:
        src=win32ui.CreateDCFromHandle(dc)
        mem=src.CreateCompatibleDC()
        bitmap=win32ui.CreateBitmap()
        try:
            bitmap.CreateCompatibleBitmap(src,w,height)
            old=mem.SelectObject(bitmap)
            try:
                if not ctypes.windll.user32.PrintWindow(ctypes.c_void_p(h),ctypes.c_void_p(mem.GetSafeHdc()),3):
                    raise Clarify("Окно не предоставляет изображение.")
            finally:
                mem.SelectObject(old)
            image=Image.frombytes("RGB",(w,height),bitmap.GetBitmapBits(True),"raw","BGRX")
        finally:
            mem.DeleteDC()
            # CreateDCFromHandle wraps the borrowed DC. Release it via ReleaseDC below.
            del src
            gui.DeleteObject(bitmap.GetHandle())
    finally:
        gui.ReleaseDC(h,dc)
    if not full:
        image.thumbnail((1280,800))
    if all(lo==hi for lo,hi in image.getextrema()):
        raise Clarify("Пустой кадр. Захват экрана не используется.")
    return image


def observe(app,h,count,guard,report,root):
    folder=root/(app+"-"+uuid.uuid4().hex[:12])
    previous=None
    for i in range(count):
        if i:
            time.sleep(1)
        guard()
        frame=capture(h)
        guard()
        pixels=frame.tobytes()
        changed=previous is not None and pixels!=previous
        previous=pixels
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/f"{i+1:02}.png"
        frame.save(path)
        report("running",f"Results/{folder.name}/{path.name} "+("· изменение" if changed else ""))
    return f"Кадров: {count}. Results/{folder.name}"


def browser(h,op,arg,guard):
    import comtypes.client as client
    ui=client.GetModule("UIAutomationCore.dll")
    api=client.CreateObject(ui.CUIAutomation,interface=ui.IUIAutomation)
    root=api.ElementFromHandle(h)
    docs=root.FindAll(4,api.CreatePropertyCondition(30003,50030))
    visible=[docs.GetElement(i) for i in range(docs.Length) if not docs.GetElement(i).CurrentIsOffscreen]
    if len(visible)!=1:
        raise Clarify("Не удалось однозначно определить страницу.")
    doc=visible[0]
    if op=="exact":
        from .native9 import exact_seek
        return exact_seek(doc,ui,arg,guard)
    pattern=doc.GetCurrentPattern(10004)
    if not pattern:
        raise Clarify("Страница не поддерживает прокрутку UI Automation.")
    scroll=pattern.QueryInterface(ui.IUIAutomationScrollPattern)
    before=scroll.CurrentVerticalScrollPercent
    if op=="status":
        return f"Прокрутка страницы: {before:.1f}%"
    from .speed355 import polls
    if op=="position":
        if type(arg) is not int or not 0<=arg<=100 or not scroll.CurrentVerticallyScrollable:
            raise Clarify("Позиция недоступна.")
        guard()
        scroll.SetScrollPercent(-1.0,float(arg))
        for wait in polls(.1,10):
            time.sleep(wait)
            guard()
            after=scroll.CurrentVerticalScrollPercent
            if after>=0 and abs(after-arg)<=1:
                return f"Проверена позиция страницы: {after:.1f}%"
        raise Clarify("Позиция не подтверждена.")
    if not scroll.CurrentVerticallyScrollable or (arg==3 and before>=100) or (arg==1 and before<=0):
        raise Clarify("Дальнейшая прокрутка недоступна.")
    guard()
    scroll.Scroll(2,arg)
    for wait in polls(.1,10):
        time.sleep(wait)
        guard()
        after=scroll.CurrentVerticalScrollPercent
        if after>=0 and (after-before)*(arg-2)>0:
            return f"Проверено: {before:.1f}% → {after:.1f}%"
    raise Clarify("Прокрутка не подтверждена. Проверьте страницу.")


def editor(app,server,op,arg,guard):
    if server.Documents.Count!=1:
        raise Clarify("Оставьте один открытый документ.")
    doc=server.ActiveDocument
    layers=doc.ArtLayers if app=="Photoshop" else doc.Layers
    count=layers.Count
    if op=="status":
        return f"Слоёв верхнего уровня: {count}"
    if op=="list":
        guard()
        return f"Слоёв: {count} · " + ", ".join(str(layers.Item(i).Name)[:60] for i in range(1,min(count,20)+1))
    if any(layers.Item(i).Name==arg for i in range(1,count+1)):
        raise Clarify("Такой слой уже существует.")
    if server.Documents.Count!=1 or server.ActiveDocument._oleobj_!=doc._oleobj_:
        raise Clarify("Документ изменился.")
    guard()
    layer=layers.Add()
    guard()
    layer.Name=arg
    guard()
    if layers.Count!=count+1 or layer.Name!=arg:
        raise Clarify("Проверьте созданный слой.")
    return "Проверено создание слоя. Документ не сохранён автоматически."


def run_window(app,command,guard_channel,report):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        h,owner,guard=bind(app,guard_channel)
        op,arg=command
        if op=="watch":
            return observe(app,h,arg,guard,report,Path(__file__).resolve().parents[2]/"Results")
        if app in BROWSERS and op in ("scroll","status","position"):
            result=browser(h,op,arg,guard)
        elif app in EDITORS and op in ("layer","status","list"):
            import psutil
            from win32com.client import GetActiveObject
            peers=[p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower()==EXES[app]+".exe"]
            if peers!=[owner.pid]:
                raise Clarify("Оставьте один экземпляр редактора.")
            result=editor(app,GetActiveObject(app+".Application"),op,arg,guard)
        else:
            raise Clarify("Нет фоновой операции.")
        guard()
        return result
    finally:
        pythoncom.CoUninitialize()
