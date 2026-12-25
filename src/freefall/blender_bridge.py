"""Safe native Blender (`bpy`) bridge for Freefall.

Instead of clicking blindly inside Blender's OpenGL viewport (which has only a
handful of UIA elements and fails across Russian/English menus), this module
runs deterministic preset operations or AST-validated `bpy` scripts through
Blender's headless CLI, verifies the resulting scene from ground-truth
`report.json` telemetry (objects, vertices, faces, files), and optionally
opens the verified `.blend` file in Blender's GUI.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import string
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .providers.base import Message, Provider

MAX_SCRIPT_BYTES = 65_536
ALLOWED_IMPORTS = frozenset({
    "bpy",
    "bmesh",
    "mathutils",
    "math",
    "random",
    "colorsys",
    "itertools",
    "functools",
    "collections",
    "typing",
})
FORBIDDEN_NAMES = frozenset({
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "exit",
    "quit",
    "help",
})
FORBIDDEN_ROOT_ATTRS = frozenset({
    "os",
    "subprocess",
    "sys",
    "shutil",
    "socket",
    "urllib",
    "requests",
    "http",
    "ctypes",
    "importlib",
    "pathlib",
    "winreg",
    "pickle",
    "marshal",
    "tempfile",
})
FORBIDDEN_BPY_OPS_GROUPS = frozenset({"script", "preferences"})
FORBIDDEN_BPY_OPS_CALLS = frozenset({
    "wm.open_mainfile",
    "wm.save_mainfile",
    "wm.save_as_mainfile",
    "wm.quit_blender",
    "wm.url_open",
    "wm.path_open",
    "wm.read_factory_settings",
    "wm.read_homefile",
    "wm.addon_install",
    "wm.addon_enable",
    "render.render",
})
FORBIDDEN_BPY_PATHS = frozenset({
    "bpy.utils.register_class",
    "bpy.utils.register_module",
    "bpy.utils.load_scripts",
    "bpy.app.handlers",
    "bpy.app.driver_namespace",
    "bpy.context.preferences",
    "bpy.ops.wm.quit_blender",
})

_BLENDER_MENTION = re.compile(r"\b(?:blender|блендер\w*|\.blend)\b", re.I)
_OPEN_ONLY = re.compile(
    r"^(?:(?:пожалуйста|плиз|плз|давай|сейчас|please|pls)[, ]+)?"
    r"(?:открой|откройте|запусти|запустить|open|launch)\s+"
    r"(?:приложение\s+|программу\s+)?(?:blender|блендер)"
    r"(?:\s+(?:пожалуйста|плиз|плз|please|pls))?[.!?]*$",
    re.I,
)
_EXPORT_GLB = re.compile(r"\b(?:glb|gltf|экспорт\w*\s+(?:в\s+)?glb)\b", re.I)
_RENDER_ASK = re.compile(r"\b(?:отрендер\w*|рендер\w*|render|превью|preview|сним\w*)\b", re.I)
_CLEAR_ASK = re.compile(
    r"\b(?:очисти\w*\s+сцен\w*|удали\w*\s+вс[её]|clear\s+(?:the\s+)?scene|delete\s+all|remove\s+all)\b",
    re.I,
)
_INSPECT_ASK = re.compile(
    r"\b(?:что\s+в\s+сцене|список\s+объект\w*|покажи\s+объект\w*|inspect\s+scene|list\s+objects|what\s+is\s+in\s+the\s+scene)\b",
    re.I,
)
_SUBSURF_ASK = re.compile(
    r"\b(?:сглад\w*|подраздел\w*|subsurf\w*|subdivi\w*|smooth\b)\b",
    re.I,
)

# Clauses that can safely be satisfied by deterministic Blender presets.
_DELETE_TARGETS: tuple[tuple[str, str], ...] = (
    (r"(?:куб\w*|cube)", "Cube"),
    (r"(?:обезьян\w*|сюзанн\w*|suzanne|monkey)", "Suzanne"),
    (r"(?:сфер\w*|шар\w*|sphere)", "Sphere"),
    (r"(?:цилиндр\w*|cylinder)", "Cylinder"),
    (r"(?:конус\w*|cone)", "Cone"),
    (r"(?:тор(?:ус|а|ом)?|пончик\w*|бублик\w*|torus)", "Torus"),
    (r"(?:плоскост\w*|plane)", "Plane"),
    (r"(?:ламп\w*|свет\w*|light)", "Light"),
    (r"(?:камер\w*|camera)", "Camera"),
)
_ADD_TARGETS: tuple[tuple[str, str, str], ...] = (
    (r"(?:обезьян\w*|сюзанн\w*|suzanne|monkey)", "monkey", "Suzanne"),
    (r"(?:икосфер\w*|icosphere)", "icosphere", "Icosphere"),
    (r"(?:сфер\w*|шар\w*|uv[\s_-]*sphere|sphere)", "sphere", "Sphere"),
    (r"(?:цилиндр\w*|cylinder)", "cylinder", "Cylinder"),
    (r"(?:конус\w*|cone)", "cone", "Cone"),
    (r"(?:тор(?:ус|а|ом)?|пончик\w*|бублик\w*|torus)", "torus", "Torus"),
    (r"(?:плоскост\w*|plane)", "plane", "Plane"),
    (r"(?:куб\w*|cube)", "cube", "Cube"),
)
_DELETE_VERB = re.compile(r"\b(?:удал\w*|убер\w*|убрат\w*|delete|remove)\b", re.I)
_ADD_VERB = re.compile(r"\b(?:добав\w*|созда\w*|постав\w*|встав\w*|add|create|insert|spawn)\b", re.I)
_CUSTOM_COMPLEX = re.compile(
    r"\b(?:модел\w*|самол[её]т\w*|ракет\w*|дом(?:ик)?|здани\w*|машин\w*|авто\w*|стул\w*|стол\w*|"
    r"меч\w*|танк\w*|корабл\w*|робот\w*|дерев\w*|город\w*|персонаж\w*|су[\s-]*\d+|f[\s-]*\d+|"
    r"сцен\w+\s+с|интерьер\w*|ландшафт\w*|мост\w*|башн\w*|вертол[её]т\w*|кресл\w*|ваз\w*|"
    r"кружк\w*|бутылк\w*|лодк\w*|поезд\w*|трамва\w*|скульпт\w*|архитектур\w*|"
    r"airplane|aircraft|jet|rocket|house|car|chair|table|sword|tank|ship|robot|tree|city|"
    r"scene|interior|bridge|tower|mug|bottle|boat|train|tram)\b",
    re.I,
)
_IGNORED_CLAUSES = re.compile(
    r"\b(?:заставк\w*|спл[еэ]ш\w*|splash|в\s+открытом\s+blender|в\s+открытом\s+блендер\w*|"
    r"в\s+blender|в\s+блендер\w*|и\s+дальше|пожалуйста|плз|плиз|please|pls|и|а\s+также|затем|потом)\b",
    re.I,
)
_VERB_PREFIX_CLEAN = re.compile(
    r"\b(?:закрой|закройте|закрыть|удали|удалите|удалить|убери|уберите|убрать|"
    r"добавь|добавьте|добавить|создай|создайте|создать|поставь|поставьте|поставить|"
    r"сгладь|сгладьте|отрендери|отрендерьте|рендери|рендер|экспортируй|экспортируйте|"
    r"close|dismiss|delete|remove|add|create|insert|spawn|smooth|subsurf|render|export)\b",
    re.I,
)

BLENDER_CODEGEN_PROMPT = """You write clean, self-contained Blender Python (`bpy`) scripts for Blender 4.x / 5.3+.
Return ONLY a single ```python ... ``` code block with no explanations outside it.

Strict rules:
- Allowed imports ONLY: bpy, bmesh, mathutils, math, random, colorsys, itertools, functools, collections, typing.
- FORBIDDEN: os, subprocess, sys, shutil, socket, urllib, requests, pathlib, open(), eval(), exec(), __import__, dunder attrs (`__*__`), `bpy.ops.wm.*`, `bpy.ops.script.*`, `bpy.ops.preferences.*`, `bpy.ops.render.render`.
- Do NOT save `.blend`, export `.glb`, or call `bpy.ops.render.render()` — the host runner saves, exports, renders, and frames the camera automatically.
- Do NOT set `material.use_nodes = True` or `world.use_nodes = True` (deprecated in Blender 5.3 — node trees exist automatically on new materials/worlds).
- Do NOT use `sky_type = "NISHITA"` or `dust_density` (removed in Blender 5.3 — use `"MULTIPLE_SCATTERING"` if using sky).
- Always clear the default starter Cube cleanly if building a custom model (`bpy.data.objects.remove`), give every mesh a descriptive English name, assign realistic Principled BSDF materials (color, metallic, roughness), and call `bpy.ops.object.shade_smooth()` (or smooth polygons) on curved surfaces.
- Compute exact Z-contact coordinates from dimensions (e.g. a cylinder of depth `H` centered at `z=H/2` ends at `z=H`, so a nose cone of depth `N` sits at `z=H + N/2` with ZERO air gap!). Never float parts apart or pinch cylinders with non-uniform tapers unless asked; make fins/legs/wings solid beveled slabs overlapped slightly into the parent body so nothing disconnects.
"""


@dataclass(frozen=True)
class BlenderOp:
    kind: str  # clear | delete | add | subsurf | render | export_glb | inspect
    target: str = ""
    expected_prefix: str = ""


@dataclass(frozen=True)
class BlenderCommand:
    mode: str  # "ops" | "llm_bpy"
    raw_text: str
    ops: tuple[BlenderOp, ...] = ()
    render_preview: bool = True
    export_glb: bool = False
    open_in_gui: bool = True


@dataclass
class BlenderResult:
    ok: bool
    summary: str
    mode: str
    blender_version: str = ""
    objects: list[dict[str, Any]] = field(default_factory=list)
    total_vertices: int = 0
    total_faces: int = 0
    blend_path: str = ""
    render_path: str = ""
    glb_path: str = ""
    elapsed_ms: int = 0
    simulated: bool = False
    error: str = ""


def _split_clauses(text: str) -> list[str]:
    norm = re.sub(r"[«»\"“”]", " ", text)
    parts = re.split(r"(?:[,;.\n]|(?:\s+(?:и|а затем|затем|потом|and|then)\s+))", norm, flags=re.I)
    return [p.strip() for p in parts if p.strip()]


def parse_blender_command(text: str) -> BlenderCommand | None:
    """Parse a Russian or English prompt targeting Blender.

    Returns `None` for non-Blender requests and plain `"open Blender"` commands
    so Freefall's standard app launcher handles opening the app itself.
    """
    raw = (text or "").strip()
    if not raw or not _BLENDER_MENTION.search(raw):
        return None
    if _OPEN_ONLY.fullmatch(raw):
        return None
    # Do not hijack negative/question sentences that are not requests.
    low = raw.casefold().replace("ё", "е")
    if re.match(r"^(?:не\s|нет\b|почему|зачем|как\s|что\s+такое|можно\s+ли\s+в\s+блендере)", low):
        if not _INSPECT_ASK.search(low):
            return None

    export_glb = bool(_EXPORT_GLB.search(low))
    wants_render = bool(_RENDER_ASK.search(low))
    wants_inspect = bool(_INSPECT_ASK.search(low))
    # Remove parenthetical English hints like "(Monkey)" from triggering duplicate adds while keeping wording intact.
    clean_for_clauses = re.sub(r"\(([^)]+)\)", " ", raw)

    # Check explicit custom complex object requests first: e.g. "в Blender нарисуй модель Су-34".
    has_complex = bool(_CUSTOM_COMPLEX.search(low))
    ops: list[BlenderOp] = []
    seen_ops: set[tuple[str, str]] = set()

    def push_op(op: BlenderOp) -> None:
        key = (op.kind, op.target)
        if key not in seen_ops:
            seen_ops.add(key)
            ops.append(op)

    for clause in _split_clauses(clean_for_clauses):
        cl = clause.casefold().replace("ё", "е")
        if _CLEAR_ASK.search(cl):
            push_op(BlenderOp("clear"))
            continue
        if _SUBSURF_ASK.search(cl):
            push_op(BlenderOp("subsurf"))
            continue
        if _DELETE_VERB.search(cl):
            for pat, obj_name in _DELETE_TARGETS:
                if re.search(rf"\b{pat}\b", cl, re.I):
                    push_op(BlenderOp("delete", obj_name))
        if _ADD_VERB.search(cl):
            for pat, prim_kind, prefix in _ADD_TARGETS:
                if re.search(rf"\b{pat}\b", cl, re.I):
                    push_op(BlenderOp("add", prim_kind, prefix))
                    break

    if wants_inspect and not ops and not has_complex:
        push_op(BlenderOp("inspect"))
    if wants_render:
        push_op(BlenderOp("render"))
    if export_glb:
        push_op(BlenderOp("export_glb"))

    if has_complex:
        return BlenderCommand(
            mode="llm_bpy",
            raw_text=raw,
            ops=tuple(op for op in ops if op.kind in ("render", "export_glb")),
            render_preview=True,
            export_glb=export_glb,
            open_in_gui=True,
        )

    if ops:
        # Ensure we still render a crisp preview unless it was a pure inspect request.
        only_inspect = len(ops) == 1 and ops[0].kind == "inspect"
        return BlenderCommand(
            mode="ops",
            raw_text=raw,
            ops=tuple(ops),
            render_preview=not only_inspect,
            export_glb=export_glb,
            open_in_gui=not only_inspect,
        )

    # Check if there is leftover substantive request after stripping "in Blender" / fillers.
    residue = _IGNORED_CLAUSES.sub(" ", clean_for_clauses)
    residue = _VERB_PREFIX_CLEAN.sub(" ", residue)
    residue = re.sub(r"[^a-zа-яё0-9]+", " ", residue, flags=re.I).strip()
    if len(residue) >= 3:
        return BlenderCommand(
            mode="llm_bpy",
            raw_text=raw,
            render_preview=True,
            export_glb=export_glb,
            open_in_gui=True,
        )
    return None


def _registry_app_path(exe_name: str) -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None
    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                val, _ = winreg.QueryValueEx(key, None)
                if isinstance(val, str):
                    cleaned = val.strip().strip('"')
                    if os.path.isfile(cleaned):
                        return cleaned
        except OSError:
            continue
    return None


def find_blender_exe() -> str | None:
    """Locate an installed Blender executable without invoking a shell."""
    env_override = os.environ.get("FREEFALL_BLENDER_EXE", "").strip().strip('"')
    if env_override and os.path.isfile(env_override):
        return env_override
    which = shutil.which("blender")
    if which and os.path.isfile(which):
        return which
    reg_hit = _registry_app_path("blender.exe")
    if reg_hit:
        return reg_hit
    if sys.platform != "win32":
        for p in ("/Applications/Blender.app/Contents/MacOS/Blender", "/usr/bin/blender", "/usr/local/bin/blender"):
            if os.path.isfile(p):
                return p
        return None

    candidates: list[Path] = []
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:\\")
        if not root.exists():
            continue
        for rel in ("Program Files\\Blender Foundation", "Program Files\\Blender", "Blender"):
            base = root / rel
            if not base.is_dir():
                continue
            direct = base / "blender.exe"
            if direct.is_file():
                candidates.append(direct)
            try:
                for child in base.iterdir():
                    if child.is_dir():
                        exe = child / "blender.exe"
                        if exe.is_file():
                            candidates.append(exe)
            except OSError:
                continue
    if not candidates:
        return None
    # Prefer the highest version path / newest mtime.
    candidates.sort(key=lambda p: (p.parent.name, p.stat().st_mtime), reverse=True)
    return str(candidates[0])


def default_output_dir() -> Path:
    """Choose a safe output directory, avoiding low-space system drives."""
    env_dir = os.environ.get("FREEFALL_BLENDER_OUT", "").strip()
    if env_dir:
        out = Path(env_dir)
        out.mkdir(parents=True, exist_ok=True)
        return out

    candidates: list[Path] = []
    if sys.platform == "win32":
        f_lab = Path(r"F:\FreefallTestLab\blender")
        if Path(r"F:\FreefallTestLab").is_dir():
            candidates.append(f_lab)
        for letter in ("F", "D", "G", "H", "N", "E", "C"):
            drive = Path(f"{letter}:\\")
            if drive.exists():
                try:
                    free_gb = shutil.disk_usage(drive).free / (1024 ** 3)
                except OSError:
                    continue
                if free_gb >= 5.0:
                    candidates.append(drive / "FreefallBlender")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / "Freefall" / "blender")
    else:
        candidates.append(Path.home() / ".local" / "share" / "freefall" / "blender")

    out = candidates[0] if candidates else Path.cwd() / "freefall_blender"
    out.mkdir(parents=True, exist_ok=True)
    return out


def validate_bpy_script(code: str) -> list[str]:
    """Validate LLM-generated `bpy` code with a strict AST allowlist."""
    if not isinstance(code, str) or not code.strip():
        return ["empty script"]
    if len(code.encode("utf-8")) > MAX_SCRIPT_BYTES:
        return [f"script exceeds {MAX_SCRIPT_BYTES} bytes"]
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"syntax error at line {exc.lineno}: {exc.msg}"]

    issues: list[str] = []

    def dotted_name(node: ast.AST) -> str | None:
        parts: list[str] = []
        cur = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts))
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_IMPORTS:
                    issues.append(f"disallowed import: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                issues.append("relative imports are disallowed")
            elif node.module:
                root = node.module.split(".", 1)[0]
                if root not in ALLOWED_IMPORTS:
                    issues.append(f"disallowed import from: {node.module}")
            else:
                issues.append("blank import-from is disallowed")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                issues.append(f"disallowed name: {node.id}")
            if node.id in FORBIDDEN_ROOT_ATTRS and isinstance(node.ctx, ast.Load):
                issues.append(f"disallowed module/name reference: {node.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                issues.append(f"disallowed dunder attribute: {node.attr}")
            full = dotted_name(node)
            if full:
                for blocked in FORBIDDEN_BPY_PATHS:
                    if full == blocked or full.startswith(blocked + "."):
                        issues.append(f"disallowed bpy path: {full}")
                if full.startswith("bpy.ops."):
                    rest = full[len("bpy.ops."):]
                    group = rest.split(".", 1)[0]
                    if group in FORBIDDEN_BPY_OPS_GROUPS:
                        issues.append(f"disallowed bpy.ops group: bpy.ops.{group}")
                    if rest in FORBIDDEN_BPY_OPS_CALLS:
                        issues.append(f"disallowed bpy operator: bpy.ops.{rest}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_NAMES:
                issues.append(f"disallowed call: {node.func.id}()")
            full = dotted_name(node.func)
            if full and full.startswith("bpy.ops."):
                rest = full[len("bpy.ops."):]
                if rest in FORBIDDEN_BPY_OPS_CALLS:
                    issues.append(f"disallowed bpy operator call: bpy.ops.{rest}")
    # Preserve order while deduplicating.
    return list(dict.fromkeys(issues))


def extract_python_block(raw: str) -> str:
    """Extract the Python source from a fenced markdown reply (or plain code)."""
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", raw or "", flags=re.S | re.I)
    if m:
        return m.group(1).strip()
    return (raw or "").strip()


async def generate_bpy_script(
    provider: Provider,
    goal: str,
    *,
    feedback: str | None = None,
    max_tokens: int = 4096,
) -> str:
    """Stream a Blender 5.3-safe `bpy` script from the configured LLM provider."""
    prompt = f"User request: {goal.strip()}\nBuild the complete 3D model/scene in bpy now."
    if feedback:
        prompt += f"\n\nFix these errors from the previous attempt:\n{feedback[:1200]}"
    messages = [
        Message(role="system", content=BLENDER_CODEGEN_PROMPT),
        Message(role="user", content=prompt),
    ]
    parts: list[str] = []
    async for chunk in provider.stream(messages, max_tokens=max_tokens):
        parts.append(chunk)
    return extract_python_block("".join(parts))


def _build_runner_script(
    *,
    ops: list[dict[str, str]],
    has_custom_script: bool,
    work_dir: Path,
    blend_path: Path,
    render_path: Path | None,
    glb_path: Path | None,
    report_path: Path,
    width: int = 960,
    height: int = 540,
) -> str:
    cfg = {
        "ops": ops,
        "has_custom_script": bool(has_custom_script),
        "work_dir": str(work_dir),
        "blend_path": str(blend_path),
        "render_path": str(render_path) if render_path else "",
        "glb_path": str(glb_path) if glb_path else "",
        "report_path": str(report_path),
        "width": int(width),
        "height": int(height),
    }
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""# Auto-generated by Freefall blender_bridge
import json
import math
import sys
import time
import traceback
import bpy
from mathutils import Vector

CFG = json.loads({cfg_json!r})
T0 = time.monotonic()

def _pick_eevee():
    items = [i.identifier for i in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    for cand in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        if cand in items:
            return cand
    return items[0] if items else "BLENDER_EEVEE"

def _make_mat(name, color, metallic=0.0, roughness=0.42):
    mat = bpy.data.materials.new(name=name)
    if getattr(mat, "node_tree", None) is None:
        mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["Roughness"].default_value = roughness
    return mat

def _ensure_scene_framing():
    scene = bpy.context.scene
    meshes = [o for o in scene.objects if o.type == "MESH"]
    if meshes:
        pts = [o.matrix_world @ Vector(corner) for o in meshes for corner in o.bound_box]
        xs = [p.x for p in pts]; ys = [p.y for p in pts]; zs = [p.z for p in pts]
        center = Vector(((min(xs)+max(xs))*0.5, (min(ys)+max(ys))*0.5, (min(zs)+max(zs))*0.5))
        radius = max(0.8, (Vector((max(xs)-min(xs), max(ys)-min(ys), max(zs)-min(zs))).length) * 0.5)
    else:
        center = Vector((0.0, 0.0, 0.0))
        radius = 2.0

    cam = scene.camera or next((o for o in scene.objects if o.type == "CAMERA"), None)
    if cam is None:
        cam_data = bpy.data.cameras.new("Camera")
        cam = bpy.data.objects.new("Camera", cam_data)
        scene.collection.objects.link(cam)
    if meshes:
        dist = radius * 2.9
        cam.location = center + Vector((dist * 0.56, -dist * 1.06, dist * 0.26))
        direction = center - cam.location
        cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    lights = [o for o in scene.objects if o.type == "LIGHT"]
    only_factory_light = (
        len(lights) == 1
        and lights[0].name == "Light"
        and lights[0].data.type == "POINT"
        and abs(lights[0].location.x - 4.076) < 0.05
        and abs(lights[0].location.y - 1.005) < 0.05
    )
    if not lights or only_factory_light:
        for lo in lights:
            bpy.data.objects.remove(lo, do_unlink=True)
        def _add_area(name, loc, energy, size, color):
            ld = bpy.data.lights.new(name, type="AREA")
            ld.energy = energy
            ld.size = size
            ld.color = color
            lo = bpy.data.objects.new(name, ld)
            lo.location = loc
            lo.rotation_euler = (center - lo.location).to_track_quat("-Z", "Y").to_euler()
            scene.collection.objects.link(lo)
        s = max(1.0, radius)
        _add_area("KeyLight", center + Vector((2.6*s, -3.4*s, 2.5*s)), 460.0*(s**1.6), 2.8*s, (1.0, 0.96, 0.92))
        _add_area("FillLight", center + Vector((-3.2*s, -2.6*s, 1.5*s)), 220.0*(s**1.6), 3.4*s, (0.86, 0.92, 1.0))
        _add_area("RimLight", center + Vector((-1.4*s, 3.4*s, 2.6*s)), 280.0*(s**1.6), 2.4*s, (0.95, 0.98, 1.0))

    world = scene.world
    if world and getattr(world, "node_tree", None):
        bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg:
            bg.inputs["Color"].default_value = (0.045, 0.052, 0.068, 1.0)
            bg.inputs["Strength"].default_value = 0.85

def _apply_ops(ops):
    last_added = None
    for op in ops:
        kind = op.get("kind")
        target = op.get("target", "")
        if kind == "clear":
            for obj in list(bpy.data.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
        elif kind == "delete":
            tl = target.lower()
            to_rm = [o for o in list(bpy.data.objects) if o.name.lower() == tl or o.name.lower().startswith(tl + ".")]
            for obj in to_rm:
                bpy.data.objects.remove(obj, do_unlink=True)
        elif kind == "add":
            bpy.ops.object.select_all(action="DESELECT")
            if target == "monkey":
                bpy.ops.mesh.primitive_monkey_add(size=2.0, location=(0.0, 0.0, 1.0))
            elif target == "sphere":
                bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=1.0, location=(0.0, 0.0, 1.0))
            elif target == "icosphere":
                bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.0, location=(0.0, 0.0, 1.0))
            elif target == "cylinder":
                bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=0.8, depth=2.0, location=(0.0, 0.0, 1.0))
            elif target == "cone":
                bpy.ops.mesh.primitive_cone_add(vertices=48, radius1=1.0, depth=2.0, location=(0.0, 0.0, 1.0))
            elif target == "torus":
                bpy.ops.mesh.primitive_torus_add(major_segments=64, minor_segments=24, location=(0.0, 0.0, 0.6))
            elif target == "plane":
                bpy.ops.mesh.primitive_plane_add(size=6.0, location=(0.0, 0.0, 0.0))
            elif target == "cube":
                bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 1.0))
            obj = bpy.context.active_object
            if obj is not None:
                last_added = obj
                if obj.type == "MESH" and target != "plane":
                    obj.data.materials.append(_make_mat(f"{{obj.name}}_Mat", (0.76, 0.56, 0.34), metallic=0.12, roughness=0.38))
                    if target == "monkey":
                        sub = obj.modifiers.new(name="Subsurf", type="SUBSURF")
                        sub.levels = 2
                        sub.render_levels = 2
                        bpy.ops.object.shade_smooth()
                    elif target in ("sphere", "cylinder", "cone", "torus"):
                        bpy.ops.object.shade_smooth()
        elif kind == "subsurf":
            targets = [last_added] if last_added else [o for o in bpy.context.scene.objects if o.type == "MESH"]
            for obj in targets:
                if obj and obj.type == "MESH":
                    sub = obj.modifiers.new(name="Subsurf", type="SUBSURF")
                    sub.levels = 2
                    sub.render_levels = 2
                    bpy.ops.object.select_all(action="DESELECT")
                    obj.select_set(True)
                    bpy.context.view_layer.objects.active = obj
                    bpy.ops.object.shade_smooth()

def _collect_objects():
    rows = []
    deps = bpy.context.evaluated_depsgraph_get()
    for obj in bpy.context.scene.objects:
        verts = 0
        faces = 0
        if obj.type == "MESH":
            ev = obj.evaluated_get(deps)
            mesh = ev.to_mesh()
            verts = len(mesh.vertices)
            faces = len(mesh.polygons)
            ev.to_mesh_clear()
        rows.append({{
            "name": obj.name,
            "type": obj.type,
            "vertices": verts,
            "faces": faces,
            "location": [round(float(v), 3) for v in obj.location],
            "dimensions": [round(float(v), 3) for v in obj.dimensions],
        }})
    return rows

def main():
    err = ""
    try:
        if CFG["ops"]:
            _apply_ops(CFG["ops"])
        if CFG["has_custom_script"]:
            if CFG["work_dir"] not in sys.path:
                sys.path.insert(0, CFG["work_dir"])
            import user_scene  # noqa: F401
        _ensure_scene_framing()
        bpy.ops.wm.save_as_mainfile(filepath=CFG["blend_path"])
        if CFG["glb_path"]:
            bpy.ops.export_scene.gltf(filepath=CFG["glb_path"], export_format="GLB")
        if CFG["render_path"]:
            scene = bpy.context.scene
            scene.render.engine = _pick_eevee()
            scene.render.resolution_x = CFG["width"]
            scene.render.resolution_y = CFG["height"]
            scene.render.resolution_percentage = 100
            scene.render.image_settings.file_format = "PNG"
            scene.render.filepath = CFG["render_path"]
            scene.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items] else "Filmic"
            bpy.ops.render.render(write_still=True)
    except Exception:
        err = traceback.format_exc()[-2000:]
    objs = _collect_objects()
    report = {{
        "blender_version": bpy.app.version_string,
        "objects": objs,
        "total_vertices": sum(o["vertices"] for o in objs),
        "total_faces": sum(o["faces"] for o in objs),
        "blend_path": CFG["blend_path"],
        "render_path": CFG["render_path"],
        "glb_path": CFG["glb_path"],
        "elapsed_ms": int((time.monotonic() - T0) * 1000),
        "error": err,
    }}
    with open(CFG["report_path"], "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
"""


def _execute_runner(
    *,
    blender_exe: str,
    ops: list[dict[str, str]],
    custom_code: str | None,
    out_dir: Path,
    render_preview: bool,
    export_glb: bool,
    timeout_s: float,
    mode: str,
) -> BlenderResult:
    run_id = uuid.uuid4().hex[:10]
    work_dir = out_dir / f"job_{run_id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    runner_py = work_dir / "runner.py"
    blend_path = work_dir / "scene.blend"
    render_path = work_dir / "preview.png" if render_preview else None
    glb_path = work_dir / "scene.glb" if export_glb else None
    report_path = work_dir / "report.json"

    has_custom = custom_code is not None
    if has_custom:
        (work_dir / "user_scene.py").write_text(custom_code, encoding="utf-8")

    runner_py.write_text(
        _build_runner_script(
            ops=ops,
            has_custom_script=has_custom,
            work_dir=work_dir,
            blend_path=blend_path,
            render_path=render_path,
            glb_path=glb_path,
            report_path=report_path,
        ),
        encoding="utf-8",
    )

    t0 = time.monotonic()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            [blender_exe, "--background", "--factory-startup", "--python", str(runner_py)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=flags,
            cwd=str(work_dir),
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return BlenderResult(
            ok=False,
            mode=mode,
            summary="Blender превысил таймаут выполнения.",
            error=f"timeout after {timeout_s:.0f}s",
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )
    except OSError as exc:
        return BlenderResult(
            ok=False,
            mode=mode,
            summary="Не удалось запустить Blender.",
            error=f"{type(exc).__name__}: {exc}",
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    if not report_path.is_file():
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-600:]
        return BlenderResult(
            ok=False,
            mode=mode,
            summary="Blender завершился без отчёта о сцене.",
            error=tail or f"exit code {proc.returncode}",
            elapsed_ms=elapsed_ms,
        )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    err = str(report.get("error") or "").strip()
    return BlenderResult(
        ok=not err and blend_path.is_file() and (not render_preview or (render_path and render_path.is_file())),
        summary="",
        mode=mode,
        blender_version=str(report.get("blender_version") or ""),
        objects=list(report.get("objects") or []),
        total_vertices=int(report.get("total_vertices") or 0),
        total_faces=int(report.get("total_faces") or 0),
        blend_path=str(blend_path) if blend_path.is_file() else "",
        render_path=str(render_path) if render_path and render_path.is_file() else "",
        glb_path=str(glb_path) if glb_path and glb_path.is_file() else "",
        elapsed_ms=elapsed_ms,
        error=err,
    )


def verify_blender_result(cmd: BlenderCommand, res: BlenderResult) -> tuple[bool, str]:
    """Verify ground-truth Blender objects match every requested deterministic op."""
    if not res.ok:
        return False, res.error or "Blender execution failed"
    names = {str(o.get("name", "")) for o in res.objects}
    mesh_objs = [o for o in res.objects if o.get("type") == "MESH"]
    lower_names = {n.lower() for n in names}

    for op in cmd.ops:
        if op.kind == "clear":
            if mesh_objs:
                return False, f"scene was not cleared (remaining meshes: {[o['name'] for o in mesh_objs]})"
        elif op.kind == "delete":
            tl = op.target.lower()
            leftovers = [n for n in names if n.lower() == tl or n.lower().startswith(tl + ".")]
            if leftovers:
                return False, f"requested delete {op.target} but still present: {leftovers}"
        elif op.kind == "add":
            prefix = (op.expected_prefix or op.target).lower()
            found = [
                o for o in mesh_objs
                if str(o.get("name", "")).lower().startswith(prefix) and int(o.get("vertices") or 0) > 0
            ]
            if not found:
                return False, f"requested add {op.target} ({op.expected_prefix}) not found in {sorted(lower_names)}"
        elif op.kind == "export_glb" and not res.glb_path:
            return False, "GLB export file was not created"

    if cmd.mode == "llm_bpy" and not mesh_objs:
        return False, "custom bpy script produced zero mesh objects"
    return True, ""


def open_blend_in_gui(blend_path: str, blender_exe: str | None = None) -> bool:
    """Open a verified `.blend` file in Blender's GUI without blocking."""
    exe = blender_exe or find_blender_exe()
    if not exe or not os.path.isfile(blend_path):
        return False
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen([exe, blend_path], creationflags=flags, close_fds=True)
        return True
    except OSError:
        return False


def format_blender_summary(res: BlenderResult) -> str:
    """Format a concise, honest Russian report grounded in real scene data."""
    meshes = [o["name"] for o in res.objects if o.get("type") == "MESH"]
    mesh_list = ", ".join(meshes[:6]) + (f" (+{len(meshes)-6})" if len(meshes) > 6 else "")
    mesh_txt = mesh_list if meshes else "нет мешей"
    parts = [f"Blender {res.blender_version or ''} готов ({res.elapsed_ms} мс)".strip()]
    parts.append(f"объекты: {mesh_txt}")
    if res.total_vertices:
        parts.append(f"{res.total_vertices} вершин / {res.total_faces} полигонов")
    if res.blend_path:
        parts.append(f"файл: {res.blend_path}")
    if res.render_path:
        parts.append(f"превью: {res.render_path}")
    if res.glb_path:
        parts.append(f"GLB: {res.glb_path}")
    return " · ".join(parts)


async def execute_blender_request(
    text: str,
    *,
    provider: Provider | None = None,
    dry_run: bool = False,
    open_in_gui: bool | None = None,
    out_dir: Path | None = None,
    timeout_s: float = 90.0,
) -> BlenderResult:
    """Parse, validate, execute, verify, and optionally open a Blender command."""
    cmd = parse_blender_command(text)
    if cmd is None:
        return BlenderResult(ok=False, mode="none", summary="Команда не относится к Blender.", error="not_blender")

    blender_exe = find_blender_exe()
    if not blender_exe:
        return BlenderResult(
            ok=False,
            mode=cmd.mode,
            summary="Blender не найден на компьютере. Укажите FREEFALL_BLENDER_EXE.",
            error="blender_not_found",
        )

    should_open = cmd.open_in_gui if open_in_gui is None else bool(open_in_gui)
    target_dir = out_dir or default_output_dir()

    if cmd.mode == "ops":
        ops_payload = [{"kind": o.kind, "target": o.target} for o in cmd.ops]
        if dry_run:
            desc = ", ".join(f"{o.kind}:{o.target}" if o.target else o.kind for o in cmd.ops)
            return BlenderResult(
                ok=True,
                mode="ops",
                simulated=True,
                summary=f"Проба Blender bpy: выполнил бы [{desc}] через {Path(blender_exe).name}.",
            )
        import asyncio

        res = await asyncio.to_thread(
            _execute_runner,
            blender_exe=blender_exe,
            ops=ops_payload,
            custom_code=None,
            out_dir=target_dir,
            render_preview=cmd.render_preview,
            export_glb=cmd.export_glb,
            timeout_s=timeout_s,
            mode="ops",
        )
        verified, why = verify_blender_result(cmd, res)
        res.ok = verified
        if not verified:
            res.error = why
            res.summary = f"Blender: проверка не пройдена ({why})."
            return res
        if should_open and res.blend_path:
            open_blend_in_gui(res.blend_path, blender_exe)
        res.summary = format_blender_summary(res)
        return res

    # llm_bpy mode
    if dry_run and provider is None:
        return BlenderResult(
            ok=True,
            mode="llm_bpy",
            simulated=True,
            summary=f"Проба Blender bpy: сгенерировал бы и проверил AST-скрипт для «{text[:80]}».",
        )
    if provider is None:
        return BlenderResult(
            ok=False,
            mode="llm_bpy",
            summary="Для сложной 3D-модели нужен настроенный провайдер LLM.",
            error="no_provider",
        )

    import asyncio

    feedback: str | None = None
    last_err = ""
    for attempt in range(2):
        code = await generate_bpy_script(provider, text, feedback=feedback)
        issues = validate_bpy_script(code)
        if issues:
            last_err = "; ".join(issues[:6])
            feedback = "AST safety check rejected the script: " + last_err
            continue
        if dry_run:
            return BlenderResult(
                ok=True,
                mode="llm_bpy",
                simulated=True,
                summary=f"Проба Blender bpy: скрипт ({len(code)} симв.) прошёл AST-проверку безопасности.",
            )
        res = await asyncio.to_thread(
            _execute_runner,
            blender_exe=blender_exe,
            ops=[],
            custom_code=code,
            out_dir=target_dir,
            render_preview=cmd.render_preview,
            export_glb=cmd.export_glb,
            timeout_s=timeout_s,
            mode="llm_bpy",
        )
        verified, why = verify_blender_result(cmd, res)
        if verified:
            res.ok = True
            if should_open and res.blend_path:
                open_blend_in_gui(res.blend_path, blender_exe)
            res.summary = format_blender_summary(res)
            return res
        last_err = why or res.error
        feedback = f"Blender execution/verification failed (attempt {attempt + 1}): {last_err}"

    return BlenderResult(
        ok=False,
        mode="llm_bpy",
        summary=f"Blender не смог безопасно собрать модель: {last_err[:200]}",
        error=last_err,
    )
