"""Drift guard for Freefall's versioned-module domain registry."""
from __future__ import annotations

import pathlib
import re

import pytest

from freefall import domains


def _disk_versioned_modules() -> set[str]:
    src_root = pathlib.Path(__file__).resolve().parents[1] / "src"
    pkg_root = src_root / "freefall"
    found: set[str] = set()
    for p in pkg_root.rglob("*.py"):
        if re.search(r"\d{2}$", p.stem):
            mod = ".".join(p.with_suffix("").relative_to(src_root).parts)
            found.add(mod)
    return found


def test_registry_covers_all_versioned_modules_without_drift():
    disk = _disk_versioned_modules()
    listed = domains.all_modules()
    assert len(listed) == len(set(listed)), "Duplicate module entry in domains.DOMAINS"
    registered = set(listed)
    missing = sorted(disk - registered)
    stale = sorted(registered - disk)
    assert not missing, f"Unregistered versioned modules: {missing}"
    assert not stale, f"Stale registry entries not on disk: {stale}"


def test_canonical_modules_belong_to_their_domains():
    for key, spec in domains.DOMAINS.items():
        assert spec.summary.strip()
        assert spec.canonical in spec.modules, f"{key}: canonical {spec.canonical} not in modules"
        assert domains.find_domain(spec.canonical) == key


def test_lookup_and_lazy_load():
    assert domains.find_domain("freefall.limits66") == "safety_limits_locale"
    mod = domains.load_canonical("safety_limits_locale")
    assert mod.__name__ == "freefall.limits66"
    with pytest.raises(KeyError):
        domains.find_domain("freefall.does_not_exist99")
    with pytest.raises(KeyError):
        domains.describe_domain("unknown_domain")
