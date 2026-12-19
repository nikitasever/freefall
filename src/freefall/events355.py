"""Optional per-process Windows accessibility notifications for idle watch sessions."""
import asyncio
import threading
import sys
from .speed355 import profile,PROFILES


class Changes:
    def __init__(self,hwnd,pid):
        self.hwnd,self.pid=hwnd,pid
        self.stop=threading.Event()
        self.pending=threading.Event()
        self.event=asyncio.Event()
        self.loop=asyncio.get_running_loop()
        self.thread=None

    def signal(self):
        if not self.pending.is_set() and not self.stop.is_set():
            self.pending.set()
            self.loop.call_soon_threadsafe(self.event.set)

    async def wait(self,delay):
        try:
            await asyncio.wait_for(self.event.wait(),delay)
        except TimeoutError:
            pass
        self.event.clear()
        self.pending.clear()

    def worker(self):
        import ctypes as c
        from ctypes import wintypes as w
        import win32gui
        user=c.windll.user32
        proto=c.WINFUNCTYPE(None,w.HANDLE,w.DWORD,w.HWND,w.LONG,w.LONG,w.DWORD,w.DWORD)
        @proto
        def changed(hook,event,hwnd,obj,child,tid,tick):
            if hwnd and (hwnd==self.hwnd or user.IsChild(w.HWND(self.hwnd),w.HWND(hwnd))):
                self.signal()
        register=user.SetWinEventHook
        register.argtypes=[w.DWORD,w.DWORD,w.HMODULE,proto,w.DWORD,w.DWORD,w.DWORD]
        register.restype=w.HANDLE
        # EVENT_OBJECT_SHOW ... EVENT_OBJECT_VALUECHANGE, out of context.
        handle=register(0x8002,0x800E,None,changed,self.pid,0,2)
        if handle:
            try:
                while not self.stop.wait(.024):
                    win32gui.PumpWaitingMessages()
            finally:
                user.UnhookWinEvent(w.HANDLE(handle))

    def __enter__(self):
        if self.pid and self.hwnd and sys.platform=="win32" and profile() is PROFILES["turbo"]:
            self.thread=threading.Thread(target=self.worker,daemon=True)
            self.thread.start()
            return self

    def __exit__(self,*args):
        self.stop.set()
        if self.thread:
            self.thread.join(.2)
