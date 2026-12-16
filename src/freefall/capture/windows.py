"""Window enumeration on Windows (ctypes), used to crop capture to one app.

The brain's capture backend grabs a rectangle; these helpers find that
rectangle for a named app so `capture: "app"` sessions (Private mode) capture
only the target window instead of the whole display. The window's own rect is
not occlusion-aware: another window on top is still inside the rectangle, so
[`occluders_for`] reports what has to be masked out of the crop.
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
    minimized: bool = False
    cloaked: bool = False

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
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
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
    hwnd_t = wintypes.HWND
    user32.IsWindowVisible.argtypes = [hwnd_t]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [hwnd_t]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [hwnd_t, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [hwnd_t]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [hwnd_t, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [hwnd_t, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, hwnd_t, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    dwmapi.DwmGetWindowAttribute.argtypes = [
        hwnd_t,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    found: list[Window] = []

    def collect(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        rect = wintypes.RECT()
        # DWM bounds exclude invisible resize borders; fall back for windows
        # without an extended frame.
        hr = dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
        if hr != 0 and not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        text = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, text, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        cloaked = wintypes.DWORD()
        cloaked_hr = dwmapi.DwmGetWindowAttribute(
            hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        found.append(
            Window(
                int(pid.value),
                text.value,
                rect.left,
                rect.top,
                rect.right,
                rect.bottom,
                int(hwnd),
                minimized=bool(user32.IsIconic(hwnd)),
                cloaked=cloaked_hr == 0 and cloaked.value != 0,
            )
        )
        return True

    callback = enum_proc(collect)
    if not user32.EnumWindows(callback, 0):
        raise OSError(ctypes.get_last_error(), "EnumWindows failed")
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
    candidates = [
        w for w in list_windows()
        if w.width > 0 and w.height > 0 and not w.minimized and not w.cloaked
    ]
    if pid is not None:
        owned = [w for w in candidates if w.pid == pid]
        return max(owned, key=lambda w: w.width * w.height) if owned else None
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


def _same_window(a: Window, b: Window) -> bool:
    """Whether two enumerations describe the same window.

    A handle is the strongest identity, but it is optional and a window is
    routinely looked up in one enumeration and matched in the next, so fall
    back to the process instance and the rectangle."""
    if a.hwnd is not None and b.hwnd is not None:
        return a.hwnd == b.hwnd
    return (a.pid, a.left, a.top, a.right, a.bottom) == (b.pid, b.left, b.top, b.right, b.bottom)


def occluders_for(window: Window) -> list[tuple[int, int, int, int]]:
    """Screen rectangles that paint over `window`, as `(left, top, width, height)`.

    Cropping a capture to a window rectangle is not occlusion-aware: anything
    dragged on top of the target is still inside the rectangle and would reach
    the model. `list_windows()` follows EnumWindows, which walks top-to-bottom
    z-order, so everything listed *before* `window` sits above it; a window
    below the target is hidden by it and its pixels are not in the capture, so
    it is not an occluder.

    Windows owned by the target's own process are kept: they belong to the same
    app and the user expects to see them. If the target has disappeared from
    the enumeration its z-order is unknown, so every overlapping foreign window
    is reported instead -- over-masking can blank part of the frame, but it
    never leaks another app's pixels.
    """
    above: list[tuple[int, int, int, int]] = []
    found = False
    for other in list_windows():
        if _same_window(other, window):
            found = True
            break
        if other.pid == window.pid:
            continue
        above.append(other)
    candidates = above if found else [
        other for other in list_windows() if not _same_window(other, window) and other.pid != window.pid
    ]
    out: list[tuple[int, int, int, int]] = []
    for other in candidates:
        left = max(other.left, window.left)
        top = max(other.top, window.top)
        right = min(other.right, window.right)
        bottom = min(other.bottom, window.bottom)
        if right > left and bottom > top:
            out.append((left, top, right - left, bottom - top))
    return out
