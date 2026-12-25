"""Signed release packager, verifier, and isolated rollback smoke test for Freefall v66.

Matches the exact cryptographic contract used by `scripts/setup22.py` and
`scripts/channel66.py` (Ed25519 over ``Freefall/Windows/x64\\n{build}\\n{sha256}\\n``).
Never commits or bundles private keys, `.venv`, `Results`, `Photos`, `.env`, or SQLite files.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import channel66  # noqa: E402
import setup22  # noqa: E402

SKIP_DIRS = {
    ".git",
    ".venv",
    ".scratch",
    "__pycache__",
    "results",
    "photos",
    "runs",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    "legacy",
}
SKIP_SUFFIXES = {".pyc", ".pyo", ".sqlite", ".sqlite-wal", ".sqlite-shm", ".tmp", ".part"}
SKIP_NAMES = {".env", ".env.local", "publisher53.key", "files35.json", "freefall_windows_test_report.md"}
KEEP_TARGET_FILES = {
    "clients/target/release/freefall-windows.exe",
}
MODULAR_UI_FILES = (
    "scripts/ui/ui-settings.ps1",
    "scripts/ui/ui-xaml.ps1",
    "scripts/ui/ui-i18n.ps1",
    "scripts/ui/ui-events.ps1",
)


def _should_skip(rel_parts: tuple[str, ...]) -> bool:
    rel_posix = "/".join(rel_parts).casefold()
    if len(rel_parts) >= 2 and rel_parts[0].casefold() == "clients" and rel_parts[1].casefold() == "target":
        return rel_posix not in KEEP_TARGET_FILES
    if any(p.casefold() in SKIP_DIRS for p in rel_parts[:-1]):
        return True
    name = rel_parts[-1]
    lower = name.casefold()
    if lower in SKIP_NAMES or lower in SKIP_DIRS:
        return True
    if any(lower.endswith(sfx) for sfx in SKIP_SUFFIXES):
        return True
    return False


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def keygen(out_dir: Path) -> dict:
    """Generate an Ed25519 publisher keypair (`publisher53.key` + `publisher53.pub`)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    priv_path = out_dir / "publisher53.key"
    pub_path = out_dir / "publisher53.pub"
    if priv_path.exists() or pub_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing key files in {out_dir}")
    priv = Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    priv_raw = priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    priv_path.write_text(priv_raw.hex(), encoding="ascii")
    pub_path.write_text(pub_raw.hex(), encoding="ascii")
    return {
        "private_key": str(priv_path),
        "public_key": str(pub_path),
        "fingerprint_sha256": hashlib.sha256(pub_raw).hexdigest(),
    }


def _load_private_key(path: Path) -> Ed25519PrivateKey:
    raw = bytes.fromhex(path.read_text(encoding="ascii").strip())
    if len(raw) != 32:
        raise ValueError("Ed25519 private key must be 64 hexadecimal digits")
    return Ed25519PrivateKey.from_private_bytes(raw)


def sign_manifest(build: int, archive_sha256: str, private_key_path: Path) -> dict:
    priv = _load_private_key(private_key_path)
    sig = priv.sign(setup22.update_message(build, archive_sha256)).hex()
    return {"build": build, "sha256": archive_sha256, "signature": sig}


def pack(
    source_dir: Path,
    build: int,
    out_dir: Path,
    *,
    private_key_path: Path | None = None,
    root_folder: str | None = None,
    runtime_dir: Path | None = None,
    allow_source_only: bool = False,
    without_playwright: bool = False,
) -> dict:
    """Create deterministic `Freefall-{build}.zip` with `files35.json`, `SHA256SUMS.txt`, and optional `latest.json`."""
    if type(build) is not int or build < 1:
        raise ValueError("Build number must be a positive integer")
    source_dir = source_dir.resolve()
    if not source_dir.is_dir():
        raise FileNotFoundError(source_dir)
    major = build // 100 if build >= 100 else build
    top = root_folder or f"Freefall-v{major}"
    if not re.fullmatch(r"Freefall-v[0-9]{2,3}", top):
        raise ValueError(f"Invalid archive root folder name: {top}")

    # Guard modular UI completeness before packaging
    launcher = source_dir / "scripts/freefall-windows.ps1"
    if launcher.is_file() and "ui-settings.ps1" in launcher.read_text("utf-8-sig", errors="ignore"):
        for ui_mod in MODULAR_UI_FILES:
            if not (source_dir / ui_mod).is_file():
                raise ValueError(f"Missing required UI submodule: {ui_mod}")

    has_source_runtime = (source_dir / "runtime/python.exe").is_file()
    if runtime_dir is not None:
        runtime_dir = runtime_dir.resolve()
        if not (runtime_dir / "python.exe").is_file():
            raise FileNotFoundError(runtime_dir / "python.exe")
    elif not has_source_runtime and not allow_source_only:
        raise FileNotFoundError(
            "Embedded runtime/python.exe not found; pass --runtime <dir> or --allow-source-only."
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    archive_path = out_dir / f"Freefall-{build}.zip"
    file_hashes: dict[str, str] = {}
    build_bytes = f"{build}\n".encode("ascii")

    entries: list[tuple[str, Path]] = []
    for p in sorted(source_dir.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(source_dir).parts
        if _should_skip(rel_parts):
            continue
        if runtime_dir is not None and rel_parts[0].casefold() == "runtime":
            continue
        if rel_parts == ("BUILD.txt",):
            continue
        entries.append((p.relative_to(source_dir).as_posix(), p))
    if runtime_dir is not None:
        for p in sorted(runtime_dir.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(runtime_dir).parts
            if any(part.casefold() in {"__pycache__", ".pytest_cache"} for part in rel_parts):
                continue
            if without_playwright and any(part.casefold() in {"playwright", "playwright-1.62.0.dist-info"} for part in rel_parts):
                continue
            if p.suffix.casefold() in {".pyc", ".pyo"}:
                continue
            entries.append(("runtime/" + p.relative_to(runtime_dir).as_posix(), p))

    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        zi = zipfile.ZipInfo(f"{top}/BUILD.txt", date_time=(2026, 1, 1, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi, build_bytes)
        file_hashes["BUILD.txt"] = hashlib.sha256(build_bytes).hexdigest()
        for rel_posix, disk_path in entries:
            data = disk_path.read_bytes()
            file_hashes[rel_posix] = hashlib.sha256(data).hexdigest()
            zi = zipfile.ZipInfo(f"{top}/{rel_posix}", date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
        manifest_bytes = json.dumps(file_hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
        zi = zipfile.ZipInfo(f"{top}/files35.json", date_time=(2026, 1, 1, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi, manifest_bytes)

    digest = sha256_file(archive_path)
    sums_path = out_dir / "SHA256SUMS.txt"
    sums_path.write_text(f"{digest}  {archive_path.name}\n", encoding="ascii")

    result = {
        "archive": str(archive_path),
        "build": build,
        "files_count": len(file_hashes),
        "size_bytes": archive_path.stat().st_size,
        "sha256": digest,
        "sha256sums": str(sums_path),
    }
    if private_key_path is not None:
        latest = sign_manifest(build, digest, private_key_path)
        latest_path = out_dir / "latest.json"
        latest_path.write_text(json.dumps(latest, indent=2) + "\n", encoding="utf-8")
        result["latest_json"] = str(latest_path)
    return result


def verify_feed(feed_dir: Path, pub_key_path: Path) -> dict:
    """Verify `latest.json` signature, archive SHA-256, `unpack()` safety, and `verify_tree()`."""
    latest_path = feed_dir / "latest.json"
    info = json.loads(latest_path.read_text(encoding="utf-8"))
    build = info["build"]
    archive_path = feed_dir / f"Freefall-{build}.zip"
    if not archive_path.is_file():
        raise FileNotFoundError(archive_path)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        home = Path(td)
        (home / "publisher53.pub").write_text(pub_key_path.read_text("ascii").strip(), encoding="ascii")
        setup22.check_signature(home, info)
        actual_sha = sha256_file(archive_path)
        if actual_sha != info["sha256"]:
            raise ValueError(f"SHA-256 mismatch: expected {info['sha256']}, got {actual_sha}")
        extract = home / "extract"
        extract.mkdir()
        unpacked_build = setup22.unpack(archive_path, extract, expected=build)
        if unpacked_build >= 3501:
            setup22.verify_tree(extract)
        return {"ok": True, "build": unpacked_build, "sha256": actual_sha, "verified_signature": True}


def _make_minimal_payload(root: Path, marker: str) -> None:
    (root / "scripts/ui").mkdir(parents=True, exist_ok=True)
    (root / "runtime").mkdir(parents=True, exist_ok=True)
    (root / "clients/target/release").mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text("[project]\nname='freefall'\n", encoding="utf-8")
    (root / "runtime/python.exe").write_bytes(b"PY")
    (root / "clients/target/release/freefall-windows.exe").write_bytes(b"EXE")
    (root / "scripts/start-local.ps1").write_text(f"# {marker}\n", encoding="utf-8")
    (root / "scripts/setup22.py").write_text(f"# {marker}\n", encoding="utf-8")
    (root / "scripts/freefall-windows.ps1").write_text('. (Join-Path $script:uiDir "ui-settings.ps1")\n', encoding="utf-8")
    for ui_mod in MODULAR_UI_FILES:
        (root / ui_mod).write_text(f"# {ui_mod} {marker}\n", encoding="utf-8")


def smoke() -> dict:
    """Isolated keygen -> pack -> install -> signed refresh -> update -> tamper reject -> rollback."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        base = Path(td)
        keys = keygen(base / "keys")
        priv = Path(keys["private_key"])
        pub = Path(keys["public_key"])

        payload1 = base / "p1"
        payload2 = base / "p2"
        _make_minimal_payload(payload1, "v6601")
        _make_minimal_payload(payload2, "v6602")

        p1 = pack(payload1, 6601, base / "feed1", private_key_path=priv)
        p2 = pack(payload2, 6602, base / "feed2", private_key_path=priv)
        v1 = verify_feed(base / "feed1", pub)
        v2 = verify_feed(base / "feed2", pub)

        home = base / "Freefall66"
        (home / "Updates").mkdir(parents=True)
        (home / "publisher53.pub").write_text(pub.read_text("ascii"), encoding="ascii")
        (home / "Updates/source.txt").write_text("https://releases.example.org/freefall", encoding="utf-8")

        orig_prepare = setup22.prepare
        try:
            setup22.prepare = lambda folder, report: None
            setup22.install(home, Path(p1["archive"]), True, lambda msg: None)
            first_state = setup22.read_state(home)
            assert first_state["version"] == 6601

            # Feed refresh via channel66.refresh (HTTPS contract, stubbed opener)
            feed2 = base / "feed2"
            def _open_feed(url: str, timeout: int = 5):
                name = url.rsplit("/", 1)[-1]
                return io.BytesIO((feed2 / name).read_bytes())

            assert channel66.refresh(home, first_state, setup22.check_signature, _open_feed) is True
            assert setup22.update(home, lambda msg: None) is True
            after_update = setup22.read_state(home)
            assert after_update["version"] == 6602

            # Tampered signature rejection
            bad_info = json.loads((feed2 / "latest.json").read_text("utf-8"))
            bad_info["signature"] = "00" * 64
            sig_rejected = False
            try:
                setup22.check_signature(home, bad_info)
            except ValueError:
                sig_rejected = True
            assert sig_rejected

            # Tampered archive SHA-256 rejection
            (home / "Updates/Freefall-6602.zip").write_bytes(b"corrupted")
            (home / "Updates/latest.json").write_text(
                json.dumps(dict(build=6603, sha256=p2["sha256"], signature=sign_manifest(6603, p2["sha256"], priv)["signature"])),
                encoding="utf-8",
            )
            sha_rejected = False
            try:
                setup22.update(home, lambda msg: None)
            except (ValueError, FileNotFoundError):
                sha_rejected = True
            assert sha_rejected

            # Rollback back to 6601
            setup22.rollback(home)
            rolled = setup22.read_state(home)
            assert rolled["version"] == 6601 and rolled["current"] == first_state["current"]
            assert rolled["auto"] is False
        finally:
            setup22.prepare = orig_prepare

        return {
            "ok": True,
            "fingerprint_sha256": keys["fingerprint_sha256"],
            "verify_6601": v1["ok"],
            "verify_6602": v2["ok"],
            "install_version": first_state["version"],
            "updated_version": after_update["version"],
            "tampered_signature_rejected": sig_rejected,
            "tampered_sha_rejected": sha_rejected,
            "rolled_back_version": rolled["version"],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freefall signed release feed packager and verifier.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_kg = sub.add_parser("keygen", help="Generate Ed25519 publisher keypair.")
    p_kg.add_argument("--out-dir", type=Path, required=True)

    p_pk = sub.add_parser("pack", help="Pack reproducible release ZIP with files35.json and optional signed latest.json.")
    p_pk.add_argument("--source", type=Path, required=True)
    p_pk.add_argument("--build", type=int, required=True)
    p_pk.add_argument("--out-dir", type=Path, required=True)
    p_pk.add_argument("--key", type=Path, default=None)
    p_pk.add_argument("--runtime", type=Path, default=None, help="Optional embedded runtime/ directory to merge.")
    p_pk.add_argument("--allow-source-only", action="store_true", help="Allow packing without runtime/python.exe.")
    p_pk.add_argument("--without-playwright", action="store_true", help="Exclude optional Playwright browser bundle (~103 MB).")

    p_vf = sub.add_parser("verify", help="Verify signed release feed.")
    p_vf.add_argument("--feed-dir", type=Path, required=True)
    p_vf.add_argument("--pub-key", type=Path, required=True)

    sub.add_parser("smoke", help="Run isolated keygen/pack/install/update/tamper/rollback smoke test.")

    args = parser.parse_args(argv)
    if args.cmd == "keygen":
        print(json.dumps(keygen(args.out_dir), indent=2))
    elif args.cmd == "pack":
        print(json.dumps(
            pack(
                args.source,
                args.build,
                args.out_dir,
                private_key_path=args.key,
                runtime_dir=args.runtime,
                allow_source_only=args.allow_source_only,
                without_playwright=args.without_playwright,
            ),
            indent=2,
        ))
    elif args.cmd == "verify":
        print(json.dumps(verify_feed(args.feed_dir, args.pub_key), indent=2))
    elif args.cmd == "smoke":
        print(json.dumps(smoke(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
