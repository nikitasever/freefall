"""Focus-neutral routing for a previously confirmed, process-bound window."""
import ctypes as c
from ctypes import wintypes as w
import re
import time
from .voice_auto import Clarify


def wait_idle(busy,valid,report,seconds=25,clock=time.monotonic,sleep=time.sleep):
    """Wait only before a side effect. Never hold a simulated button while waiting."""
    end=clock()+seconds
    valid()
    if not busy():
        return False
    report("paused","Пользователь работает в этом окне. Жду освобождения.")
    while clock()<end:
        sleep(.1)
        valid()
        if not busy():
            sleep(.12)
            valid()
            if not busy():
                report("running","Перепроверяю окно.")
                return True
    raise Clarify("Окно занято. Остановил только эту задачу.")


def root_owner(hwnd):
    fn=c.windll.user32.GetAncestor
    fn.restype=w.HWND
    return fn(w.HWND(hwnd),3) or hwnd


def conflict(gui,root,point,moved,buttons,modifiers):
    if modifiers:
        return True
    if not (moved or buttons):
        return False
    hit=gui.WindowFromPoint(point)
    return bool(hit and (hit==root or gui.IsChild(root,hit) or root_owner(hit)==root_owner(root)))


def local_message_point(hwnd,screen,origin,convert):
    """Difference of transformed screen points also works on negative-origin monitors."""
    x,y=convert(hwnd,screen)
    a,b=convert(hwnd,origin)
    if not (-32768<=x-a<=32767 and -32768<=y-b<=32767):
        raise Clarify("Координата сообщения вне диапазона Windows.")
    return x-a,y-b


def logical(hwnd,point):
    p=w.POINT(*point)
    fn=c.windll.user32.PhysicalToLogicalPointForPerMonitorDPI
    if not fn(w.HWND(hwnd),c.byref(p)):
        raise Clarify("Не удалось проверить масштаб окна.")
    return p.x,p.y


def tab_route(goal,rows,ui,guard,report):
    from . import desktop10,steps12,gestures17
    match=re.fullmatch(r"(?:нажми|кликни|щёлкни|щелкни) (?:на )?вкладку [«\"]?([^»\"]+)[»\"]?",goal.rstrip(".!?"),re.I)
    if not match:
        return None
    gestures17.parse(goal)
    candidates=[r for r in rows if r.kind==50019 and desktop10.norm(r.label)==desktop10.norm(match[1])]
    if not candidates:
        return None
    if len(candidates)!=1:
        raise Clarify("Найдено несколько одноимённых вкладок.")
    guard()
    try:
        pattern=candidates[0].obj.GetCurrentPattern(10010)
    except Exception as exc:
        if not isinstance(exc,OSError) and type(exc).__name__!="COMError":
            raise
        guard()
        report("running","Вкладка недоступна через UI Automation. Проверяю визуальный маршрут.")
        return None
    if not pattern:
        return None
    report("running","Вкладка · UI Automation без снимка экрана")
    point=getattr(report,"point42",None)
    if point:point.before()
    return steps12.navigate(candidates[0],ui,"tab",guard)


class Edit:
    """Unicode Win32 EDIT only. No fallback after an attempted write."""
    def __init__(self,hwnd,target,guard):
        self.hwnd,self.target,self.guard=hwnd,target,guard
        self.send=c.WinDLL("user32",use_last_error=True).SendMessageTimeoutW
        self.send.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM,w.UINT,w.UINT,c.POINTER(c.c_size_t)]
        self.send.restype=c.c_ssize_t

    def validate(self):
        import win32gui as gui,win32process
        self.guard()
        h=self.hwnd
        if not (gui.IsWindow(h) and gui.IsChild(self.target.hwnd,h) and gui.IsWindowVisible(h)
                and gui.IsWindowEnabled(h) and win32process.GetWindowThreadProcessId(h)[1]==self.target.pid
                and gui.GetClassName(h).casefold()=="edit" and c.windll.user32.IsWindowUnicode(w.HWND(h))
                and not (gui.GetWindowLong(h,-16)&(0x20|0x800))):
            raise Clarify("Поле недоступно, защищено или изменилось.")

    def message(self,msg,n=0,buf=None):
        self.validate()
        out=c.c_size_t()
        if not self.send(self.hwnd,msg,n,c.addressof(buf) if buf is not None else 0,
                         0x23,750,c.byref(out)):
            raise Clarify("Поле не ответило. Автоповтор отключён.")
        return out.value

    @property
    def CurrentIsReadOnly(self):
        self.validate()
        return False

    @property
    def CurrentValue(self):
        if self.message(0x000e)>4096:
            raise Clarify("Поле не пустое.")
        buf=c.create_unicode_buffer(4098)
        self.message(0x000d,len(buf),buf)
        return buf.value

    def SetValue(self,value):
        if self.CurrentValue or not value or "\x00" in value or len(value)>1000:
            raise Clarify("Запись разрешена только в пустое поле.")
        buf=c.create_unicode_buffer(value,len(value.encode("utf-16-le"))//2+1)
        if not self.message(0x000c,0,buf):
            raise Clarify("Поле не подтвердило запись. Повтора не будет.")


def select_edit(obj,ui,guard):
    from .desktop10 import pattern
    target=getattr(guard,"target",None)
    hwnd=getattr(obj,"CurrentNativeWindowHandle",0) if target else 0
    if hwnd:
        import win32gui as gui
        if gui.GetClassName(hwnd).casefold()=="edit":
            edit=Edit(hwnd,target,guard)
            edit.validate()
            return edit,"Win32 EDIT"
    return pattern(obj,10002,ui.IUIAutomationValuePattern),"UI Automation"
