"""Local two-process Win32 test. Never sends messages to user-owned windows."""
import multiprocessing as mp
import time
import os
import sys
import uuid



def worker(index,barrier,results):
    from freefall import _win32,background28 as bg
    from freefall import marker27
    marker27.number=10001+index
    _win32.ensure_dpi_aware()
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
    moves=[]
    def guard():
        if cursor!=win32api.GetCursorPos():
            moves.append(True)
        if not front or front!=gui.GetForegroundWindow():
            raise RuntimeError("Foreground changed")
    root=gui.CreateWindowEx(wc.WS_EX_NOACTIVATE|wc.WS_EX_TOOLWINDOW,cls.lpszClassName,
        "Canvas "+cls.lpszClassName,wc.WS_POPUP,40+index*340,40,320,220,0,0,cls.hInstance,None)
    try:
        gui.ShowWindow(root,wc.SW_SHOWNOACTIVATE)
        gui.UpdateWindow(root)
        from freefall import editor24,desktop10
        barrier.wait(15)
        target,_=editor24.select('в окне «Canvas '+cls.lpszClassName+'» нажми 20 40',None,desktop10.catalog())
        if target.hwnd!=root or target.pid!=os.getpid():
            raise RuntimeError("Title selected wrong target")
        from freefall import layout26
        areas=layout26.screens()
        monitor=2 if index and len(areas)>1 else 1
        l,t,r,b=areas[monitor-1]
        box=(r-350 if index else l+20,t+24,330,240)
        layout26.apply([(target,"",None,None)],areas,[box])
        child=gui.CreateWindowEx(0,"EDIT","",wc.WS_VISIBLE|wc.WS_CHILD,8,180,240,26,root,0,cls.hInstance,None)
        from freefall.autonomy29 import region
        statuses=[]
        def progress(status,message):
            statuses.append(status)
            if status=="paused":
                gui.EnableWindow(root,True)
        bound=desktop10.check_target(target,lambda:True,independent=True,report=progress)
        # Simulate the owner's disabled state during a modal dialog.
        gui.EnableWindow(root,False)
        bound()
        if statuses!=["paused","running"] or bound.revision!=1:
            raise RuntimeError("Disabled-window recovery failed")
        guard()
        def checked():
            guard()
            bound()
        guard()
        client=Client(target,checked)
        if region(client,[24,24,280,145])!=root:
            raise RuntimeError("Canvas region detection failed")
        from freefall import continuity31 as c
        from dataclasses import asdict
        import tempfile
        from pathlib import Path
        from PIL import Image
        from freefall.voice_auto import Clarify
        with tempfile.TemporaryDirectory() as testdir:
            c.BASE=Path(testdir)
            spec=dict(target=asdict(target),token31=uuid.uuid4().hex)
            image=Image.new("RGB",(256,121),"white")
            area=(24,24,280,145)
            c.checkpoint(spec,area,[[(30,40),(60,70)]],0,image,Path("paint-"+"a"*32+".png"),0)
            if c.resume(spec,area,image)["index"]!=0:
                raise RuntimeError("DPAPI checkpoint did not round-trip")
            image.putpixel((10,20),(0,0,0))
            try:
                c.resume(spec,area,image)
            except Clarify:
                pass
            else:
                raise RuntimeError("Modified canvas was accepted")
        pointer=client.pointer
        if not pointer.ready.wait(3) or pointer.error:
            raise RuntimeError("Marker not available: "+str(pointer.error))
        styles=gui.GetWindowLong(pointer.hwnd,wc.GWL_EXSTYLE)
        if styles & 0x080800A0 != 0x080800A0:
            raise RuntimeError("Unexpected pointer styles")
        pointer.point(root,gui.ClientToScreen(root,(32,35)))
        time.sleep(.09)
        if not gui.IsWindowVisible(pointer.hwnd):
            raise RuntimeError("Marker not visible")
        guard()
        barrier.wait(15)
        guard()
        time.sleep(.25)
        events.clear()
        start=time.perf_counter()
        edit=bg.Edit(child,target,checked)
        text="Проверка "+str(index)
        edit.SetValue(text)
        if edit.CurrentValue!=text:
            raise RuntimeError("Background text failed")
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
        results.put((index,start,time.perf_counter(),monitor,client.dpi,bool(moves)))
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
    for row in sorted(rows):
        print(f"Monitor {row[3]}, DPI {row[4]}, user cursor movement seen: {row[5]}")
    if not any(r[5] for r in rows):
        print("No pointer movement detected. Repeat with mouse movement outside the test windows.")
    if len(set(r[4] for r in rows))==1:
        print("Different DPI values not tested.")
    print(f"PASS - DPAPI and changed canvas, overlapping operations {overlap*1000:.0f} ms, Unicode text, two markers, disabled-window recovery, foreground unchanged at checks.")
