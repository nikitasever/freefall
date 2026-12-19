import ast
import inspect
import sys
from types import SimpleNamespace as NS
import pytest
from PIL import Image
from freefall import background28 as bg,desktop10 as desk,gestures17 as g
from freefall.voice_auto import Clarify


def test_foreground_switch(monkeypatch):
    state=NS(front=19,title="Art")
    t=desk.Target(11,10,1,"krita",state.title)
    monkeypatch.setitem(sys.modules,"win32gui",NS(GetForegroundWindow=lambda:state.front,
        IsWindow=lambda h:True, IsWindowVisible=lambda h:True, IsIconic=lambda h:False,
        IsWindowEnabled=lambda h:True, GetWindowText=lambda h:state.title))
    monkeypatch.setitem(sys.modules,"win32process",NS(GetWindowThreadProcessId=lambda h:(1,10)))
    monkeypatch.setitem(sys.modules,"psutil",NS(Process=lambda pid:NS(create_time=lambda:1)))
    monkeypatch.setattr(desk.ctypes,"windll",NS(user32=NS(GetLastActivePopup=lambda h:h.value)),raising=False)
    monkeypatch.setattr(bg,"root_owner",lambda h:h)
    guard=desk.check_target(t,lambda:True,independent=True)
    state.front=22
    guard()
    state.front=11
    guard.held=True
    with pytest.raises(g.Busy):
        guard()
    state.front=21
    state.title="Other"
    with pytest.raises(Clarify):
        guard()


def test_revalidate():
    now=[0]
    reports=[]
    def advance(t):
        now[0]+=t
    assert bg.wait_idle(lambda:now[0]<.3,lambda:None,lambda s,m:reports.append(s),1,lambda:now[0],advance)
    assert reports==["paused","running"]
    with pytest.raises(Clarify):
        bg.wait_idle(lambda:True,lambda:None,lambda *a:None,.3,lambda:now[0],advance)


def test_user_mouse_elsewhere(monkeypatch):
    gui=NS(WindowFromPoint=lambda p:p[0],IsChild=lambda root,h:h==4)
    monkeypatch.setattr(bg,"root_owner",lambda h:1 if h==3 else h)
    for window in (1,3,4):
        assert bg.conflict(gui,1,(window,0),True,False,False)
        assert bg.conflict(gui,1,(window,0),False,True,False)
    assert not bg.conflict(gui,1,(2,0),True,True,False)
    assert bg.conflict(gui,1,(2,0),False,False,True)


@pytest.mark.parametrize("scale",[1,1.25,1.5,2])
def test_mixed_dpi(scale):
    def convert(h,point):
        assert h==4
        return tuple(round(p/scale) for p in point)
    assert bg.local_message_point(4,(-1800,-120),(-1920,-240),convert)==(round(120/scale),)*2


def test_no_input():
    forbidden={"SetForegroundWindow","ShowWindow","SetFocus","SetCursorPos","SendInput",
               "keybd_event","mouse_event","Activate","Invoke","SendKeys","PostMessage",
               "SetClipboardData","SwitchDesktop","AttachThreadInput"}
    for m in (bg,desk,g):
        assert not {n.attr for n in ast.walk(ast.parse(inspect.getsource(m))) if isinstance(n,ast.Attribute)}&forbidden


def test_native_empty_only():
    edit=object.__new__(bg.Edit)
    writes=[]
    def message(id,n=0,buf=None):
        if id==12:
            writes.append(buf.value)
        elif id==13:
            buf.value=writes[-1] if writes else ""
        return 1
    edit.message=message
    edit.SetValue("Москва")
    assert edit.CurrentValue=="Москва"
    with pytest.raises(Clarify):
        edit.SetValue("Другой текст")
    assert writes==["Москва"]


def test_route(monkeypatch):
    class Native:
        def __init__(self,*args):pass
        def validate(self):pass
    monkeypatch.setattr(bg,"Edit",Native)
    monkeypatch.setitem(sys.modules,"win32gui",NS(GetClassName=lambda h:"Edit"))
    guard=NS(target=NS(hwnd=10,pid=44))
    assert bg.select_edit(NS(CurrentNativeWindowHandle=51),None,guard)[1]=="Win32 EDIT"
    pattern=NS(QueryInterface=lambda i:"field")
    assert bg.select_edit(NS(CurrentNativeWindowHandle=0,GetCurrentPattern=lambda i:pattern),
                          NS(IUIAutomationValuePattern=None),guard)==("field","UI Automation")


def test_tab_or_vision():
    goal="нажми вкладку Слои"
    assert bg.tab_route(goal,[],None,lambda:None,lambda *a:None) is None
    pattern=NS(CurrentIsSelected=False)
    pattern.Select=lambda:setattr(pattern,"CurrentIsSelected",True)
    obj=NS(CurrentIsPassword=False,CurrentIsOffscreen=False,CurrentIsEnabled=True,CurrentControlType=50019,
           CurrentName="Слои",GetCurrentPattern=lambda n:NS(QueryInterface=lambda i:pattern))
    row=desk.Control(50019,"Слои",obj)
    with pytest.raises(Clarify):
        bg.tab_route(goal,[row,row],None,lambda:None,lambda *a:None)
    assert bg.tab_route(goal,[row],NS(IUIAutomationSelectionItemPattern=None),lambda:None,lambda *a:None)
    assert pattern.CurrentIsSelected


@pytest.mark.parametrize("index,changed,ok",[(-1,False,True),(-1,True,False),(0,False,False),(2,True,False)])
def test_resume_before_down_only(index,changed,ok):
    calls=[]
    def perform(points):
        calls.append(points)
        if len(calls)==1:
            raise g.Busy("pause")
    client=NS(last_index=index,perform=perform,check=lambda:None)
    first=Image.new("RGB",(5,5),"red")
    def run():
        g.confirmed_gesture(client,[(1,1)],first,lambda:Image.new("RGB",(5,5),"green") if changed else first)
    if ok:
        run()
    else:
        with pytest.raises(Clarify):
            run()
    assert len(calls)==1+ok
