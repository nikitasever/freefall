"""A Drive grid is a fixed list of windows, independent of z-order."""
from __future__ import annotations

import asyncio
import re
import sys
import threading
import time
from dataclasses import dataclass

from .window_grid import parse_grid
from .motion54 import parse,Motion,cycle


def named_handles(names, candidates):
    """Match only visible titles or exact application names, never launch a replacement."""
    result = []
    aliases = {
        "проводник": ("explorer",),
        "ютуб": ("youtube",),
        "ютюб": ("youtube",),
        "блокнот": ("notepad",),
        "пейнт": ("mspaint",),
        "пэйнт": ("mspaint",),
        "паинт": ("mspaint",),
        "paint": ("mspaint",),
        "браузер": ("msedge", "chrome", "firefox", "brave"),
        "browser": ("msedge", "chrome", "firefox", "brave"),
        "edge": ("msedge",),
        "эдж": ("msedge",),
        "excel": ("excel",),
        "эксель": ("excel",),
        "word": ("winword",),
        "ворд": ("winword",),
    }
    for name in names:
        key = name.casefold().strip(' «»"')
        mapped = aliases.get(key)
        if mapped:
            matches = [
                h for h, title, app in candidates
                if app.casefold().removesuffix(".exe") in mapped
                or any(re.search(r"(?<!\w)" + re.escape(tok) + r"(?!\w)", title.casefold()) for tok in mapped)
            ]
            # For generic "браузер" pick the first (frontmost) visible browser window if unambiguous by app name.
            if key in ("браузер", "browser") and matches:
                chosen = next((h for h in matches if h not in result), None)
                if chosen is None:
                    return []
                result.append(chosen)
                continue
        else:
            matches = [
                h for h, title, app in candidates
                if app.casefold().removesuffix(".exe") == key
                or re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", title.casefold())
            ]
        if len(matches) != 1 or matches[0] in result:
            return []
        result.append(matches[0])
    return result


def _visible_apps():
    import psutil
    import win32process
    from .window_grid import _list_candidate_windows

    candidates = []
    for hwnd, title in _list_candidate_windows():
        try:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            candidates.append((hwnd, title, psutil.Process(pid).name()))
        except (psutil.Error, OSError):
            continue
    return candidates


def group_request(text):
    if not isinstance(text, str):
        return None
    text = " ".join(text.casefold().replace("ё", "е").strip(" .!").split())
    motion=parse(text)
    if motion and (motion[0]=="start" or "прокрут" in text or "быстрее" in text or "медленнее" in text or "максимально быстро" in text or ("окн" in text and motion[0]!="stop")) and not text.startswith("останови прокрутку в окне"):
        return "motion54",motion
    stop = re.fullmatch(r"(?:останови|стоп|stop) (?:прокрутку в окне|окно|window) №?\s*(\d{1,2})", text)
    if stop:
        return "window_stop", int(stop[1])
    pair = re.fullmatch(
        r"(?:(?:размести|поставь|разложи) )?(?:открытый )?(.{1,50}?) слева,? (?:а |и )?(.{1,50}?) справа"
        r"(?: и (?:прокрути|пролистай) (оба(?: окна)?|их))?", text)
    if pair and not re.search(r"\b(?:не|нет|если|почему|зачем|отмени)\b", text):
        return "window_pair", (pair[1], pair[2], bool(pair[3]))
    pair_both = re.fullmatch(
        r"(?:(?:ну|используй функцию windows|используй windows)[, ]+)*"
        r"(?:чтобы было видно|покажи рядом|рядом|вместе|раздели(?:ть)?(?:\s+экран)?(?:\s+на)?)"
        r"[., ]*(?:и\s+)?([a-zа-яё0-9.\- ]{2,30}?)[,]?\s+и\s+([a-zа-яё0-9.\- ]{2,30}?)",
        text,
    )
    if pair_both and not re.search(r"\b(?:не|нет|если|почему|зачем|отмени)\b", text):
        return "window_pair", (pair_both[1].strip(), pair_both[2].strip(), False)
    prefix, _, tail = text.partition(" и ")
    grid = parse_grid(prefix) if tail else None
    if tail and not grid:
        return None
    match = re.fullmatch(
        r"(?:параллельно |одновременно )?(?:прокрути|пролистай|листай|scroll) "
        r"(?:(?:параллельно |одновременно )?)(?:все окна|оба окна|каждое окно|каждое|их|оба|all windows)"
        r"(?: (вверх|вниз|up|down))?(?: (?:параллельно|одновременно))?(?: (\d{1,2}) (?:раза?|times))?",
        tail or text,
    )
    if match and 1 <= int(match[2] or 1) <= 30:
        return "window_scroll", (grid, -1 if match[1] in ("вверх", "up") else 1,
                                 int(match[2] or 1), 2 if " оба" in match[0] else None)
    return None


@dataclass(frozen=True)
class Window:
    hwnd: int
    tid: int
    pid: int
    birth: float
    cls: str

    @classmethod
    def pin(cls, hwnd):
        import psutil
        import win32gui as gui
        import win32process

        tid, pid = win32process.GetWindowThreadProcessId(hwnd)
        return cls(hwnd, tid, pid, psutil.Process(pid).create_time(), gui.GetClassName(hwnd))

    def ready(self):
        import win32gui as gui

        h = self.hwnd
        return (gui.IsWindow(h) and gui.IsWindowVisible(h) and gui.IsWindowEnabled(h)
                and not gui.IsIconic(h) and Window.pin(h) == self)


def scroll_window(window, direction, steps, stopped):
    """Own COM objects on this worker. Never use global wheel events or focus."""
    import pythoncom

    pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
    try:
        return _scroll(window, direction, steps, stopped)
    finally:
        pythoncom.CoUninitialize()


_SCROLL_TYPE_PRIORITY = {
    50030: 3,  # Document (Notepad/Word/Browser)
    50008: 3,  # List (Explorer/ListBox)
    50028: 3,  # DataGrid
    50023: 2,  # Tree / Explorer view
    50004: 2,  # Edit
}


def pick_scroll_candidate(items):
    """Select the primary vertical scroll surface from (control_type, area, scroll) rows."""
    if not items:
        return None
    if len(items) == 1:
        return items[0][2]
    best = max(items, key=lambda row: (_SCROLL_TYPE_PRIORITY.get(int(row[0]), 1), int(row[1])))
    return best[2]


def _capture_content_thumb(hwnd):
    """Capture a 96x72 grayscale content thumbnail via PrintWindow without focus stealing."""
    from ..windows7 import capture
    try:
        img = capture(hwnd, full=True)
    except Exception:
        return None
    if img.width < 16 or img.height < 16:
        return None
    return img.crop((0, img.height // 5, img.width, img.height)).convert("L").resize((96, 72))


def _frame_changed(before, after) -> bool:
    """Return True when meaningful content pixels changed (reuses motion54 threshold)."""
    if before is None or after is None:
        return False
    from .motion54 import different
    return bool(different(before, after))


def _is_blank_frame(img) -> bool:
    """Detect stalled all-uniform (e.g. blank white/black GPU-frozen) window captures."""
    if img is None:
        return True
    extrema = img.getextrema()
    return (extrema[1] - extrema[0]) < 3


_FG_SCROLL_LOCK = threading.Lock()


def _send_wheel_at(x: int, y: int, delta: int) -> bool:
    """Move pointer to (x, y) and send one real MOUSEEVENTF_WHEEL event."""
    import ctypes
    from ctypes import wintypes

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    user = ctypes.windll.user32
    if not user.SetCursorPos(int(x), int(y)):
        return False
    inp = INPUT(
        type=0,  # INPUT_MOUSE
        u=_U(mi=MOUSEINPUT(0, 0, delta & 0xFFFFFFFF, 0x0800, 0, 0)),  # MOUSEEVENTF_WHEEL
    )
    return user.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) == 1


def _fg_wheel_scroll_fallback(
    window,
    direction,
    steps,
    stopped,
    *,
    capture_fn=None,
    wheel_fn=None,
    get_fg=None,
    set_fg=None,
    get_cursor=None,
    set_cursor=None,
    get_rect=None,
    timeout_s=0.9,
):
    """Serialized brief foreground wheel fallback for Chromium/Edge windows lacking UIA/child wheel.

    Saves & restores both the user's cursor position and previous foreground window,
    and verifies every step via PrintWindow pixel diff so it never fakes success.
    """
    import ctypes
    import win32gui as gui

    snap = capture_fn or _capture_content_thumb
    wheel = wheel_fn or _send_wheel_at
    fg_get = get_fg or gui.GetForegroundWindow
    fg_set = set_fg or (lambda h: ctypes.windll.user32.SetForegroundWindow(h))
    cur_get = get_cursor or gui.GetCursorPos
    cur_set = set_cursor or (lambda x, y: ctypes.windll.user32.SetCursorPos(int(x), int(y)))
    rect_get = get_rect or gui.GetWindowRect

    delta = -360 if direction > 0 else 360
    with _FG_SCROLL_LOCK:
        if stopped.is_set() or not window.ready():
            return False, "Остановлено"
        prev_fg = fg_get()
        try:
            prev_cursor = cur_get()
        except Exception:
            prev_cursor = None
        try:
            l, t, r, b = rect_get(window.hwnd)
            cx, cy = (l + r) // 2, t + int((b - t) * 0.62)
            # Only briefly bring the Chromium window up if needed so WM_MOUSEWHEEL hits it.
            if prev_fg != window.hwnd:
                fg_set(window.hwnd)
                if stopped.wait(0.08):
                    return False, "Остановлено"
            sent = 0
            for i in range(steps):
                if i and stopped.wait(0.18):
                    return False, "Остановлено"
                if stopped.is_set() or not window.ready():
                    return False, "Остановлено"
                before = snap(window.hwnd)
                if _is_blank_frame(before):
                    return False, "Окно не обновляет изображение"
                if not wheel(cx, cy, delta):
                    return False, f"Ошибка прокрутки на шаге {i + 1}"
                deadline = time.monotonic() + timeout_s
                moved = False
                while True:
                    if stopped.wait(0.06) or not window.ready():
                        return False, "Остановлено"
                    after = snap(window.hwnd)
                    if _frame_changed(before, after):
                        moved = True
                        break
                    if time.monotonic() >= deadline:
                        break
                if not moved:
                    return False, f"Нет движения на шаге {i + 1}"
                sent += 1
            return True, f"Прокрутка (браузер, проверено): {sent} шагов"
        finally:
            if prev_cursor is not None:
                try:
                    cur_set(*prev_cursor)
                except Exception:
                    pass
            if prev_fg and prev_fg != window.hwnd and gui.IsWindow(prev_fg):
                try:
                    fg_set(prev_fg)
                except Exception:
                    pass


def _wheel_scroll_fallback(window, direction, steps, stopped, *, capture_fn=None, post_fn=None, timeout_s=0.85, allow_foreground=True):
    """Targeted background WM_MOUSEWHEEL fallback with PrintWindow pixel verification.

    Never claims success just because PostMessageW queued the event: every step
    must show a verified content change (or fail honestly with "Нет движения").
    When a modern Chromium/Edge window hides `Chrome_RenderWidgetHostHWND` behind
    `Intermediate D3D Window`, optionally runs `_fg_wheel_scroll_fallback`.
    """
    import ctypes
    import win32gui as gui

    children = []

    def cb(ch, _):
        if gui.IsWindowVisible(ch):
            children.append((ch, gui.GetClassName(ch), gui.GetWindowRect(ch)))
        return True

    try:
        gui.EnumChildWindows(window.hwnd, cb, None)
    except Exception:
        return False, "Доступных областей прокрутки: 0"

    target = next((c for c in children if c[1] == "Chrome_RenderWidgetHostHWND"), None)
    if target is None:
        if allow_foreground and window.cls == "Chrome_WidgetWin_1" and not isinstance(stopped, Motion):
            return _fg_wheel_scroll_fallback(window, direction, steps, stopped)
        return False, "Доступных областей прокрутки: 0"
    ch, _cls, (l, t, r, b) = target
    cx, cy = (l + r) // 2, (t + b) // 2
    lparam = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
    delta = -360 if direction > 0 else 360  # 3 wheel notches down/up
    wparam = (delta & 0xFFFF) << 16
    snap = capture_fn or _capture_content_thumb
    post = post_fn or (lambda h, msg, wp, lp: ctypes.windll.user32.PostMessageW(h, msg, wp, lp))
    sent = 0
    for i in range(steps):
        if i and stopped.wait(0.22):
            return False, "Остановлено"
        if stopped.is_set() or not window.ready():
            return False, "Остановлено"
        before = snap(window.hwnd)
        if _is_blank_frame(before):
            return False, "Окно не обновляет изображение"
        if not post(ch, 0x020A, wparam, lparam):
            return False, f"Ошибка wheel на шаге {i + 1}"
        deadline = time.monotonic() + timeout_s
        moved = False
        while True:
            if stopped.wait(0.06) or not window.ready():
                return False, "Остановлено"
            after = snap(window.hwnd)
            if _frame_changed(before, after):
                moved = True
                break
            if time.monotonic() >= deadline:
                break
        if not moved:
            return False, f"Нет движения на шаге {i + 1}"
        sent += 1
    return True, f"Прокрутка (колесо, проверено): {sent} шагов"


def _scroll(window, direction, steps, stopped):
    import comtypes.client as client
    from comtypes import COMError

    if stopped.is_set() or not window.ready():
        return False, "Окно недоступно"
    ui = client.GetModule("UIAutomationCore.dll")
    api = client.CreateObject(ui.CUIAutomation, interface=ui.IUIAutomation)
    # UIA can transiently return E_FAIL while a newly tiled window creates its provider.
    # Only retry this lookup, never repeat a submitted scroll.
    for attempt in range(3):
        try:
            root = api.ElementFromHandle(window.hwnd)
            break
        except COMError as exc:
            if exc.hresult != -2147467259 or attempt == 2:
                raise
            if stopped.wait(.1) or not window.ready():
                return False, "Остановлено"
    if root.CurrentProcessId != window.pid:
        return False, "Цель изменилась"
    nodes = root.FindAll(7, api.CreatePropertyCondition(ui.UIA_IsScrollPatternAvailablePropertyId, True))
    candidates = []
    for i in range(nodes.Length):
        if stopped.is_set():
            return False, "Остановлено"
        element = nodes.GetElement(i)
        if element.CurrentIsOffscreen or element.CurrentIsPassword or not element.CurrentIsEnabled:
            continue
        try:
            pattern = element.GetCurrentPattern(ui.UIA_ScrollPatternId)
            if pattern:
                scroll = pattern.QueryInterface(ui.IUIAutomationScrollPattern)
                if scroll.CurrentVerticallyScrollable:
                    rc = element.CurrentBoundingRectangle
                    area = max(0, rc.right - rc.left) * max(0, rc.bottom - rc.top)
                    candidates.append((element.CurrentControlType, area, scroll))
        except COMError:
            continue
    if not candidates:
        if isinstance(stopped, Motion):
            return False, "Доступных областей прокрутки: 0"
        return _wheel_scroll_fallback(window, direction, steps, stopped)
    scroll = pick_scroll_candidate(candidates)
    if isinstance(stopped,Motion):return cycle(window,scroll,ui,direction,stopped)
    for i in range(steps):
        if i and stopped.wait(.35):
            return False, "Остановлено"
        old = scroll.CurrentVerticalScrollPercent
        if not 0 <= old <= 100 or not window.ready() or stopped.is_set():
            return False, "Прокрутка остановлена"
        scroll.Scroll(ui.ScrollAmount_NoAmount, ui.ScrollAmount_LargeIncrement if direction > 0
                      else ui.ScrollAmount_LargeDecrement)
        deadline = time.monotonic() + 1
        while True:
            if stopped.wait(.04) or not window.ready():
                return False, "Остановлено"
            new = scroll.CurrentVerticalScrollPercent
            if 0 <= new <= 100 and (new - old) * direction > 0:
                break
            if time.monotonic() >= deadline:
                return False, f"Нет движения на шаге {i + 1}"
    return True, f"Прокрутка подтверждена, шагов: {steps}"


class Group:
    def __init__(self, session):
        self.session = session
        self.windows = ()
        self.jobs = {}

    def bind(self, result):
        self.windows = ()
        handles = result.get("hwnds", ())
        if result["ok"] and len(set(handles)) == len(handles) == result["requested"]:
            try:
                self.windows = tuple(Window.pin(h) for h in handles)
            except Exception:
                # A target may have closed between positioning and binding.
                result["ok"] = False

    async def cancel(self, key=None):
        jobs = [v for k, v in self.jobs.items() if key is None or k == key]
        for _, stop, _ in jobs:
            stop.set()
        await asyncio.gather(*(job for _, _, job in jobs), return_exceptions=True)

    async def _run(self, key, window, direction, count, stop):
        s = self.session
        try:
            worker = asyncio.create_task(asyncio.to_thread(scroll_window, window, direction, count, stop))
            while not worker.done():
                if s.mode != "drive" or not s.consent or s.stopping or s.guard_tripped():
                    stop.set()
                await asyncio.wait({worker}, timeout=.05)
            ok, note = worker.result()
        except Exception as exc:
            import traceback
            source = traceback.extract_tb(exc.__traceback__)[-1]
            code = getattr(exc, "hresult", None)
            print(f"[grid] {source.name}:{source.lineno} {type(exc).__name__} {code}", file=sys.stderr, flush=True)
            ok, note = False, f"Ошибка прокрутки ({type(exc).__name__})"
        if stop.is_set():
            ok, note = False, "Остановлено"
        if not ok:
            s.stopped.add(key)
        s.tasks.note(note, key)
        s.tasks.done(key)
        self.jobs.pop(key, None)
        await s.publish_tasks()
        await s.emit("say", text=f"#{key} {note}")
        if not self.jobs and not s.stopping and not s.current:
            await s.label("Listening")

    async def handle(self, choice):
        from .window_grid import tile_windows

        kind, value = choice
        s = self.session
        if kind=="motion54":
            op,n,direction=value
            if op!="start":
                selected=[stop for slot,stop,_ in self.jobs.values() if (not n or n==slot) and isinstance(stop,Motion)]
                if not selected:return False,"Нет активной непрерывной прокрутки"
                for ctrl in selected:ctrl.change(op)
                return True,f"Прокрутка · окон {len(selected)} · интервал {selected[0].delay:.2f} с"
            if n and len(self.windows)!=n:return False,"Проверьте число окон в сетке"
            value=(None,direction,0,n)
        if kind == "window_stop":
            key = next((k for k, (slot, _, _) in self.jobs.items() if slot == value), None)
            if key is None:
                return False, "В этом окне нет активной прокрутки"
            await self.cancel(key)
            return True, f"Остановка окна {value} запрошена"
        if (s.mode != "drive" or not s.consent or s.local or s.target_app or s.guard_tripped()
                or s.stopping or self.jobs or (s.job and not s.job.done())):
            return False, "Управление недоступно или окна заняты"
        if kind == "window_pair":
            from .window_grid import GridSpec
            self.windows = ()
            handles = named_handles(value[:2], _visible_apps())
            if not handles:
                return False, "Нужны два однозначно определяемых открытых окна. Уточните названия."
            self.bind(tile_windows(GridSpec(2, 1), hwnds=handles))
            if not self.windows:
                return False, "Расположение окон не подтверждено"
            if not value[2]:
                return True, "Оба окна размещены рядом"
            value = (None, 1, 1, 2)
        grid, direction, count, required = value
        if grid and required and grid.count != required:
            return False, "Уточните число окон"
        if grid:
            self.windows = ()
            self.bind(tile_windows(grid))
        if not self.windows or (required and len(self.windows) != required):
            return False, "Сначала разложите нужные окна сеткой"
        # Initialize Python COM bindings once on the dispatcher, never concurrently
        # on a worker that must enter the multithreaded apartment.
        try:
            import pythoncom  # Initializes COM before starting the worker pool.
            import comtypes.client as client
            client.GetModule("UIAutomationCore.dll")
        except Exception as exc:
            return False, f"UI Automation недоступна ({type(exc).__name__})"
        for slot, window in enumerate(self.windows, 1):
            t = s.tasks.add(f"Окно {slot} · прокрутка")
            stop = Motion() if kind=="motion54" else threading.Event()
            job = asyncio.create_task(self._run(t.id, window, direction, count, stop))
            self.jobs[t.id] = (slot, stop, job)
        await s.publish_tasks()
        return True, f"Запущено задач: {len(self.windows)}. Результаты поступят отдельно."
