"""Canonical domain registry for Freefall's versioned feature modules.

Freefall evolved rapidly through milestone-numbered modules (`foo10.py`..`foo66.py`).
All 92 versioned modules are actively imported by runtime code or test suites, so
renaming them wholesale would cause unnecessary churn and break external callers.

This registry provides a single, drift-tested architectural map:
- Group every versioned module into a clear functional domain.
- Designate canonical latest entrypoints for new code to extend.
- Prevent unindexed `foo67.py` sprawl (enforced by `tests/test_domains.py`).
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from types import ModuleType


@dataclass(frozen=True)
class DomainSpec:
    summary: str
    canonical: str
    modules: tuple[str, ...]


DOMAINS: dict[str, DomainSpec] = {
    "office_docs": DomainSpec(
        summary="Office COM automation, DPAPI checkpoints, safe Excel formulas, Word reports, and publishing.",
        canonical="freefall.office66",
        modules=(
            "freefall.office66",
            "freefall.office44",
            "freefall.sheet37",
            "freefall.report38",
            "freefall.dashboard48",
            "freefall.content48",
            "freefall.publish48",
            "freefall.design39",
            "freefall.drafts46",
            "freefall.file36",
            "freefall.live.word36",
        ),
    ),
    "paint_art": DomainSpec(
        summary="Procedural artwork, offline vector composition, flat-color fills, and Paint stroke execution.",
        canonical="freefall.atelier63",
        modules=(
            "freefall.atelier63",
            "freefall.art62",
            "freefall.art48",
            "freefall.color59",
            "freefall.ink59",
            "freefall.vector59",
            "freefall.paint_resume59",
            "freefall.illustration36",
            "freefall.objects31",
            "freefall.canvas49",
            "freefall.editor24",
            "freefall.along59",
        ),
    ),
    "studio_workflows": DomainSpec(
        summary="Supervised Studio jobs, Russian command grammar, and creative batch exports.",
        canonical="freefall.studio62",
        modules=(
            "freefall.studio62",
            "freefall.studio55",
            "freefall.studio45",
            "freefall.studio19",
            "freefall.conductor63",
            "freefall.tasks26",
            "freefall.project25",
            "freefall.continuity31",
        ),
    ),
    "live_voice": DomainSpec(
        summary="Incremental voice routing, duplex audio, conversation control, and local ASR/TTS.",
        canonical="freefall.live.intent36",
        modules=(
            "freefall.live.intent36",
            "freefall.live.side36",
            "freefall.audio.duplex65",
            "freefall.audio.vosk355",
            "freefall.flow64",
            "freefall.speech10",
            "freefall.talk21",
            "freefall.dialog50",
            "freefall.meter52",
            "freefall.live32",
            "freefall.everyday30",
        ),
    ),
    "parallel_orchestration": DomainSpec(
        summary="Unified multi-worker pools, HWND-bound parallel jobs, planning, and workspace tiling.",
        canonical="freefall.plan61",
        modules=(
            "freefall.plan61",
            "freefall.parallel59",
            "freefall.parallel23",
            "freefall.work54",
            "freefall.workspace59",
            "freefall.workspace27",
            "freefall.layout26",
            "freefall.goals13",
            "freefall.gemini59",
            "freefall.apps59",
            "freefall.executor59",
        ),
    ),
    "windows_control": DomainSpec(
        summary="Process-bound Win32/UIA control, local app launching, gestures, scrolling, and overlays.",
        canonical="freefall.desktop10",
        modules=(
            "freefall._win32",
            "freefall.desktop10",
            "freefall.background28",
            "freefall.control49",
            "freefall.universal59",
            "freefall.launch64",
            "freefall.autostart11",
            "freefall.gestures17",
            "freefall.act.motion54",
            "freefall.events355",
            "freefall.marker27",
            "freefall.steps12",
            "freefall.sections58",
        ),
    ),
    "vision_navigation": DomainSpec(
        summary="Visual goal planning, OCR, glyph classification, UIA discovery, and verified routes.",
        canonical="freefall.sight59",
        modules=(
            "freefall.sight59",
            "freefall.vision57",
            "freefall.visual56",
            "freefall.visual16",
            "freefall.map58",
            "freefall.route60",
            "freefall.routes58",
            "freefall.glyph60",
        ),
    ),
    "safety_limits_locale": DomainSpec(
        summary="Atomic API/Live usage budgets, localization, recovery checkpoints, and performance profiles.",
        canonical="freefall.limits66",
        modules=(
            "freefall.limits66",
            "freefall.locale66",
            "freefall.economy53",
            "freefall.speed355",
            "freefall.local35",
            "freefall.reliable41",
            "freefall.resume42",
            "freefall.restart43",
            "freefall.proof46",
            "freefall.autonomy29",
        ),
    ),
    "memory_and_dev": DomainSpec(
        summary="Local preference adaptation, workflow memory, IDE handoff, and multi-language build pipelines.",
        canonical="freefall.adapt51",
        modules=(
            "freefall.adapt51",
            "freefall.memory33",
            "freefall.learn20",
            "freefall.agents39",
            "freefall.build47",
            "freefall.pipeline40",
            "freefall.delivery40",
            "freefall.ide38",
        ),
    ),
}


def all_modules() -> tuple[str, ...]:
    """Return every registered versioned module path across all domains."""
    out: list[str] = []
    for spec in DOMAINS.values():
        out.extend(spec.modules)
    return tuple(out)


def find_domain(module_name: str) -> str:
    """Return the domain key owning `module_name`, or raise `KeyError`."""
    for domain, spec in DOMAINS.items():
        if module_name in spec.modules:
            return domain
    raise KeyError(f"Unregistered module: {module_name}")


def describe_domain(domain: str) -> DomainSpec:
    """Return the `DomainSpec` for a domain key, or raise `KeyError`."""
    if domain not in DOMAINS:
        raise KeyError(f"Unknown domain: {domain}")
    return DOMAINS[domain]


def load_canonical(domain: str) -> ModuleType:
    """Lazily import and return the canonical module for `domain`."""
    return importlib.import_module(describe_domain(domain).canonical)
