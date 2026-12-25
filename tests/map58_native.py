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
    menu = g.CreateMenu()
    sub = g.CreatePopupMenu()
    g.AppendMenu(sub, c.MF_STRING, 101, "New")
    g.AppendMenu(menu, c.MF_POPUP, sub, "File")
    hwnd = g.CreateWindowEx(c.WS_EX_NOACTIVATE, "STATIC", "Map58 fixture", c.WS_OVERLAPPEDWINDOW,
                            70, 70, 440, 290, 0, menu, 0, None)
    button = g.CreateWindowEx(0, "BUTTON", "Create", c.WS_CHILD | c.WS_VISIBLE,
                              10, 10, 150, 36, hwnd, 102, 0, None)
    g.CreateWindowEx(0, "EDIT", "PrivateTest", c.WS_CHILD | c.WS_VISIBLE | c.ES_PASSWORD,
                     10, 60, 120, 25, hwnd, 103, 0, None)
    g.ShowWindow(hwnd, c.SW_SHOWNOACTIVATE)
    print(hwnd, flush=True)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        g.PumpWaitingMessages()
        if g.GetWindowText(button) != "Finish" and time.monotonic() > deadline - 27:
            g.SetWindowText(button, "Finish")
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
            reader = map58.Reader(Path(sys.executable).name, lambda: True)
            assert reader.win.h == hwnd and reader.win.proc.pid == process.pid
            print(map58.learn(reader, "python.exe", Path(folder), 5, lambda *args: print(*args)))
            text = next(Path(folder).glob("*.json")).read_text("utf8")
            data = json.loads(text)
            print(len(data["states"]), data["observations"])
            assert "PrivateTest" not in text and "File/New" in text
            assert "Create" in text and "Finish" in text and "Invoke" in text
            assert "File → New" in map58.locate(data, "New")
            assert "раньше" in map58.locate(data, "Create")
            assert "Finish — " in map58.learn(reader, "python.exe", Path(folder), 0, lambda *_: None, "Finish")
            assert data["observations"] and win32gui.GetForegroundWindow() != hwnd
        finally:
            process.terminate()
            process.wait()


if __name__ == "__main__":
    fixture() if len(sys.argv)>1 else check()
