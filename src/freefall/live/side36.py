"""Keep Paint as the mouse target while showing a browser alongside it."""
import time


def foreground():
    import win32gui as g
    h=g.GetForegroundWindow()
    return g.GetAncestor(h,2) if h else 0


def layout(hwnd):
    import win32api as api
    a,b,r,d=api.GetMonitorInfo(api.MonitorFromWindow(hwnd,2))["Work"]
    if r-a<1440 or d-b<740:
        return None
    return a,b,a+int((r-a)*.59),r,d


def prepare(hwnd):
    import win32gui as g
    bounds=layout(hwnd)
    if not bounds or foreground()!=hwnd:
        return False
    a,b,m,r,d=bounds
    if g.GetWindowPlacement(hwnd)[1]==3:
        g.ShowWindow(hwnd,9)
    if foreground()!=hwnd:
        return False
    g.SetWindowPos(hwnd,0,a,b,m-a,d-b,0x14)
    return True


def refocus(hwnd,browser):
    import win32gui as g, win32api, win32process
    import ctypes
    if foreground()!=browser:
        return
    user=ctypes.windll.user32
    tid=win32api.GetCurrentThreadId()
    other=win32process.GetWindowThreadProcessId(browser)[0]
    if user.AttachThreadInput(tid,other,True):
        try:
            if foreground()==browser:
                user.SetForegroundWindow(hwnd)
        finally:
            user.AttachThreadInput(tid,other,False)


def show(hwnd,site,valid,tabs=None):
    import win32gui as g
    from ..act import uia
    from ..capture.windows import list_windows
    from .intent36 import browser_tabs,tab_title
    bounds=layout(hwnd)
    if not bounds:
        return False
    a,b,m,r,d=bounds
    def safe():
        return valid() and foreground()==hwnd and g.GetWindowRect(hwnd)[2]<=m+8
    def restore(h):
        if valid() and foreground()==h:
            refocus(hwnd,h)
            time.sleep(.06)
    for h,_,_ in (browser_tabs(site) if tabs is None else tabs):
        if not safe():
            return False
        if g.IsIconic(h) or g.GetWindowPlacement(h)[1]==3:
            g.ShowWindow(h,4)
            restore(h)
        if not safe():
            return False
        g.SetWindowPos(h,hwnd,m,b,r-m,d-b,0x10)
        time.sleep(.15)
        w=next((w for w in list_windows() if w.hwnd==h),None)
        if not w or not safe():
            return False
        nodes=uia.window_nodes(w,keep=True,tabs_only=True)
        try:
            tab=next((n for n in nodes if n.enabled and n.ptr and tab_title(n.name,site)),None)
            if not tab or not safe():
                return False
            # UIA SelectionItem.Select activates a tab without moving the system pointer.
            pattern=uia._pattern(tab.ptr,10010,uia._guid("a8efa66a-0fda-421a-9194-38021f3578ea"))
            if not pattern:
                return False
            try:
                if uia._call(pattern,3,uia._HRESULT,[],[])<0:
                    return False
            finally:
                uia._release(pattern)
        finally:
            for n in nodes:
                if n.ptr:
                    uia._release(n.ptr)
        restore(h)
        for _ in range(12):
            time.sleep(.03)
            restore(h)
            if not safe():
                return False
            if ((tab_title(g.GetWindowText(h).split(" - Microsoft Edge")[0].split(" и ещё ")[0].split(" и еще ")[0],site) or site.casefold() in g.GetWindowText(h).casefold()) and
                    g.GetAncestor(g.WindowFromPoint(((m+r)//2,(b+d)//2)),2)==h):
                return True

        return False
    return False
