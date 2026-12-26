"""ChatGPT/Codex provider on Windows: discovery trust and shim launching.

The Win32 security calls need a desktop session; what is pinned here is the
routing (win_trust owns the decision on Windows), the Windows candidate
folders and environment, and the .cmd shim wrapper.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall.providers import chatgpt
from freefall.providers import win_trust


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(chatgpt, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(win_trust, "sys", SimpleNamespace(platform="win32"))
    return monkeypatch


def make_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("codex", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_discovery_uses_the_dacl_check_on_windows(windows):
    windows.setattr(win_trust, "trusted", lambda path: True)
    tmp = Path(tempfile.mkdtemp())
    exe = make_exe(tmp / "codex.exe")

    assert chatgpt.find_codex(None, env={"PATH": str(tmp)}, home=tmp / "nobody") == str(exe)


def test_an_untrusted_binary_is_still_refused(windows):
    windows.setattr(win_trust, "trusted", lambda path: False)
    tmp = Path(tempfile.mkdtemp())
    exe = make_exe(tmp / "codex.exe")

    assert chatgpt.trusted_executable(exe) is None
    assert chatgpt.find_codex(SimpleNamespace(codex_bin=str(exe)), env={}, home=tmp) is None


def test_relative_and_empty_path_entries_are_still_skipped(windows):
    windows.setattr(win_trust, "trusted", lambda path: True)
    tmp = Path(tempfile.mkdtemp())
    planted = make_exe(tmp / "work" / "codex.cmd")
    assert chatgpt.find_codex(SimpleNamespace(codex_bin=str(planted)), env={}, home=tmp) == str(planted)
    for path in ["codex", "./codex", str(planted.parent)]:
        assert chatgpt.find_codex(SimpleNamespace(codex_bin=path), env={}, home=tmp) is None, path


def test_cmd_shim_runs_through_cmd_exe(windows, monkeypatch):
    monkeypatch.setenv("COMSPEC", r"C:\Windows\system32\cmd.exe")

    assert chatgpt._spawn_argv(r"C:\npm\codex.cmd", ["app-server"]) == [
        r"C:\Windows\system32\cmd.exe", "/d", "/c", r"C:\npm\codex.cmd", "app-server"]
    assert chatgpt._spawn_argv(r"C:\tools\codex.exe", ["app-server"]) == [
        r"C:\tools\codex.exe", "app-server"]


def test_child_env_keeps_windows_system_variables_and_drops_keys(windows, tmp_path):
    env = {"SystemRoot": r"C:\Windows", "OPENAI_API_KEY": "secret", "USERPROFILE": r"C:\Users\me"}
    out = chatgpt.child_env(r"C:\tools\codex.exe", env=env, home=tmp_path)

    assert out["SystemRoot"] == r"C:\Windows" and out["USERPROFILE"] == r"C:\Users\me"
    assert "OPENAI_API_KEY" not in out


def test_windows_candidates_include_npm_and_programs_folders(windows, monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", r"C:\Users\me\AppData\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\me\AppData\Local")
    dirs = chatgpt._candidate_dirs(tmp_path)
    assert os.path.join(r"C:\Users\me\AppData\Roaming", "npm") in dirs
    assert os.path.join(r"C:\Users\me\AppData\Local", "Programs", "codex") in dirs


def test_write_mask_marks_replaceable_access():
    assert win_trust._write_mask_grants(0x00040000)  # FILE_WRITE_DAC
    assert win_trust._write_mask_grants(0x00000002)  # FILE_ADD_FILE
    assert win_trust._write_mask_grants(0x00000004)  # FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY
    assert win_trust._write_mask_grants(0x00000010)  # FILE_WRITE_EA
    assert win_trust._write_mask_grants(0x00000040)  # FILE_DELETE_CHILD
    assert win_trust._write_mask_grants(0x00000100)  # FILE_WRITE_ATTRIBUTES
    assert win_trust._write_mask_grants(0x00010000)  # DELETE
    assert win_trust._write_mask_grants(0x40000000)  # GENERIC_WRITE
    assert not win_trust._write_mask_grants(0x00020088)  # read + execute only


def test_aces_are_safe_only_when_nobody_else_can_write():
    user = "S-1-5-21-1"
    assert win_trust._aces_safe([(user, 0x40000, True)], user)
    assert win_trust._aces_safe([("S-1-5-32-544", 0x80000, True)], user)
    assert not win_trust._aces_safe([("S-1-1-0", 0x2, True)], user)  # Everyone can add files
    assert not win_trust._aces_safe(None, user)  # NULL DACL = full access


def test_acl_header_and_untrusted_write_ace_are_parsed_correctly():
    assert win_trust._ACL_HEADER.AclSize.offset == 2
    assert win_trust._ACL_HEADER.AceCount.offset == 4
    # ACL revision 2, one ACCESS_ALLOWED_ACE granting FILE_WRITE_DATA to Everyone.
    everyone_sid = bytes([1, 1, 0, 0, 0, 0, 0, 1]) + (0).to_bytes(4, "little")
    ace = bytes([0, 0]) + (8 + len(everyone_sid)).to_bytes(2, "little")
    ace += (0x2).to_bytes(4, "little") + everyone_sid
    acl = bytes([2, 0]) + (8 + len(ace)).to_bytes(2, "little") + (1).to_bytes(2, "little")
    acl += b"\x00\x00" + ace

    parsed = win_trust._parse_aces(acl)

    assert parsed == [("S-1-1-0", 0x2, True)]
    assert not win_trust._aces_safe(parsed, "S-1-5-21-1")


def test_malformed_acl_fails_closed():
    assert win_trust._parse_aces(b"\x02\x00\x02\x00\x01\x00\x00\x00") is None
    assert not win_trust._aces_safe(win_trust._parse_aces(b"\x02\x00\x02\x00\x01\x00\x00\x00"), None)


def test_trusted_requires_a_trusted_owner(windows, monkeypatch):
    monkeypatch.setattr(win_trust, "inspect", lambda path: ("S-1-5-21-1", []))
    monkeypatch.setattr(win_trust, "current_user_sid", lambda: "S-1-5-21-1")
    assert win_trust.trusted("C:\\tools\\codex.exe")

    monkeypatch.setattr(win_trust, "inspect", lambda path: ("S-1-5-21-2", []))
    assert not win_trust.trusted("C:\\tools\\codex.exe")

    monkeypatch.setattr(win_trust, "inspect", lambda path: None)
    assert not win_trust.trusted("C:\\tools\\codex.exe")


@pytest.mark.skipif(sys.platform != "win32", reason="requires real Windows ACL APIs")
def test_real_windows_acl_inspection_accepts_the_user_profile():
    home = Path.home()
    user_sid = win_trust.current_user_sid()
    info = win_trust.inspect(home)

    assert user_sid
    assert info is not None and info[1] is not None
    assert info[0] in {user_sid, win_trust.ADMINS_SID, win_trust.SYSTEM_SID}
    assert win_trust.trusted(home)


@pytest.mark.skipif(sys.platform != "win32", reason="requires cmd.exe")
def test_real_cmd_shim_launch_uses_the_trimmed_child_environment(tmp_path, monkeypatch):
    shim = tmp_path / "codex.cmd"
    shim.write_text(
        "@echo off\r\nif defined OPENAI_API_KEY exit /b 9\r\necho shim-ok\r\n",
        encoding="utf-8",
    )
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    monkeypatch.setenv("COMSPEC", os.path.join(system_root, "System32", "cmd.exe"))
    env = chatgpt.child_env(
        str(shim),
        env={**os.environ, "OPENAI_API_KEY": "must-not-reach-child"},
        home=tmp_path,
    )
    argv = chatgpt._spawn_argv(str(shim), ["app-server"])

    result = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=10)

    assert result.returncode == 0, result.stderr
    assert "shim-ok" in result.stdout
    assert "OPENAI_API_KEY" not in env


def test_doctor_reports_untrusted_codex_separately_from_missing(windows, tmp_path):
    from freefall import cli
    from freefall.config import Config

    windows.setattr(win_trust, "trusted", lambda path: False)
    exe = make_exe(tmp_path / "codex.cmd")
    cfg = Config(provider="chatgpt:")
    cfg.codex_bin = str(exe)

    line, fix = cli.chatgpt_plan_check(cfg)
    assert "untrusted" in line and str(exe) in line
    assert fix is not None and "trust" in fix


def test_windows_prefers_cmd_over_posix_shim_and_includes_trusted_node(windows, monkeypatch, tmp_path):
    assert chatgpt._codex_names() == ["codex.exe", "codex.cmd", "codex"]
    windows.setattr(win_trust, "trusted", lambda path: True)
    node_dir = tmp_path / "nodebin"
    node_dir.mkdir()
    node_exe = node_dir / "node.exe"
    node_exe.write_bytes(b"")
    shim = tmp_path / "codex.cmd"
    shim.write_text("@echo off\r\n")
    monkeypatch.setattr("shutil.which", lambda name, path=None: str(node_exe) if name == "node" else None)
    env = chatgpt.child_env(str(shim), env={"PATH": str(node_dir), "SystemRoot": r"C:\Windows"})
    assert str(node_dir) in env["PATH"].split(os.pathsep)
