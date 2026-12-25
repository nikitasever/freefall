"""Opt-in Windows desktop test. Only manipulate list boxes created by this test."""
import asyncio
import os
import sys
from unittest.mock import AsyncMock

import pytest

from freefall.act.window_grid import GridSpec, tile_windows
from freefall.config import Config
from freefall.server.session import Session


@pytest.mark.skipif(sys.platform != "win32" or os.getenv("FREEFALL_NATIVE_GRID") != "1",
                    reason="opens disposable test windows")
@pytest.mark.parametrize("cols,rows", [(2, 1), (2, 2), (3, 2), (4, 2)])
def test_native_grid(cols, rows):
    import win32gui as gui
    import win32con as wc
    import faulthandler
    faulthandler.dump_traceback_later(35, exit=True)
    handles, lists = [], []
    before = gui.GetForegroundWindow()
    focus = {before}
    style = wc.WS_OVERLAPPEDWINDOW
    try:
        for index in range(cols * rows):
            h = gui.CreateWindowEx(wc.WS_EX_NOACTIVATE, "STATIC", f"Freefall QA {index + 1}",
                                   style, 0, 0, 320, 220, 0, 0, 0, None)
            handles.append(h)
            box = gui.CreateWindowEx(0, "LISTBOX", "", wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_VSCROLL
                                     | wc.LBS_NOINTEGRALHEIGHT, 0, 0, 250, 170, h, 0, 0, None)
            lists.append(box)
            for i in range(260):
                gui.SendMessage(box, wc.LB_ADDSTRING, 0, f"Window {index + 1}   Row {i}")
            gui.ShowWindow(h, wc.SW_SHOWNOACTIVATE)
        result = tile_windows(GridSpec(cols, rows), hwnds=handles)
        assert result["ok"], result
        assert result["hwnds"] == handles
        async def run():
            s = Session(Config(provider="fake", decider="fake"))
            s.local = False
            s.mode, s.modes, s.consent = "drive", {"drive"}, True
            s.emit = AsyncMock()
            try:
                s.window_group.bind(result)
                assert (await s.start("Прокрути все окна вниз 3 раза"))["ok"]
                keys = list(s.window_group.jobs)
                cancelled = None
                while s.window_group.jobs:
                    gui.PumpWaitingMessages()
                    focus.add(gui.GetForegroundWindow())
                    if not cancelled and gui.SendMessage(lists[0], wc.LB_GETTOPINDEX, 0, 0) > 0:
                        cancelled = asyncio.create_task(s.start("Останови окно 1"))
                    await asyncio.sleep(.01)
                if cancelled:
                    assert (await cancelled)["ok"]
                return [(k not in s.stopped, s.tasks.notes(k)) for k in keys]
            finally:
                s.tasks.close()
        outcomes = asyncio.run(run())
        positions = [gui.SendMessage(h, wc.LB_GETTOPINDEX, 0, 0) for h in lists]
        print(result["grid"], positions, outcomes)
        assert not outcomes[0][0] and all(ok for ok, _ in outcomes[1:])
        assert 0 < positions[0] < min(positions[1:])
        assert not focus.intersection(handles), "a test window stole focus"
        # Other applications can switch while these windows are running.
        # Neither the top-level windows nor any child may acquire focus.
        focus.add(gui.GetForegroundWindow())
        assert not focus.intersection(handles + lists)
        print("external foreground changed:", len(focus) > 1)
    finally:
        faulthandler.cancel_dump_traceback_later()
        for h in handles:
            gui.DestroyWindow(h)
