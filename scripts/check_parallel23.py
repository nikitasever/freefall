"""Local two-process Win32 test. Never sends messages to user-owned windows."""
import multiprocessing as mp
import time
import os
import sys
import uuid
from types import SimpleNamespace


def worker(index,barrier,results):
    import win32gui as gui
    import win32api
    import win32con as wc
    from freefall.gestures17 import Client,DOWN,MOVE,UP
    events=[]
    def handler(hwnd,msg,w,l):
        if msg in (DOWN,MOVE,UP):
            events.append((msg,(l & 65535,(l>>16)&65535)))
            return 0
        return gui.DefWindowProc(hwnd,msg,w,l)
    cls=gui.WNDCLASS()
    cls.hInstance=win32api.GetModuleHandle(None)
    cls.lpszClassName="Freefall23"+uuid.uuid4().hex
    cls.lpfnWndProc=handler
    gui.RegisterClass(cls)
    front=gui.GetForegroundWindow()
    cursor=win32api.GetCursorPos()
    def guard():
        if not front or front!=gui.GetForegroundWindow() or cursor!=win32api.GetCursorPos():
            raise RuntimeError("Cursor or focus changed")
    root=gui.CreateWindowEx(wc.WS_EX_NOACTIVATE|wc.WS_EX_TOOLWINDOW,cls.lpszClassName,
        "Freefall test",wc.WS_POPUP,40+index*340,40,320,220,0,0,cls.hInstance,None)
    try:
        gui.ShowWindow(root,wc.SW_SHOWNOACTIVATE)
        gui.UpdateWindow(root)
        client=Client(SimpleNamespace(hwnd=root,pid=os.getpid()),guard)
        barrier.wait(15)
        guard()
        events.clear()
        start=time.perf_counter()
        if index==0:
            points=[(20+i*3,40+i) for i in range(75)]
            client.perform(points,stroke=True)
            expected=[(DOWN,points[0]),*((MOVE,p) for p in points[1:]),(UP,points[-1])]
            if events!=expected:
                raise RuntimeError("Stroke delivery failed")
        else:
            client.perform([(20,40)])
            client.perform([(30,50),(210,110)])
            if events[:3]!=[(DOWN,(20,40)),(UP,(20,40)),(DOWN,(30,50))] or events[-1]!=(UP,(210,110)):
                raise RuntimeError("Click or drag delivery failed")
        guard()
        results.put((index,start,time.perf_counter()))
    finally:
        gui.DestroyWindow(root)
        gui.UnregisterClass(cls.lpszClassName,cls.hInstance)


if __name__=="__main__":
    if sys.platform!="win32":
        raise SystemExit("Windows required")
    barrier=mp.Barrier(2)
    result=mp.Queue()
    children=[mp.Process(target=worker,args=(i,barrier,result)) for i in range(2)]
    for child in children:
        child.start()
    for child in children:
        child.join(20)
        if child.is_alive():
            child.terminate()
            child.join()
    if any(c.exitcode for c in children):
        raise SystemExit("FAIL: check the errors above.")
    rows=[result.get(timeout=2) for _ in children]
    overlap=min(r[2] for r in rows)-max(r[1] for r in rows)
    if overlap<=0:
        raise SystemExit("FAIL: no overlap")
    print(f"PASS - two test windows, {overlap*1000:.0f} ms overlap, focus and pointer stable at checks.")
