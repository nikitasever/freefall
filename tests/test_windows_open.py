"""Windows `open`: name resolution and launch, tested on any host.

The Win32 calls themselves are skipped here (they need a desktop session);
what is pinned down is the resolution order, the fail-closed refusals and the
executor's contract — that live mode launches and reports, dry-run only
resolves, and macOS keeps delegating to the app client.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall.act import executor as executor_mod
from freefall.act import open_win
from freefall.act.executor import Executor, ExecResult
from freefall.clock import SessionClock
from freefall.commands import parse_line


def test_expanduser_uses_the_given_home():
    expanded = open_win._expanduser("~/Projects", {"USERPROFILE": r"C:\Users\me"})
    assert expanded.startswith(r"C:\Users\me") and expanded.endswith("Projects")
    assert open_win._expanduser("~", {"HOME": "/home/me"}) == "/home/me"
    assert open_win._expanduser("Projects", {"HOME": "/home/me"}) == "Projects"


def test_expandvars_reads_the_given_environment():
    assert open_win._expandvars(r"%LOCALAPPDATA%\Tools", {"LOCALAPPDATA": r"C:\Users\me\AppData\Local"}) == r"C:\Users\me\AppData\Local\Tools"
    assert open_win._expandvars("$HOME/x", {"HOME": "/home/me"}) == "/home/me/x"
    assert open_win._expandvars("%MISSING%", {}) == "%MISSING%"


def test_resolves_an_explicit_folder_and_file(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    document = tmp_path / "notes.txt"
    document.write_text("x", encoding="utf-8")
    env = {"PATH": ""}

    target = open_win.resolve_open(str(folder), env=env)
    assert (target.kind, target.path) == (open_win.FOLDER, str(folder))
    target = open_win.resolve_open(str(document), env=env)
    assert (target.kind, target.path) == (open_win.APP, str(document))


def test_a_real_folder_wins_over_a_same_named_app(tmp_path, monkeypatch):
    (tmp_path / "notepad").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(open_win.shutil, "which", lambda name: r"C:\Windows\notepad.exe")
    target = open_win.resolve_open("notepad", env={"PATH": ""})
    assert target is not None and target.kind == open_win.FOLDER and target.path.endswith("notepad")


def test_start_menu_shortcut_is_found(tmp_path):
    programs = tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Tools"
    programs.mkdir(parents=True)
    link = programs / "Calculator.lnk"
    link.write_bytes(b"")
    env = {"APPDATA": str(tmp_path), "ProgramData": str(tmp_path / "nope")}

    target = open_win.resolve_open("calculator", env=env)
    assert target is not None and target.path == str(link)


def test_registry_app_path_is_used(monkeypatch, tmp_path):
    installed = tmp_path / "Code.exe"
    installed.write_text("", encoding="utf-8")
    monkeypatch.setattr(open_win, "_app_paths", lambda name: str(installed) if name.casefold() == "code" else None)
    monkeypatch.setattr(open_win.shutil, "which", lambda name: None)
    target = open_win.resolve_open("Code", env={"PATH": ""})
    assert target is not None and target.path == str(installed)


def test_an_unknown_name_is_refused(monkeypatch):
    monkeypatch.setattr(open_win, "_app_paths", lambda name: None)
    monkeypatch.setattr(open_win.shutil, "which", lambda name: None)
    monkeypatch.setattr(open_win, "_start_menu_match", lambda stem, env: None)
    monkeypatch.setattr(open_win, "_install_folder_match", lambda stem, env: None)
    assert open_win.resolve_open("definitely-not-an-app", env={"PATH": ""}) is None


def test_empty_names_and_urls_are_not_opened():
    assert open_win.resolve_open("") is None
    assert open_win.resolve_open("https://example.invalid") is None
    assert open_win.resolve_open("https://example.invalid:443/x") is None


def test_launch_is_refused_outside_windows():
    target = open_win.OpenTarget(open_win.APP, "anything.exe")
    if sys.platform == "win32":
        pytest.skip("the real launcher is used on Windows")
    assert open_win.open_target(target) == open_win.OPEN_UNSUPPORTED


def test_live_open_on_windows_launches_and_reports(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(open_win, "execute_open", lambda name, activate=True: ("app", None))
    backend = _RecordingBackend()
    ex = Executor(backend, SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line('open "Calculator"'), None))

    assert res.error is None and res.injected and res.observed == {"open": "app"}
    assert backend.posted == []  # opening apps is not pointer input


def test_live_open_failure_is_reported_in_plain_words(monkeypatch):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(open_win, "execute_open", lambda name, activate=True: (None, "open_not_found"))
    ex = Executor(_RecordingBackend(), SessionClock(), live=True)

    res = asyncio.run(ex.execute(parse_line('open "Nonexistent App"'), None))

    assert res.error == "no app or folder by that name" and not res.injected


def test_dry_run_open_resolves_without_launching(monkeypatch, tmp_path):
    monkeypatch.setattr(executor_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(open_win, "resolve_open", lambda name, **kw: open_win.OpenTarget(open_win.FOLDER, str(tmp_path)))
    ex = Executor(_RecordingBackend(), SessionClock(), live=False)

    res = asyncio.run(ex.execute(parse_line('open "Downloads"'), None))

    assert res.error is None and not res.injected and not res.posted_t
    monkeypatch.setattr(open_win, "resolve_open", lambda name, **kw: None)
    assert asyncio.run(ex.execute(parse_line('open "Downloads"'), None)).error == "no app or folder by that name"


def test_live_open_outside_windows_still_needs_the_app_client():
    if sys.platform == "win32":
        pytest.skip("this is the macOS/Linux behaviour")
    ex = Executor(_RecordingBackend(), SessionClock(), live=True)
    assert asyncio.run(ex.execute(parse_line('open "Safari"'), None)).error == "open needs the Freefall app client"
    # Dry-run keeps accepting the line, exactly as before.
    dry = Executor(_RecordingBackend(), SessionClock(), live=False)
    assert asyncio.run(dry.execute(parse_line('open "Safari"'), None)).error is None


class _RecordingBackend:
    """Stands in for SendInput: records what would have been posted."""

    name = "recording"

    def __init__(self):
        self.posted = []

    def post(self, event):
        self.posted.append(event)
