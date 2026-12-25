"""Fast native Win32 window tiling (2x1, 2x2, 3x2) and grid geometry helpers."""
from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass

_GRID_EXPLICIT = re.compile(
    r"^(?:(?:tile|grid|split|layout|arrange|раздели(?:ть)?|сетка|разложи(?:ть)?)\s+)?"
    r"(?:(?:на|into|in|to)\s+)?"
    r"(?:(?:окна|окон|экрана|экран|windows?|screen)\s+)?"
    r"([1-4])\s*[xх×]\s*([1-4])"
    r"(?:\s+(?:windows?|окна|окон|сеткой|grid))?$",
    re.I,
)

_GRID_COUNT = re.compile(
    r"^(?:tile|split|arrange|раздели(?:ть)?|разложи(?:ть)?|расположи|размести)\s+"
    r"(?:(?:всё|все|экран|окна|these|all|the|screen|windows?|tabs?|вкладки)\s+)*"
    r"(?:(?:на|into|in|to)\s+)?"
    r"(2|3|4|6|8|9|12|два|две|три|четыре|шесть|восемь|девять|двенадцать|two|three|four|six|eight|nine|twelve)"
    r"(?:\s+(?:окна|окон|вкладки|вкладок|части|частей|половины|windows?|tabs?|panes?))?$",
    re.I,
)

_SPLIT_TWO = re.compile(
    r"^(?:split\s+screen|split\s+windows|side\s+by\s+side|"
    r"раздели(?:ть)?\s+(?:экран|окна|их)|раздели\s+пополам|рядом\s+два\s+окна)$",
    re.I,
)

_WORD_COUNT = {
    "2": 2, "два": 2, "две": 2, "two": 2,
    "3": 3, "три": 3, "three": 3,
    "4": 4, "четыре": 4, "four": 4,
    "6": 6, "шесть": 6, "six": 6,
    "8": 8, "восемь": 8, "eight": 8,
    "9": 9, "девять": 9, "nine": 9,
    "12": 12, "двенадцать": 12, "twelve": 12,
}

_PRESETS = {
    2: (2, 1),
    3: (3, 1),
    4: (2, 2),
    6: (3, 2), 8: (4, 2), 9: (3, 3), 12: (4, 3),
}


@dataclass(frozen=True)
class GridSpec:
    cols: int
    rows: int

    @property
    def count(self) -> int:
        return self.cols * self.rows

    @property
    def label(self) -> str:
        return f"{self.cols}x{self.rows}"


def parse_grid(text: str) -> GridSpec | None:
    """Parse an explicit EN/RU window-tiling command, or return None."""
    if not isinstance(text, str):
        return None
    s = re.sub(r"\s+", " ", text.strip().rstrip(".!")).strip()
    if not s or len(s) > 80:
        return None
    s = re.sub(r" (?:рядом|сеткой)$", "", s)
    if _SPLIT_TWO.fullmatch(s):
        return GridSpec(2, 1)
    m = _GRID_EXPLICIT.fullmatch(s)
    if m:
        cols, rows = int(m.group(1)), int(m.group(2))
        if cols * rows >= 2 and cols * rows <= 12:
            return GridSpec(cols, rows)
        return None
    m = _GRID_COUNT.fullmatch(s)
    if m:
        n = _WORD_COUNT.get(m.group(1).lower())
        if n in _PRESETS:
            c, r = _PRESETS[n]
            return GridSpec(c, r)
    return None


def grid_rects(
    work_area: tuple[int, int, int, int],
    spec: GridSpec,
    *,
    gap: int = 0,
) -> list[tuple[int, int, int, int]]:
    """Return (x, y, w, h) rectangles covering `work_area` (left, top, right, bottom)."""
    left, top, right, bottom = work_area
    total_w = right - left
    total_h = bottom - top
    if gap < 0 or spec.cols < 1 or spec.rows < 1 or (
        total_w - gap * (spec.cols - 1) < spec.cols * 100
        or total_h - gap * (spec.rows - 1) < spec.rows * 100
    ):
        raise ValueError("work area is too small for requested grid")
    cell_w = (total_w - gap * (spec.cols - 1)) // spec.cols
    cell_h = (total_h - gap * (spec.rows - 1)) // spec.rows
    rects: list[tuple[int, int, int, int]] = []
    for row in range(spec.rows):
        for col in range(spec.cols):
            x = left + col * (cell_w + gap)
            y = top + row * (cell_h + gap)
            w = (right - x) if col == spec.cols - 1 else cell_w
            h = (bottom - y) if row == spec.rows - 1 else cell_h
            rects.append((x, y, w, h))
    return rects


def _list_candidate_windows(
    exclude_prefixes: tuple[str, ...] = ("Freefall",),
    *,
    include_minimized: bool = False,
) -> list[tuple[int, str]]:
    """Enumerate visible top-level non-cloaked app windows in Z-order (frontmost first)."""
    import ctypes
    import win32con as wc
    import win32gui as gui

    dwmapi = ctypes.windll.dwmapi
    dwm_cloaked = 14
    skip_classes = {
        "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
        "Windows.UI.Core.CoreWindow", "FreefallCompanion",
        "FreefallSpeechBubble", "FreefallInkOverlay", "FreefallConfirmPill",
    }
    found: list[tuple[int, str]] = []

    def cb(hwnd: int, _extra) -> bool:
        if not gui.IsWindowVisible(hwnd):
            return True
        if not include_minimized and gui.IsIconic(hwnd):
            return True
        ex_style = gui.GetWindowLong(hwnd, wc.GWL_EXSTYLE)
        if ex_style & wc.WS_EX_TOOLWINDOW:
            return True
        if gui.GetWindow(hwnd, wc.GW_OWNER):
            return True
        cls = gui.GetClassName(hwnd)
        if cls in skip_classes:
            return True
        title = gui.GetWindowText(hwnd).strip()
        if not title or any(title.startswith(p) for p in exclude_prefixes):
            return True
        cloaked = ctypes.c_int(0)
        try:
            dwmapi.DwmGetWindowAttribute(hwnd, dwm_cloaked, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
        except Exception:
            pass
        # Skip tiny helper windows
        l, t, r, b = gui.GetWindowRect(hwnd)
        if not gui.IsIconic(hwnd) and (r - l < 120 or b - t < 80):
            return True
        found.append((hwnd, title))
        return True

    gui.EnumWindows(cb, None)
    return found


def tile_windows(
    spec: GridSpec,
    *,
    dry_run: bool = False,
    hwnds: list[int] | None = None,
    strict: bool = False,
) -> dict:
    """Snap top `spec.count` visible Windows app windows into a crisp grid."""
    t0 = time.perf_counter()
    if sys.platform != "win32":
        return {
            "ok": False,
            "grid": spec.label,
            "requested": spec.count,
            "placed": 0,
            "elapsed_ms": 0.0,
            "titles": [],
            "dry_run": dry_run,
            "error": "window tiling is only implemented on Windows",
        }
    import win32api
    import win32con as wc
    import win32gui as gui

    mon = win32api.MonitorFromWindow(gui.GetForegroundWindow() or 0, win32con_monitor := 2)
    del win32con_monitor
    work = win32api.GetMonitorInfo(mon)["Work"]
    rects = grid_rects(work, spec, gap=0)
    if hwnds is not None:
        candidates = [(h, gui.GetWindowText(h).strip() or f"hwnd:{h}") for h in dict.fromkeys(hwnds) if gui.IsWindow(h)][: spec.count]
    else:
        candidates = _list_candidate_windows(include_minimized=False)[: spec.count]
    # Do not silently restore other, minimized windows to fill missing slots.
    if len(candidates) != spec.count and not dry_run:
        return dict(ok=False, grid=spec.label, requested=spec.count, placed=0, titles=[],
                    dry_run=False, elapsed_ms=0, error="not enough distinct windows")
    placed_titles: list[str] = []

    if not dry_run:
        expected = []
        if strict: foreground54=gui.GetForegroundWindow()
        flags = wc.SWP_NOZORDER | wc.SWP_NOACTIVATE
        for (hwnd, title), (x, y, w, h) in zip(candidates, rects):
            placement = gui.GetWindowPlacement(hwnd)
            if strict and (placement[1]!=wc.SW_SHOWNORMAL or foreground54==hwnd or gui.GetForegroundWindow()!=foreground54):
                return {"ok":False,"error":"Window state changed"}
            if placement[1] in (wc.SW_SHOWMAXIMIZED, wc.SW_SHOWMINIMIZED):
                gui.ShowWindow(hwnd, wc.SW_RESTORE)
            # Adjust for invisible DWM resize shadow margins on Windows 10/11 when possible
            dx_l = dx_t = dx_r = dx_b = 0
            try:
                import ctypes
                from ctypes import wintypes
                ext = wintypes.RECT()
                hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                    hwnd, 9, ctypes.byref(ext), ctypes.sizeof(ext)
                )
                if hr == 0:
                    wr = gui.GetWindowRect(hwnd)
                    dx_l = ext.left - wr[0]
                    dx_t = ext.top - wr[1]
                    dx_r = wr[2] - ext.right
                    dx_b = wr[3] - ext.bottom
            except Exception:
                pass
            gui.SetWindowPos(
                hwnd, 0,
                x - dx_l, y - dx_t,
                w + dx_l + dx_r, h + dx_t + dx_b,
                flags,
            )
            expected.append((hwnd, title, (x - dx_l, y - dx_t, x + w + dx_r, y + h + dx_b)))
        # A window can enforce a minimum size or move again as another window is placed.
        for hwnd, title, rect in expected:
            if gui.IsWindow(hwnd) and not gui.IsIconic(hwnd) and all(
                abs(actual - wanted) <= 2 for actual, wanted in zip(gui.GetWindowRect(hwnd), rect)
            ):
                placed_titles.append(title)
    else:
        placed_titles = [t for _, t in candidates]

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "ok": len(placed_titles) == spec.count,
        "grid": spec.label,
        "requested": spec.count,
        "placed": len(placed_titles),
        "elapsed_ms": round(elapsed_ms, 1),
        "titles": placed_titles,
        "hwnds": [h for h, _ in candidates] if not dry_run and len(placed_titles) == spec.count else [],
        "dry_run": dry_run,
    }


def launch_and_tile(
    url: str,
    spec: GridSpec,
    *,
    browser_exe: str = "msedge.exe",
    wait_s: float = 4.0,
    cancelled=None,
) -> dict:
    """Launch `spec.count` independent browser windows for `url` and tile them."""
    import shutil
    import subprocess
    import os

    t0 = time.perf_counter()
    if sys.platform != "win32":
        return {"ok": False, "grid": spec.label, "placed": 0, "requested": spec.count, "elapsed_ms": 0.0, "error": "Windows only"}
    if not url.startswith(("https://", "http://")):
        raise ValueError("url must start with http:// or https://")
    exe = shutil.which(browser_exe)
    if not exe:
        for cand in (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ):
            if os.path.exists(cand):
                exe = cand
                break
    if not exe:
        return {"ok": False, "grid": spec.label, "placed": 0, "requested": spec.count, "elapsed_ms": 0.0, "error": "browser executable not found"}

    before = {h for h, _ in _list_candidate_windows(include_minimized=True)}
    import psutil
    import win32process

    def browser_window(hwnd):
        try:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            return psutil.Process(pid).name().casefold() == os.path.basename(exe).casefold()
        except (psutil.Error, OSError):
            return False

    count = spec.count
    if not 2 <= count <= 12:
        raise ValueError("invalid window count")
    for _ in range(count):
        if cancelled is not None and cancelled.is_set():
            break
        subprocess.Popen(
            [exe, "--new-window", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.12)

    new_hwnds: list[int] = []
    deadline = time.perf_counter() + wait_s
    while time.perf_counter() < deadline:
        if cancelled is not None and cancelled.is_set():
            break
        cur = _list_candidate_windows(include_minimized=False)
        new_hwnds = [h for h, _ in cur if h not in before and browser_window(h)]
        if len(new_hwnds) >= count:
            break
        time.sleep(0.15)

    if cancelled is not None and cancelled.is_set():
        return dict(ok=False, grid=spec.label, requested=count, placed=0, elapsed_ms=0,
                    dry_run=False, error="cancelled")
    target_hwnds = new_hwnds if len(new_hwnds) == count else []
    res = tile_windows(spec, dry_run=False, hwnds=target_hwnds)
    res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    res["launched"] = len(new_hwnds)
    return res
