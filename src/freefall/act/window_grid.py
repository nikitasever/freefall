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


_EN_KEYS = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>~"
_RU_KEYS = "йцукенгшщзхъфывапролджэячсмитьбюёЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮЁ"
_EN_TO_RU = str.maketrans(_EN_KEYS, _RU_KEYS)

_APP_EXCLUDE_ALIASES: dict[str, tuple[str, ...]] = {
    "paint": ("paint", "mspaint"),
    "пейнт": ("paint", "mspaint"),
    "пэйнт": ("paint", "mspaint"),
    "паинт": ("paint", "mspaint"),
    "пайнт": ("paint", "mspaint"),
    "рисовалк": ("paint", "mspaint"),
    "рисовашк": ("paint", "mspaint"),
    "художк": ("paint", "mspaint"),
    "excel": ("excel",),
    "эксель": ("excel",),
    "эксел": ("excel",),
    "ексель": ("excel",),
    "таблиц": ("excel",),
    "powerpoint": ("powerpoint", "powerpnt"),
    "ppt": ("powerpoint", "powerpnt"),
    "презентац": ("powerpoint", "powerpnt"),
    "слайд": ("powerpoint", "powerpnt"),
    "word": ("word", "winword"),
    "ворд": ("word",),
    "документ": ("word", "winword"),
    "notepad": ("блокнот", "notepad"),
    "блокнот": ("блокнот", "notepad"),
    "edge": ("edge", "msedge"),
    "эдж": ("edge", "msedge"),
    "chrome": ("chrome",),
    "хром": ("chrome",),
    "браузер": ("edge", "msedge", "chrome", "firefox"),
    "browser": ("edge", "msedge", "chrome", "firefox"),
    "youtube": ("youtube",),
    "ютуб": ("youtube",),
    "ютюб": ("youtube",),
    "шортс": ("youtube",),
    "shorts": ("youtube",),
}

_EXCLUDE_CLAUSE = re.compile(
    r"(?:,\s*|\s+)(?:(?:но|и|только|да)\s+)?(?:убери|убрать|убрав|скрой|скрыть|спрячь|без|кроме|исключи|исключив|выкинь|without|exclude|remove|hide)\s+([a-zа-яё0-9.\- ]{2,28}?)\s*$",
    re.I,
)

_GRID_VERBS = r"(?:разд[еи]ли(?:ть)?|розд[еи]ли(?:ть)?|раздеди|разложи(?:ть)?|раскидай|расположи|размести|делай|сделай|оставь|расставь|tile|split|arrange)"

_QUESTION_PREFIX = re.compile(
    r"^(?:(?:а|но|ну|слушай|скажи)[, ]+)*(?:ты\s+)?(?:можешь(?:\s+ли)?|умеешь(?:\s+ли)?|сможешь(?:\s+ли)?|можно\s+ли|как|зачем|почему|can\s+you|could\s+you|do\s+you)\b",
    re.I,
)

_GRID_FREE_COUNT = re.compile(
    rf"\b{_GRID_VERBS}\b"
    r".*?\b(2|3|4|6|8|9|12|два|две|три|четыре|шесть|восемь|девять|двенадцать|two|three|four|six|eight|nine|twelve)"
    r"(?:\s+(?:окна|окон|окно|вкладки|вкладок|части|частей|половины|windows?|tabs?|panes?))?(?:\s|$|,)|"
    rf"^\b(2|3|4|6|8|9|12|два|две|три|четыре|шесть|восемь|девять|двенадцать|two|three|four|six|eight|nine|twelve)\s+"
    rf"(?:окна|окон|windows?)\s+{_GRID_VERBS}(?:\s+мне|\s+пожалуйста|\s+нам)?$",
    re.I,
)

# Natural verbless spoken Russian grid requests ("экран на две части", "на 4 окна", "два окна").
_GRID_VERBLESS = re.compile(
    r"^(?:(?:теперь|давай|сделай|ну|только|и|мне)\s+)*"
    r"(?:(?:экран\s+)?на\s+)?"
    r"(2|3|4|6|8|9|12|два|две|три|четыре|шесть|восемь|девять|двенадцать|two|three|four|six|eight|nine|twelve)"
    r"\s+(?:окна|окон|части|частей|половины|windows?|panes?|parts?)$",
    re.I,
)

_SPLIT_FLEX = re.compile(
    r"\b(?:экран|окна|окон|диспле[яй]|монитор[а]?)\b.{0,24}\b(?:разд[еи]ли(?:ть)?|розд[еи]ли(?:ть)?|разложи(?:ть)?|раскидай|пополам)\b|"
    r"\b(?:разд[еи]ли(?:ть)?|розд[еи]ли(?:ть)?|разложи(?:ть)?|раскидай)\b.{0,24}\b(?:экран|окна|диспле[яй]|монитор[а]?|пополам|их)\b",
    re.I,
)

_VAGUE_CLARIFY: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(?:доделай|доделайте|продолжи|продолжай|допиши|закончи)(?:\s+(?:уже|плиз|пожалуйста|всё|все))?$", re.I),
     "Уточните, что именно нужно доделать (например: рисунок в Paint, таблицу Excel, презентацию или раскладку окон)?"),
    (re.compile(r"^(?:сделай(?:\s+(?:красиво|хорошо|нормально|как надо|быстрее|лучше))?|поправь|исправь|улучши|помоги|че дальше|что дальше)$", re.I),
     "Уточните цель: какое приложение открыть, что изменить или на сколько окон разделить экран?"),
    (re.compile(r"^(?:убери|убрать|убей|выруби|прибей|прикрой|закрой|скрой|спрячь|удали)(?:\s+(?:это|его|её|их|окно|всё|все|лишнее|лишние))?$", re.I),
     "Уточните, какое именно окно или элемент убрать (например: Paint, Excel, PowerPoint или лишнюю вкладку)?"),
    (re.compile(r"^(?:открой|запусти|включи)(?:\s+(?:мне|пожалуйста|плиз))?$", re.I),
     "Какое приложение или сайт открыть (например: браузер, YouTube, Paint, Excel или Блокнот)?"),
    (re.compile(r"^(?:покажи|найди|подсвети)(?:\s+(?:мне|пожалуйста))?$", re.I),
     "Что именно нужно найти или подсветить на экране?"),
)


def clarify_if_vague(text: str) -> str | None:
    """Return a concise Russian clarifying question if the command is too vague to execute safely."""
    if not isinstance(text, str):
        return None
    for cand in (text, fix_en_to_ru_layout(text)):
        s = re.sub(r"\s+", " ", cand.strip().rstrip(".!?")).strip()
        if not s:
            continue
        for pat, prompt in _VAGUE_CLARIFY:
            if pat.fullmatch(s):
                return prompt
    return None


def fix_en_to_ru_layout(text: str) -> str:
    """Convert Russian text accidentally typed on an EN QWERTY layout."""
    if not isinstance(text, str) or not text:
        return text
    # Skip if already contains Cyrillic characters
    if re.search(r"[а-яёА-ЯЁ]", text):
        return text
    if not re.search(r"[a-zA-Z'\"\[\];,./`~]", text):
        return text
    return text.translate(_EN_TO_RU)


def _resolve_exclude_tokens(raw: str) -> tuple[str, ...]:
    key = raw.strip().lower().rstrip(".!,")
    if key in _APP_EXCLUDE_ALIASES:
        return _APP_EXCLUDE_ALIASES[key]
    for alias, tokens in _APP_EXCLUDE_ALIASES.items():
        if key.startswith(alias) or alias in key:
            return tokens
    return (key,) if len(key) >= 2 else ()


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


@dataclass(frozen=True)
class GridCommand:
    spec: GridSpec
    exclude_apps: tuple[str, ...] = ()
    minimize_excluded: bool = False
    exclude_label: str = ""


def _parse_grid_core(s: str) -> GridSpec | None:
    raw = s.strip()
    if raw.endswith("?") or _QUESTION_PREFIX.match(raw):
        return None
    s = re.sub(r"\s+", " ", raw.rstrip(".!")).strip()
    if not s or len(s) > 100:
        return None
    s = re.sub(r"\s+(?:рядом|сеткой)$", "", s, flags=re.I)
    if _SPLIT_TWO.fullmatch(s):
        return GridSpec(2, 1)
    m = _GRID_EXPLICIT.fullmatch(s)
    if m:
        cols, rows = int(m.group(1)), int(m.group(2))
        if 2 <= cols * rows <= 12:
            return GridSpec(cols, rows)
        return None
    m = _GRID_COUNT.fullmatch(s)
    if m:
        n = _WORD_COUNT.get(m.group(1).lower())
        if n in _PRESETS:
            c, r = _PRESETS[n]
            return GridSpec(c, r)
    m = _GRID_FREE_COUNT.search(s)
    if m and not re.search(r"\b(?:нарисуй|рисуй|draw|sketch|открой|open|создай|create|презентац|таблиц)\w*", s, re.I):
        token = (m.group(1) or m.group(2) or "").lower()
        n = _WORD_COUNT.get(token)
        if n in _PRESETS:
            c, r = _PRESETS[n]
            return GridSpec(c, r)
    m = _GRID_VERBLESS.fullmatch(s)
    if m:
        n = _WORD_COUNT.get(m.group(1).lower())
        if n in _PRESETS:
            c, r = _PRESETS[n]
            return GridSpec(c, r)
    if _SPLIT_FLEX.search(s) and not re.search(r"\b(?:яблок|файл|таблиц|текст|строк|абзац|нарисуй|draw)\w*", s, re.I):
        return GridSpec(2, 1)
    return None


def parse_grid_command(text: str) -> GridCommand | None:
    """Parse an EN/RU tiling command with optional exclusions and EN->RU layout fix."""
    if not isinstance(text, str):
        return None
    candidates = [text]
    fixed = fix_en_to_ru_layout(text)
    if fixed != text:
        candidates.append(fixed)
    for cand in candidates:
        raw_cand = re.sub(r"\s+", " ", cand.strip()).strip()
        if not raw_cand or len(raw_cand) > 120:
            continue
        if raw_cand.endswith("?") or _QUESTION_PREFIX.match(raw_cand):
            continue
        s = raw_cand.rstrip(".!").strip()
        exclude_tokens: tuple[str, ...] = ()
        exclude_label = ""
        minimize = False
        m_ex = _EXCLUDE_CLAUSE.search(s)
        if m_ex:
            exclude_label = m_ex.group(1).strip()
            exclude_tokens = _resolve_exclude_tokens(exclude_label)
            minimize = bool(re.search(r"\b(?:убери|убрать|скрой|скрыть|remove|hide)\b", m_ex.group(0), re.I))
            s = s[: m_ex.start()].strip().rstrip(",")
        spec = _parse_grid_core(s)
        if spec is not None:
            return GridCommand(
                spec=spec,
                exclude_apps=exclude_tokens,
                minimize_excluded=minimize,
                exclude_label=exclude_label,
            )
    return None


def parse_grid(text: str) -> GridSpec | None:
    """Parse an explicit EN/RU window-tiling command, or return None."""
    cmd = parse_grid_command(text)
    return cmd.spec if cmd is not None else None


def snap_3_rects(
    work_area: tuple[int, int, int, int],
    *,
    gap: int = 0,
) -> list[tuple[int, int, int, int]]:
    """Windows 11 asymmetric 3-window Snap Layout: 1 tall left + 2 stacked right.

    Avoids Windows min-width clamps on 1920px screens where 3x1 (640px wide) fails
    for browsers and Paint, giving every window half the screen width (960px).
    """
    left, top, right, bottom = work_area
    total_w = right - left
    total_h = bottom - top
    if gap < 0 or total_w - gap < 200 or total_h - gap < 200:
        raise ValueError("work area is too small for 1+2 layout")
    left_w = (total_w - gap) // 2
    right_x = left + left_w + gap
    right_w = right - right_x
    top_h = (total_h - gap) // 2
    bot_y = top + top_h + gap
    bot_h = bottom - bot_y
    return [
        (left, top, left_w, total_h),
        (right_x, top, right_w, top_h),
        (right_x, bot_y, right_w, bot_h),
    ]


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


def _window_matches_tokens(hwnd: int, title: str, tokens: tuple[str, ...]) -> bool:
    if not tokens:
        return False
    low_title = title.casefold()
    if any(tok in low_title for tok in tokens):
        return True
    try:
        import win32api
        import win32con as wc
        import win32process

        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        hp = win32api.OpenProcess(wc.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            exe = win32process.GetModuleFileNameEx(hp, 0).casefold()
        finally:
            win32api.CloseHandle(hp)
        return any(tok in exe for tok in tokens)
    except Exception:
        return False


def tile_windows(
    spec: GridSpec,
    *,
    dry_run: bool = False,
    hwnds: list[int] | None = None,
    strict: bool = False,
    exclude: tuple[str, ...] = (),
    minimize_excluded: bool = False,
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
    excluded_titles: list[str] = []
    if hwnds is not None:
        raw_cands = [(h, gui.GetWindowText(h).strip() or f"hwnd:{h}") for h in dict.fromkeys(hwnds) if gui.IsWindow(h)]
    else:
        raw_cands = _list_candidate_windows(include_minimized=False)
    candidates: list[tuple[int, str]] = []
    for h, title in raw_cands:
        if exclude and _window_matches_tokens(h, title, exclude):
            excluded_titles.append(title)
            if minimize_excluded and not dry_run:
                try:
                    gui.ShowWindow(h, wc.SW_MINIMIZE)
                except Exception:
                    pass
            continue
        candidates.append((h, title))
    # Do not silently restore other, minimized windows to fill missing slots.
    if len(candidates) < spec.count and not dry_run:
        return dict(ok=False, grid=spec.label, requested=spec.count, placed=0,
                    available=len(candidates), titles=[], dry_run=False, elapsed_ms=0,
                    error="not enough distinct windows")
    placed_titles: list[str] = []
    placed_hwnds: list[int] = []
    grid_label = spec.label
    clamped_titles: list[str] = []

    if not dry_run:
        if strict: foreground54=gui.GetForegroundWindow()
        flags = (wc.SWP_NOZORDER if strict else 0) | wc.SWP_NOACTIVATE
        z_after = 0  # HWND_TOP when not SWP_NOZORDER

        def _try_layout(target_rects):
            expected = []
            for hwnd, title in candidates:
                if len(expected) >= len(target_rects):
                    break
                x, y, w, h = target_rects[len(expected)]
                placement = gui.GetWindowPlacement(hwnd)
                if strict and (placement[1]!=wc.SW_SHOWNORMAL or foreground54==hwnd or gui.GetForegroundWindow()!=foreground54):
                    return None, None, None, {"ok":False,"error":"Window state changed"}
                if placement[1] in (wc.SW_SHOWMAXIMIZED, wc.SW_SHOWMINIMIZED):
                    try:
                        gui.ShowWindow(hwnd, wc.SW_RESTORE)
                    except Exception:
                        if strict:
                            return None, None, None, {"ok":False,"error":"Window state changed"}
                        continue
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
                try:
                    gui.SetWindowPos(
                        hwnd, z_after,
                        x - dx_l, y - dx_t,
                        w + dx_l + dx_r, h + dx_t + dx_b,
                        flags,
                    )
                except Exception:
                    continue
                expected.append((hwnd, title, (x - dx_l, y - dx_t, x + w + dx_r, y + h + dx_b)))
            ok_titles: list[str] = []
            ok_hwnds: list[int] = []
            cl_titles: list[str] = []
            for hwnd, title, rect in expected:
                if not (gui.IsWindow(hwnd) and not gui.IsIconic(hwnd)):
                    continue
                actual = gui.GetWindowRect(hwnd)
                if all(abs(a - w) <= 2 for a, w in zip(actual, rect)):
                    ok_titles.append(title)
                    ok_hwnds.append(hwnd)
                elif (
                    abs(actual[0] - rect[0]) <= 24
                    and abs(actual[1] - rect[1]) <= 24
                    and (actual[2] - actual[0]) > (rect[2] - rect[0]) + 2
                    and (actual[2] - actual[0]) <= (rect[2] - rect[0]) + 180
                ):
                    cl_titles.append(title)
            return ok_titles, ok_hwnds, cl_titles, None

        placed_titles, placed_hwnds, clamped_titles, err_ret = _try_layout(rects)
        if err_ret is not None:
            return err_ret
        # On Windows 11, 3x1 (640px wide at 1920px) often hits browser/Paint min-width clamps.
        # Automatically fall back to the native 1+2 Snap Layout (960px left + two 960x516 right).
        if not strict and spec.cols == 3 and spec.rows == 1 and len(placed_titles) < 3 and clamped_titles:
            alt_rects = snap_3_rects(work, gap=0)
            alt_titles, alt_hwnds, alt_clamped, _ = _try_layout(alt_rects)
            if alt_titles is not None and len(alt_titles) > len(placed_titles):
                placed_titles, placed_hwnds, clamped_titles = alt_titles, alt_hwnds, alt_clamped
                grid_label = "1+2"
    else:
        candidates = candidates[: spec.count]
        placed_titles = [t for _, t in candidates]

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    out = {
        "ok": len(placed_titles) == spec.count,
        "grid": grid_label,
        "requested": spec.count,
        "placed": len(placed_titles),
        "elapsed_ms": round(elapsed_ms, 1),
        "titles": placed_titles,
        "hwnds": placed_hwnds if not dry_run and len(placed_titles) == spec.count else [],
        "dry_run": dry_run,
    }
    if clamped_titles:
        out["clamped_titles"] = clamped_titles
    return out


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
