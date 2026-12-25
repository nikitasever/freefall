"""A click-through layered pointer per background worker. Coordinates are physical."""
import ctypes as c
from ctypes import wintypes as w
import threading
from functools import lru_cache
import time


number=0
COLORS=("#49dcff","#ffb33a","#76ef9a","#fb87cf","#bb9eff","#ff8766","#4fe6cc","#e5ec75")


def hotspot(action):
    return 44 if number else (34 if action=="target" else 7)


def sprite(size=32,action=""):
    from PIL import Image,ImageDraw
    from PIL import ImageFont
    im=Image.new("RGBA",(192,192))
    draw=ImageDraw.Draw(im)
    accent=COLORS[number%len(COLORS)]
    start=hotspot(action)
    if action=="activity":
        draw.ellipse((6,6,82,82),fill=(28,38,61,190),outline=accent,width=6)
    if action=="target":
        draw.ellipse((start-33,start-33,start+33,start+33),fill=(59,190,255,37),outline="white",width=9)
        draw.ellipse((start-32,start-32,start+32,start+32),outline=accent,width=5)
    if action in ("click","stroke"):
        r=28 if action=="click" else 14
        draw.ellipse((start-r,start-r,start+r,start+r),fill=(255,255,255,95),outline=accent,width=6)
    scale=1 if number else 1.55
    points=[(round(start+x*scale),round(start+y*scale)) for x,y in [(0,0),(66,28),(37,38),(26,69),(0,0)]]
    if action=="activity":points=[(44,23),(44,65),(44,44),(23,44),(65,44)]
    draw.polygon([(x+3,y+5) for x,y in points],fill=(0,12,42,110))
    draw.polygon(points,fill="#090e16")
    draw.line(points,fill="white",width=7,joint="curve")
    if number:
        draw.rounded_rectangle((63,112,189,175),radius=29,fill="#101620",outline=accent,width=4)
        font=ImageFont.load_default(size=min(36,175//len(str(number))))
        draw.text((126,143),str(number),fill=accent,font=font,anchor="mm")
    return im.resize((size,size),Image.Resampling.LANCZOS)


def glide(start,end,elapsed):
    """Cubic ease-out for the visual marker only. Never animate through other windows."""
    if start is None or sum((x-y)**2 for x,y in zip(start,end))>420**2:
        return end
    u=max(0,min(1,elapsed/.064))
    f=u*u*(3-2*u)
    return tuple(round(x+(y-x)*f) for x,y in zip(start,end))


@lru_cache(maxsize=12)
def pixels(size,action,worker_number):
    return sprite(size,action).convert("RGBa").tobytes("raw","BGRa")


def paint(hwnd,size,action=""):
    from struct import pack
    u,g=c.windll.user32,c.windll.gdi32
    bitmap=pixels(size,action,number)
    header=pack("<IiiHHIIiiII",40,size,-size,1,32,0,len(bitmap),0,0,0,0)
    bits=c.c_void_p()
    g.CreateDIBSection.restype=g.CreateCompatibleDC.restype=g.SelectObject.restype=c.c_void_p
    dc=c.c_void_p(g.CreateCompatibleDC(None))
    dib=c.c_void_p(g.CreateDIBSection(dc,header,0,c.byref(bits),None,0))
    if not bits or not dc or not dib:
        if dc:g.DeleteDC(dc)
        if dib:g.DeleteObject(dib)
        raise OSError("marker bitmap")
    old=c.c_void_p(g.SelectObject(dc,dib))
    try:
        c.memmove(bits,bitmap,len(bitmap))
        blend=c.c_uint32(0x01ff0000)
        if not u.UpdateLayeredWindow(w.HWND(hwnd),None,None,c.byref(w.SIZE(size,size)),
                 dc,c.byref(w.POINT()),0,c.byref(blend),2):
            raise OSError("marker draw")
    finally:
        g.SelectObject(dc,old)
        g.DeleteObject(dib)
        g.DeleteDC(dc)


class Pointer:
    def __init__(self):
        self.last=None
        self.action=""
        self.error=None
        self.ready=threading.Event()
        threading.Thread(target=self.worker,daemon=True).start()

    def worker(self):
        try:
            import win32gui as gui
            import win32con as wc
            u=c.windll.user32
            if hasattr(u,"SetThreadDpiAwarenessContext"):
                u.SetThreadDpiAwarenessContext(c.c_void_p(-4))
            # WS_EX_LAYERED | TRANSPARENT | NOACTIVATE | TOOLWINDOW
            hwnd=gui.CreateWindowEx(0x080800A0,"STATIC","",wc.WS_POPUP,0,0,32,32,0,0,0,None)
            self.hwnd=hwnd
            size=32
            paint(hwnd,size)
            self.ready.set()
            current=None
            painted=""
            position=None
            origin=None
            root=None
            while True:
                gui.PumpWaitingMessages()
                item=self.last
                now=time.monotonic()
                if item and now-item[0]<.36:
                    stamp,x,y,dpi,action,owner=item
                    if current!=item:
                        origin=position if current and owner==root else None
                        root=owner
                        width=max(24,min(168,round((62 if number else 32)*dpi/96)))
                        if width!=size or action!=painted:
                            paint(hwnd,width,action)
                            painted=action
                            size=width
                        current=item
                    point=(x,y) if action=="target" else glide(origin,(x,y),now-stamp)
                    if point!=position or origin is None:
                        offset=round(hotspot(action)*size/192)
                        gui.SetWindowPos(hwnd,-1,point[0]-offset,point[1]-offset,size,size,0x0050)
                        position=point
                        origin=origin or position
                elif current:
                    gui.ShowWindow(hwnd,0)
                    current=None
                time.sleep(.009 if current else .02)
        except Exception as exc:
            self.error=type(exc).__name__
        finally:
            self.ready.set()
            if "hwnd" in locals():
                gui.DestroyWindow(hwnd)

    def highlight(self,root,screen):
        if not self.error:
            self.point(root,screen,"target")
            from .speed355 import profile
            time.sleep(profile().highlight)

    def point(self,root,screen,action=None):
        u=c.windll.user32
        p=w.POINT(*screen)
        from . import _win32
        if not _win32._DPI_AWARE and hasattr(u,"LogicalToPhysicalPointForPerMonitorDPI"):
            u.LogicalToPhysicalPointForPerMonitorDPI(w.HWND(root),c.byref(p))
        dpi=u.GetDpiForWindow(w.HWND(root)) if hasattr(u,"GetDpiForWindow") else 96
        self.last=(time.monotonic(),p.x,p.y,dpi or 96,action or self.action,root)


_pointer=None


def get():
    global _pointer
    if _pointer is None:
        _pointer=Pointer()
        _pointer.ready.wait(.8)
    return _pointer
