"""Windows-only smoke test. No network, model, input injection or user window messages."""
import os
import sys
import uuid
from types import SimpleNamespace


def main():
    if sys.platform!="win32":
        raise SystemExit("Windows required.")
    import win32gui as gui
    import win32api
    import win32con as wc
    from freefall.gestures17 import Client,DOWN,MOVE,UP
    events=[]
    def handler(hwnd,msg,w,l):
        if msg in (DOWN,MOVE,UP) and recording:
            events.append((msg,(l & 65535,(l>>16)&65535)))
            return 0
        return gui.DefWindowProc(hwnd,msg,w,l)
    recording=False
    cls=gui.WNDCLASS()
    cls.hInstance=win32api.GetModuleHandle(None)
    cls.lpszClassName="FreefallCheck"+uuid.uuid4().hex
    cls.lpfnWndProc=handler
    gui.RegisterClass(cls)
    front=gui.GetForegroundWindow()
    cursor=win32api.GetCursorPos()
    def guard():
        if not front or front!=gui.GetForegroundWindow() or cursor!=win32api.GetCursorPos():
            raise RuntimeError("Cursor or focus changed during test. Retry without touching the mouse.")
    root=gui.CreateWindowEx(wc.WS_EX_NOACTIVATE|wc.WS_EX_TOOLWINDOW,cls.lpszClassName,
        "Freefall test",wc.WS_POPUP,40,40,320,220,0,0,cls.hInstance,None)
    try:
        gui.CreateWindow(cls.lpszClassName,"",wc.WS_VISIBLE|wc.WS_CHILD,10,10,290,190,root,0,cls.hInstance,None)
        gui.ShowWindow(root,wc.SW_SHOWNOACTIVATE)
        gui.UpdateWindow(root)
        guard()
        client=Client(SimpleNamespace(hwnd=root,pid=os.getpid()),guard)
        recording=True
        client.perform([(30,30)])
        if events!=[(DOWN,(20,20)),(UP,(20,20))]:
            raise RuntimeError("Click or child coordinates incorrect.")
        events.clear()
        client.perform([(50,50),(140,120)])
        if (len(events)<10 or events[0]!=(DOWN,(40,40)) or events[-1]!=(UP,(130,110))
                or not all(msg==MOVE for msg,_ in events[1:-1])):
            raise RuntimeError("Drag messages incorrect.")
        guard()
    finally:
        gui.DestroyWindow(root)
        gui.UnregisterClass(cls.lpszClassName,cls.hInstance)
    print("PASS - click and drag delivered to test control, cursor and focus unchanged.")


if __name__=="__main__":
    main()
