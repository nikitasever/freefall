"""Exercise the actual layout API only on seven temporary Win32 controls."""
import os
import win32gui as gui
import win32con as wc
from freefall import _win32,desktop10,workspace27,layout26


def check():
    _win32.ensure_dpi_aware()
    foreground=gui.GetForegroundWindow()
    cursor=gui.GetCursorPos()
    handles=[]
    try:
        for i in range(7):
            h=gui.CreateWindowEx(wc.WS_EX_NOACTIVATE | wc.WS_EX_TOOLWINDOW,
                "STATIC",f"Tile36 {i}",wc.WS_POPUP,40+i*8,50,100,100,0,0,0,None)
            handles.append(h)
            gui.ShowWindow(h,wc.SW_SHOWNOACTIVATE)
        targets={t.hwnd:t for t in desktop10.catalog() if t.pid==os.getpid()}
        rows=[(targets[h],"",None,None) for h in handles]
        original=[workspace27.rect(r[0]) for r in rows]
        areas=layout26.screens()
        x,y,_,_=areas[0]
        area=(x+10,y+20,x+651,y+383)
        for count in (3,7):
            positions=workspace27.tiles(area,count,"как в skydive")
            layout26.apply(rows[:count],areas,positions)
            assert [workspace27.rect(r[0]) for r in rows[:count]]==positions
            assert foreground==gui.GetForegroundWindow()
        layout26.apply(rows,areas,original)
        assert [workspace27.rect(r[0]) for r in rows]==original
        assert foreground==gui.GetForegroundWindow()
        print("PASS 3 + 7 Win32 windows, restore, focus unchanged, pointer unchanged:",cursor==gui.GetCursorPos())
    finally:
        for h in handles:
            gui.DestroyWindow(h)


if __name__=="__main__":
    check()
