"""Unit tests for hard-suite fixture generators and artifact validators."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("test_hard_suite", ROOT / "scripts" / "test_hard_suite.py")
HS = importlib.util.module_from_spec(SPEC)
sys.modules["test_hard_suite"] = HS
assert SPEC.loader is not None
SPEC.loader.exec_module(HS)


def test_refuses_low_space_drives(tmp_path: Path):
    with pytest.raises(ValueError):
        HS.prepare_sandbox(Path(r"C:\Temp\FreefallBad"))
    with pytest.raises(ValueError):
        HS.prepare_sandbox(Path(r"E:\Temp\FreefallBad"))


def test_merge_mixed_csv_utf8_and_cp1251(tmp_path: Path):
    (tmp_path / "a.csv").write_text("Категория;Сумма\nА;100\nБ;200\n", encoding="utf-8-sig")
    (tmp_path / "b.csv").write_bytes("Категория,Сумма\nА,50\nВ,150\n".encode("cp1251"))
    agg = HS.merge_mixed_csvs(tmp_path)
    assert agg["rows_read"] == 4
    assert agg["grand_total"] == 500.0
    assert agg["categories"]["А"] == 150.0


def test_minimal_pcap_header(tmp_path: Path):
    pcap = tmp_path / "demo.pcap"
    HS._write_minimal_pcapng(pcap)
    data = pcap.read_bytes()
    assert data[:4] == b"\xd4\xc3\xb2\xa1"  # little-endian libpcap magic
    assert b"GET /freefall-test HTTP/1.1" in data


def test_validate_7z_missing_archive(tmp_path: Path):
    ok, msg = HS.validate_7z_archive(Path(r"C:\Program Files\7-Zip\7z.exe"), tmp_path / "missing.7z")
    assert not ok
    assert "missing" in msg
