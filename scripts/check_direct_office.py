"""Windows-only manual test. Sample focus and cursor, never listen for keystrokes."""
import argparse
import asyncio
import ctypes
from ctypes import wintypes
import sys
import time

from direct_worker import DirectPool


class GuiInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD),
                *[(n, wintypes.HWND) for n in ("active","focus","capture","menu","move","caret")],
                ("rect", wintypes.RECT)]


def sample():
    import win32gui
    info = GuiInfo()
    info.size = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetGUIThreadInfo(0, ctypes.byref(info)):
        raise RuntimeError("Cannot sample current GUI focus")
    return win32gui.GetForegroundWindow(), info.focus, win32gui.GetCursorPos()


async def check(write):
    print("Leave a non-Office window in front. Keep the mouse still. Starting in 5 s.")
    await asyncio.sleep(5)
    results = {}
    def event(kind, **ev):
        print(ev["app"], ev["state"], ev["message"], flush=True)
        results[ev["app"]] = ev["state"]
    pool = DirectPool(notify=event)
    before = sample()
    changed = set()
    commands = ("Word: Freefall test; Excel B2: 42; PowerPoint 1: Freefall test" if write else
                "Word status; Excel status; PowerPoint status")
    start = time.monotonic()
    pool.submit(commands)
    try:
        while pool.active or time.monotonic() - start < 2:
            changed.update(name for name, old, current in zip(("window","focus","cursor"),before,sample())
                           if old != current)
            await asyncio.sleep(.01)
    finally:
        await pool.close()
    print("Changed:", ", ".join(sorted(changed)) or "none observed")
    return 0 if not changed and len(results)==3 and set(results.values())=={"done"} else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-to-test-documents", action="store_true",
                        help="Modify all three open test documents. Use only disposable copies.")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Requires Windows and desktop Word, Excel and PowerPoint")
    sys.exit(asyncio.run(check(args.write_to_test_documents)))
