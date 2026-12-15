"""Window enumeration on Windows (ctypes), used to crop capture to one app.

The brain's capture backend grabs a rectangle; these helpers find that
rectangle for a named app so `capture: "app"` sessions (Private mode) capture
only the target window instead of the whole display. The window's own rect is
not occlusion-aware: another window on top is still inside the rectangle.
"""
from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from ctypes import wintypes


@dataclass(frozen=True)
class Window:
    """One visible top-level window: pid, title and screen rectangle."""

    pid: int
    title: str
    left: int
    top: int
    right: int
    bottom: int
    hwnd: int | None = None

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


def _user32():
    return ctypes.WinDLL("user32", use_last_error=True)


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _exe_name(pid: int) -> str:
    """Base name of the image behind `pid` ('' when it cannot be queried)."""
    if pid <= 0:
        return ""
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return os.path.basename(buffer.value)
    finally:
        kernel32.CloseHandle(handle)


def list_windows() -> list[Window]:
    """Visible top-level windows, in enumeration (roughly z) order."""
    if sys.platform != "win32":
        return []
    user32 = _user32()
    found: list[Window] = []

    def collect(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        text = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, text, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        found.append(Window(int(pid.value), text.value, rect.left, rect.top, rect.right, rect.bottom,
                            int(hwnd)))
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(collect)
    user32.EnumWindows(callback, 0)
    return found


def _exe_stem(pid: int) -> str:
    return os.path.splitext(_exe_name(pid))[0].casefold()


def _exe_matches(pid: int, wanted: str) -> bool:
    return _exe_name(pid).casefold() == wanted or _exe_stem(pid) == wanted


def _matches(window: Window, wanted: str) -> bool:
    return wanted in window.title.casefold()


def window_for_app(app: str, pid: int | None = None) -> Window | None:
    """The largest visible window of `app`, matched by process name (with or
    without `.exe`) or by a substring of its title."""
    wanted = (app or "").strip().casefold()
    if not wanted:
        return None
    candidates = [w for w in list_windows() if w.width > 0 and w.height > 0]
    if pid is not None:
        owned = [w for w in candidates if w.pid == pid]
        if owned:
            return max(owned, key=lambda w: w.width * w.height)
    # Process name first: a title match can belong to another app ("Chrome"
    # inside a page title), which would crop the wrong window.
    exact = [w for w in candidates if _exe_matches(w.pid, wanted)]
    if exact:
        return max(exact, key=lambda w: w.width * w.height)
    matched = [w for w in candidates if _matches(w, wanted)]
    return max(matched, key=lambda w: w.width * w.height) if matched else None


def region_for(window: Window) -> dict:
    """An mss region (virtual-screen pixels, origin top-left of the desktop)."""
    return {
        "left": int(window.left),
        "top": int(window.top),
        "width": int(window.width),
        "height": int(window.height),
    }


def region_for_app(app: str, pid: int | None = None) -> dict | None:
    window = window_for_app(app, pid=pid)
    return region_for(window) if window is not None else None
