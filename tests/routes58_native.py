"""Run with the bundled runtime. Only a disposable child window is observed."""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def fixture():
    import win32gui as g
    import win32con as c
    import ctypes as ct
    import struct
    ct.windll.comctl32.InitCommonControls()
    hwnd = g.CreateWindowEx(c.WS_EX_NOACTIVATE, "STATIC", "Routes58 fixture", c.WS_OVERLAPPEDWINDOW,
                            70, 70, 440, 290, 0, 0, 0, None)
    tab = g.CreateWindowEx(0, "SysTabControl32", "", c.WS_CHILD | c.WS_VISIBLE,
                           8, 8, 380, 160, hwnd, 101, 0, None)
    for i,name in enumerate(["Home","Design","Preview"]):
        buf = ct.create_unicode_buffer(name)
        item = struct.pack("@IIIPiiP", 1,0,0,ct.addressof(buf),80,0,0)
        assert g.SendMessage(tab, 0x133E, i, item) == i
    button = g.CreateWindowEx(0, "BUTTON", "Home", c.WS_CHILD | c.WS_VISIBLE,
                              10, 175, 150, 36, hwnd, 102, 0, None)
    g.ShowWindow(hwnd, c.SW_SHOWNOACTIVATE)
    print(hwnd, flush=True)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        g.PumpWaitingMessages()
        current = ["Home","Design","Preview"][g.SendMessage(tab,0x130B,0,0)]
        if g.GetWindowText(button) != current:
            g.SetWindowText(button,current)
        time.sleep(.01)
    g.DestroyWindow(hwnd)


def check():
    from freefall import map58
    from freefall._win32 import ensure_dpi_aware
    import win32gui
    ensure_dpi_aware()
    with tempfile.TemporaryDirectory() as folder:
        process = subprocess.Popen([sys.executable, "-B", "-I", __file__, "fixture"],
                                   stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            hwnd = int(process.stdout.readline())
            focus = win32gui.GetForegroundWindow()
            def ask(command):
                spec = map58.parse(command)["map58"]
                result = map58.run(**spec, root=Path(folder), alive=lambda:True, report=lambda *args:print(*args))
                print(result)
                assert win32gui.GetForegroundWindow() == focus
                return result
            reader = map58.Reader("python.exe", lambda:True)
            assert reader.win.h == hwnd and reader.win.proc.pid == process.pid
            ask("исследуй разделы python.exe, подтверждаю")
            assert "home → design → preview" in ask("маршрут к разделу «Preview» в python.exe")
            assert "preview" in ask("перейди в раздел «Preview» в python.exe, подтверждаю")
            button = win32gui.GetDlgItem(hwnd,102)
            assert win32gui.GetWindowText(button) == "Preview"
        finally:
            process.terminate()
            process.wait()


if __name__ == "__main__":
    fixture() if len(sys.argv)>1 else check()
