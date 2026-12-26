"""Persistent SQLite session store with Windows DPAPI secret sealing & TLS prewarming.

Mirrors Skydive's `skydive.sqlite3` + `DPAPI` + session pre-reservation pattern,
adapted cleanly for Freefall's Python runtime with zero external dependencies.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import socket
import sqlite3
import ssl
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .redact import redact

_DPAPI_MAGIC = b"DPAPI1"
_RAW_MAGIC = b"RAW001"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _make_blob(data: bytes) -> tuple[_DATA_BLOB, Any]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    return blob, buf


def dpapi_protect(data: bytes) -> bytes:
    """Seal bytes using Windows DPAPI (CurrentUser scope). Falls back on non-Windows."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("dpapi_protect expects bytes")
    raw = bytes(data)
    if sys.platform != "win32":
        return _RAW_MAGIC + raw
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob, _in_buf = _make_blob(raw)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "FreefallState",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData failed")
    try:
        return _DPAPI_MAGIC + ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect(blob: bytes) -> bytes:
    """Unseal bytes created by `dpapi_protect`."""
    if not isinstance(blob, (bytes, bytearray)):
        raise TypeError("dpapi_unprotect expects bytes")
    data = bytes(blob)
    if data.startswith(_RAW_MAGIC):
        if sys.platform == "win32":
            raise ValueError("refusing unencrypted RAW secret blob on Windows")
        return data[len(_RAW_MAGIC):]
    if not data.startswith(_DPAPI_MAGIC):
        raise ValueError("unknown secret blob header")
    if sys.platform != "win32":
        raise RuntimeError("DPAPI blobs can only be decrypted on Windows")
    payload = data[len(_DPAPI_MAGIC):]
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob, _in_buf = _make_blob(payload)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL,
    ended_at REAL,
    summary_json TEXT
);
CREATE TABLE IF NOT EXISTS history_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_session ON history_entries(session_id, id);
CREATE TABLE IF NOT EXISTS encrypted_secrets (
    key TEXT PRIMARY KEY,
    blob BLOB NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS context_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    steering_rev INTEGER NOT NULL DEFAULT 0,
    last_app TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ckpt_session ON context_checkpoints(session_id, id);
"""


class SessionStore:
    """Thread-safe local SQLite state store for sessions, history, checkpoints, and DPAPI secrets."""

    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, timeout=5.0, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute("PRAGMA busy_timeout=5000")
        except sqlite3.Error:
            pass
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def start_session(self, session_id: str, *, mode: str = "", provider: str = "", ts: float | None = None) -> None:
        now = time.time() if ts is None else float(ts)
        self._db.execute(
            "INSERT OR REPLACE INTO sessions(id, mode, provider, started_at) VALUES (?, ?, ?, ?)",
            (str(session_id), str(mode), str(provider), now),
        )
        self._db.commit()

    def end_session(self, session_id: str, summary: dict[str, Any] | None = None, ts: float | None = None) -> None:
        now = time.time() if ts is None else float(ts)
        payload = json.dumps(summary, ensure_ascii=False) if summary is not None else None
        self._db.execute(
            "UPDATE sessions SET ended_at = ?, summary_json = ? WHERE id = ?",
            (now, payload, str(session_id)),
        )
        self._db.commit()

    def append_history(self, session_id: str, role: str, text: str, ts: float | None = None) -> None:
        now = time.time() if ts is None else float(ts)
        safe = redact(str(text))[:4000]
        if not safe:
            return
        self._db.execute(
            "INSERT INTO history_entries(session_id, role, text, ts) VALUES (?, ?, ?, ?)",
            (str(session_id), str(role), safe, now),
        )
        self._db.commit()

    def recent_history(self, session_id: str | None = None, *, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(500, int(limit)))
        if session_id is not None:
            rows = self._db.execute(
                "SELECT session_id, role, text, ts FROM history_entries WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (str(session_id), lim),
            ).fetchall()
        else:
            rows = self._db.execute(
                "SELECT session_id, role, text, ts FROM history_entries ORDER BY id DESC LIMIT ?",
                (lim,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def save_checkpoint(
        self,
        session_id: str,
        *,
        seq: int = 0,
        steering_rev: int = 0,
        last_app: str = "",
        note: str = "",
        ts: float | None = None,
    ) -> None:
        now = time.time() if ts is None else float(ts)
        self._db.execute(
            "INSERT INTO context_checkpoints(session_id, seq, steering_rev, last_app, note, ts) VALUES (?, ?, ?, ?, ?, ?)",
            (str(session_id), int(seq), int(steering_rev), str(last_app)[:120], redact(str(note))[:500], now),
        )
        self._db.commit()

    def last_checkpoint(self, session_id: str | None = None) -> dict[str, Any] | None:
        if session_id is not None:
            row = self._db.execute(
                "SELECT session_id, seq, steering_rev, last_app, note, ts FROM context_checkpoints WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (str(session_id),),
            ).fetchone()
        else:
            row = self._db.execute(
                "SELECT session_id, seq, steering_rev, last_app, note, ts FROM context_checkpoints ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row is not None else None

    def put_secret(self, key: str, value: bytes, ts: float | None = None) -> None:
        now = time.time() if ts is None else float(ts)
        sealed = dpapi_protect(value)
        self._db.execute(
            "INSERT OR REPLACE INTO encrypted_secrets(key, blob, updated_at) VALUES (?, ?, ?)",
            (str(key), sealed, now),
        )
        self._db.commit()

    def get_secret(self, key: str) -> bytes | None:
        row = self._db.execute(
            "SELECT blob FROM encrypted_secrets WHERE key = ?",
            (str(key),),
        ).fetchone()
        if row is None:
            return None
        return dpapi_unprotect(bytes(row["blob"]))


DEFAULT_PREWARM_HOSTS = (
    "generativelanguage.googleapis.com",
    "openrouter.ai",
)


def _probe_tls(host: str, port: int = 443, timeout_s: float = 2.5) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=timeout_s) as sock:
            with ctx.wrap_socket(sock, server_hostname=host):
                pass
        return {"host": host, "ok": True, "ms": round((time.perf_counter() - t0) * 1000.0, 1)}
    except Exception as exc:
        return {"host": host, "ok": False, "error": type(exc).__name__, "ms": round((time.perf_counter() - t0) * 1000.0, 1)}


async def prewarm_tls(hosts: tuple[str, ...] = DEFAULT_PREWARM_HOSTS, timeout_s: float = 2.5) -> list[dict[str, Any]]:
    """Warm DNS + TLS handshake caches in parallel so the first live turn starts fast."""
    tasks = [asyncio.to_thread(_probe_tls, h, 443, timeout_s) for h in hosts]
    return list(await asyncio.gather(*tasks))
