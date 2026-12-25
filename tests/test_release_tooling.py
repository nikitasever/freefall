"""Tests for signed release packaging, feed verification, and modular UI archive guards."""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import release66  # noqa: E402
import setup22  # noqa: E402


def test_release66_smoke_end_to_end():
    res = release66.smoke()
    assert res["ok"] is True
    assert res["verify_6601"] is True
    assert res["verify_6602"] is True
    assert res["install_version"] == 6601
    assert res["updated_version"] == 6602
    assert res["tampered_signature_rejected"] is True
    assert res["tampered_sha_rejected"] is True
    assert res["rolled_back_version"] == 6601


def test_pack_rejects_missing_modular_ui_submodule(tmp_path):
    payload = tmp_path / "payload"
    release66._make_minimal_payload(payload, "v6602")
    (payload / "scripts/ui/ui-events.ps1").unlink()
    with pytest.raises(ValueError, match="ui-events.ps1"):
        release66.pack(payload, 6602, tmp_path / "out")


def test_unpack_rejects_missing_modular_ui_submodule(tmp_path):
    archive = tmp_path / "Freefall-6602.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("Freefall-v66/BUILD.txt", "6602")
        for name in (
            "scripts/start-local.ps1",
            "scripts/setup22.py",
            "clients/target/release/freefall-windows.exe",
            "pyproject.toml",
        ):
            z.writestr("Freefall-v66/" + name, "")
        z.writestr("Freefall-v66/scripts/freefall-windows.ps1", '. (Join-Path $script:uiDir "ui-settings.ps1")\n')
    target = tmp_path / "target"
    target.mkdir()
    with pytest.raises(ValueError, match="ui-settings.ps1"):
        setup22.unpack(archive, target, expected=6602)


def test_pack_excludes_secrets_and_artifacts(tmp_path):
    payload = tmp_path / "payload"
    release66._make_minimal_payload(payload, "v6602")
    (payload / ".env").write_text("GEMINI_API_KEY=secret", encoding="utf-8")
    (payload / "usage66.sqlite").write_bytes(b"db")
    (payload / "Results").mkdir()
    (payload / "Results/report.txt").write_text("local", encoding="utf-8")
    (payload / "Photos").mkdir()
    (payload / "Photos/private.jpg").write_bytes(b"jpg")
    res = release66.pack(payload, 6602, tmp_path / "out")
    with zipfile.ZipFile(res["archive"]) as z:
        names = set(z.namelist())
    assert not any(n.endswith((".env", ".sqlite", "report.txt", "private.jpg")) for n in names)
    assert "Freefall-v66/files35.json" in names
    assert "Freefall-v66/BUILD.txt" in names


def test_pack_excludes_cargo_junk_and_scratch(tmp_path):
    payload = tmp_path / "payload"
    release66._make_minimal_payload(payload, "v6602")
    (payload / "clients/target/release/deps").mkdir(parents=True)
    (payload / "clients/target/release/deps/big.rlib").write_bytes(b"R" * 1024)
    (payload / ".scratch").mkdir()
    (payload / ".scratch/old.zip").write_bytes(b"Z" * 1024)
    res = release66.pack(payload, 6602, tmp_path / "out")
    with zipfile.ZipFile(res["archive"]) as z:
        names = set(z.namelist())
    assert "Freefall-v66/clients/target/release/freefall-windows.exe" in names
    assert not any("big.rlib" in n or ".scratch" in n for n in names)
