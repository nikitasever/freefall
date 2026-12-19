"""Opening apps and folders on Windows (ctypes + stdlib, no new dependencies).

macOS leaves `open` to the Freefall app client because the app owns the window
handling. On Windows the brain can do it directly: a name is resolved to an
application or a folder and launched through ShellExecute, never through a
shell string. Resolution is best-effort and fails closed — anything we cannot
prove is an app or a folder is refused, because a wrong guess would open the
wrong program with the user's privileges.

Per-app scoping (`off_target_app`) stays with the client or the session, as it
does on macOS: this process has no idea which app a session is bound to.
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import sys
from dataclasses import dataclass
from ctypes import wintypes

APP = "app"
FOLDER = "folder"

OPEN_NOT_FOUND = "open_not_found"
OPEN_FAILED = "open_failed"
OPEN_UNSUPPORTED = "open_unsupported"

ERROR_TEXT = {
    OPEN_NOT_FOUND: "no app or folder by that name",
    OPEN_FAILED: "could not open that app (Windows refused the request; it may need administrator rights)",
    OPEN_UNSUPPORTED: "opening apps is not available on this platform",
}

# ShellExecute show flags: SW_SHOW (drive: bring the app forward) and
# SW_SHOWNOACTIVATE (background: open without stealing focus).
SW_SHOW = 5
SW_SHOWNOACTIVATE = 1

# Bounds for the directory scans, so one `open` cannot walk a whole disk.
MAX_SCAN_FILES = 4000
MAX_SCAN_DEPTH = 3


@dataclass(frozen=True)
class OpenTarget:
    """An app or a folder Freefall was asked to open."""

    kind: str  # APP or FOLDER
    path: str


def _environment(env: dict | None = None, home: str | None = None) -> dict:
    merged = dict(os.environ if env is None else env)
    if home:
        merged.setdefault("USERPROFILE", home)
        merged.setdefault("HOME", home)
    return merged


_VAR = re.compile(r"%([^%]+)%|\$([A-Za-z_][A-Za-z0-9_]*)")


def _expandvars(text: str, env: dict) -> str:
    """Expand %VAR% (Windows) and $VAR (POSIX test hosts) from `env`, not os.environ."""
    def replace(match):
        name = match.group(1) or match.group(2)
        return env.get(name, match.group(0))
    return _VAR.sub(replace, text)


def _expanduser(text: str, env: dict) -> str:
    """os.path.expanduser reads the process environment; tests pass their own."""
    if text == "~":
        return env.get("USERPROFILE") or env.get("HOME") or text
    if text.startswith(("~/", "~\\")):
        base = env.get("USERPROFILE") or env.get("HOME")
        return os.path.join(base, text[2:]) if base else text
    return text


def _is_path_like(text: str) -> bool:
    return os.sep in text or (os.altsep is not None and os.altsep in text) or text.startswith("~")


def _app_paths(name: str) -> str | None:
    """Full path of an installed executable from the App Paths registry key."""
    if sys.platform != "win32":
        return None
    import winreg

    key = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name}.exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for subkey in (key, key.replace("Software\\", "Software\\Wow6432Node", 1)):
            try:
                with winreg.OpenKey(root, subkey) as handle:
                    value, _kind = winreg.QueryValueEx(handle, "")
            except OSError:
                continue
            if value and os.path.isfile(value):
                return value
    return None


def _start_menu_match(stem: str, env: dict) -> str | None:
    """First Start-menu .lnk whose file name is the app name."""
    wanted = stem.casefold()
    roots = []
    appdata = env.get("APPDATA")
    if appdata:
        roots.append(os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs"))
    programdata = env.get("ProgramData")
    if programdata:
        roots.append(os.path.join(programdata, "Microsoft", "Windows", "Start Menu", "Programs"))
    seen = 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if dirpath[len(root):].count(os.sep) >= MAX_SCAN_DEPTH:
                dirnames[:] = []
            for filename in sorted(filenames):
                seen += 1
                if seen > MAX_SCAN_FILES:
                    return None
                if not filename.lower().endswith(".lnk"):
                    continue
                shortcut_name = filename[:-4].casefold()
                if shortcut_name == wanted or shortcut_name == wanted + ".exe":
                    return os.path.join(dirpath, filename)
    return None


def _install_folder_match(stem: str, env: dict) -> str | None:
    """An installer's per-user or per-machine folder, e.g. %LOCALAPPDATA%\\Programs."""
    bases = [
        env.get("LOCALAPPDATA"),
        env.get("ProgramFiles"),
        env.get("ProgramFiles(x86)"),
        env.get("ProgramW6432"),
    ]
    for base in bases:
        if not base:
            continue
        for candidate in (os.path.join(base, stem + ".exe"), os.path.join(base, stem, stem + ".exe")):
            if os.path.isfile(candidate):
                return candidate
    return None


_FRIENDLY_APP_CANDIDATES: dict[str, tuple[str, ...]] = {
    "paint": ("mspaint", "Paint"),
    "пейнт": ("mspaint", "Paint"),
    "пэйнт": ("mspaint", "Paint"),
    "browser": ("msedge", "chrome", "firefox", "opera", "brave"),
    "браузер": ("msedge", "chrome", "firefox", "opera", "brave"),
    "google chrome": ("chrome",),
    "microsoft edge": ("msedge", "Microsoft Edge"),
    "edge": ("msedge", "Microsoft Edge"),
    "блокнот": ("notepad",),
    "калькулятор": ("calc",),
    "проводник": ("explorer",),
    "терминал": ("wt", "powershell", "cmd"),
}


def resolve_open(name: str, *, env: dict | None = None, home: str | None = None) -> OpenTarget | None:
    """Where `open "name"` would land, or None when nothing can be proven."""
    text = (name or "").strip()
    if not text or "\x00" in text or "://" in text:
        return None
    env = _environment(env, home)
    expanded = _expanduser(_expandvars(text, env), env)
    if os.path.isdir(expanded):
        return OpenTarget(FOLDER, expanded)
    if os.path.isfile(expanded):
        return OpenTarget(APP, expanded)

    candidates = _FRIENDLY_APP_CANDIDATES.get(text.casefold(), (text,))
    for candidate in candidates:
        stem = candidate
        for suffix in (".exe", ".lnk"):
            if stem.lower().endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        app_path = _app_paths(stem) or _app_paths(candidate)
        if app_path:
            return OpenTarget(APP, app_path)
        found = shutil.which(candidate) or shutil.which(stem + ".exe")
        if found:
            return OpenTarget(APP, found)
        shortcut = _start_menu_match(stem, env)
        if shortcut:
            return OpenTarget(APP, shortcut)
        installed = _install_folder_match(stem, env)
        if installed:
            return OpenTarget(APP, installed)
    return None


def _shell32():
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = ctypes.c_size_t
    return shell32


def open_target(target: OpenTarget, *, activate: bool = True) -> str | None:
    """Launch `target`; returns an error code, or None on success.

    A folder always ends up in Explorer, which brings itself forward even with
    SW_SHOWNOACTIVATE; background mode therefore cannot fully suppress that
    one activation."""
    if sys.platform != "win32":
        return OPEN_UNSUPPORTED
    try:
        shell32 = _shell32()
        # A path, not a command line: ShellExecute never parses shell metacharacters.
        result = shell32.ShellExecuteW(
            None,
            None,
            target.path,
            None,
            None,
            SW_SHOW if activate else SW_SHOWNOACTIVATE,
        )
    except Exception:
        return OPEN_FAILED
    return None if result > 32 else OPEN_FAILED


def execute_open(name: str, *, activate: bool = True, env: dict | None = None, home: str | None = None) -> tuple[str | None, str | None]:
    """(kind, error code): kind is APP/FOLDER, code is None on success."""
    target = resolve_open(name, env=env, home=home)
    if target is None:
        return None, OPEN_NOT_FOUND
    return target.kind, open_target(target, activate=activate)
