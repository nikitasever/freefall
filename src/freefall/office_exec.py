"""Sandboxed real-time Python executor for Office documents and creative assets.

Lets the model freely write real `python-pptx`, `openpyxl`, `python-docx`,
`Pillow`, and Office COM (`PowerPoint.Application`, `Excel.Application`,
`Word.Application`) code — just like in chat/code environments — and execute
it visibly in real time against `Results/` or the active Office document.

Security boundaries (enforced BEFORE running a single instruction):
1. Strict AST validator: allowlisted imports only, banned dangerous builtins
   (`eval`, `exec`, `compile`, `__import__`), banned shell/network/registry/
   native-API modules (`subprocess`, `socket`, `urllib`, `ctypes`, `winreg`,
   `shutil`, `sys`, `os.system`, etc.), and COM Dispatch/GetActiveObject
   strictly restricted to PowerPoint/Excel/Word.
2. Subprocess isolation with a stripped environment (zero API keys or secrets),
   `cwd = RESULTS_DIR`, and a hard wall-clock timeout.
3. Self-healing retry: if the generated script raises a runtime/COM error,
   its exact traceback is sent back once so the model can fix and re-run it.
"""
from __future__ import annotations

import ast
import asyncio
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .providers.base import Message

RESULTS_DIR = Path(__file__).resolve().parents[2] / "Results"

ALLOWED_ROOT_IMPORTS = frozenset({
    "pptx",
    "openpyxl",
    "docx",
    "PIL",
    "math",
    "json",
    "re",
    "io",
    "time",
    "datetime",
    "collections",
    "itertools",
    "statistics",
    "decimal",
    "pathlib",
    "colorsys",
    "random",
    "pythoncom",
    "win32com",
})

ALLOWED_COM_PROGIDS = frozenset({
    "powerpoint.application",
    "excel.application",
    "word.application",
})

BANNED_CALL_NAMES = frozenset({
    "eval",
    "exec",
    "compile",
    "__import__",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
})

BANNED_ATTRS = frozenset({
    "system",
    "popen",
    "remove",
    "unlink",
    "rmdir",
    "removedirs",
    "rename",
    "replace",
    "symlink",
    "link",
    "chmod",
    "chown",
    "startfile",
    "kill",
    "execv",
    "execl",
    "execve",
    "spawnl",
    "spawnv",
    "fork",
    "__subclasses__",
    "__globals__",
    "__builtins__",
    "__code__",
    "__import__",
})

SECRET_PATH_RE = re.compile(
    r"(?:\.env\b|publisher\d*\.key|\.ssh\b|id_rsa|credentials?|cookies?|login\s*data|web\s*data|freefall_state\.sqlite|usage\d*\.sqlite|queue\d*\.sqlite)",
    re.I,
)

CODE_SYSTEM_PROMPT = """You are an expert Python automation engineer running directly on the user's Windows PC inside a dedicated Office document sandbox.
Write clean, complete, immediately runnable Python 3 code (NO markdown prose — output ONLY a single Python script, optionally in a ```python block).

Available pre-installed libraries:
- `pptx` (`python-pptx`) for rich PowerPoint `.pptx` creation & restyling
- `openpyxl` for Excel `.xlsx` workbooks, formulas & native charts
- `docx` (`python-docx`) for formatted Word `.docx` documents
- `PIL` (`Pillow`) for illustrations, covers, icons, gradients & charts
- `win32com.client` (`GetActiveObject` / `Dispatch`) + `pythoncom` for LIVE real-time edits strictly to `PowerPoint.Application`, `Excel.Application`, or `Word.Application`
- Standard helpers: `math`, `json`, `re`, `io`, `time`, `datetime`, `collections`, `itertools`, `statistics`, `decimal`, `pathlib`, `colorsys`, `random`

Sandbox rules:
- Working directory (`Path.cwd()`) IS `Results/`. Read and save files ONLY inside `Results/` (use relative filenames or `RESULTS_DIR`).
- Do NOT import `os`, `sys`, `subprocess`, `shutil`, `socket`, `urllib`, `requests`, `ctypes`, `winreg`.
- Do NOT use `eval`, `exec`, `compile`, `__import__`, or delete/overwrite files outside `Results/`.
- For PowerPoint COM live edits:
  - Always call `pythoncom.CoInitialize()` at start and `pythoncom.CoUninitialize()` in `finally`.
  - Try `GetActiveObject("PowerPoint.Application")` first, fallback to `Dispatch("PowerPoint.Application")`.
  - Remember COM dimensions are in points (`1 inch = 72 pt`), colors are BGR integers (`r | (g << 8) | (b << 16)`), `MsoTriState` is `-1` (True) / `0` (False).
  - If editing `TARGET_FILE` and COM throws `com_error` (busy/elevated), catch it and modify `TARGET_FILE` cleanly with `python-pptx` saving to `TARGET_FILE` — and if `PermissionError` happens (file open in PowerPoint), save to a new timestamped/suffixed filename inside `RESULTS_DIR` instead of failing!
  - ALWAYS print the final result line `OUTPUT_FILE=<absolute_or_relative_path_in_Results>` AND a short Russian summary line `SUMMARY=<что сделано>`.
- Aim for genuinely impressive, modern, high-contrast commercial design: Segoe UI typography, harmonious color palettes, crisp spacing, visual hierarchy, cards, accent lines, charts, and zero overlapping text."""


@dataclass
class OfficeExecResult:
    ok: bool
    summary: str
    output_file: Path | None = None
    stdout: str = ""
    stderr: str = ""
    attempts: int = 1
    code: str = ""


def extract_python(raw: str) -> str:
    text = str(raw or "").strip()
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.S | re.I)
    if m:
        return m.group(1).strip()
    return text


def validate_code(code: str) -> str | None:
    """Return a concise rejection reason if `code` violates sandbox rules, else None."""
    if not code or not code.strip():
        return "empty script"
    if len(code) > 40_000:
        return "script too large (>40 KB)"
    if SECRET_PATH_RE.search(code):
        return "script references restricted secret/credential path"
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"syntax error: {exc.msg} (line {exc.lineno})"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_ROOT_IMPORTS:
                    return f"import not allowed: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0 or not node.module:
                return "relative import not allowed"
            root = node.module.split(".", 1)[0]
            if root not in ALLOWED_ROOT_IMPORTS:
                return f"import not allowed: {node.module}"
        elif isinstance(node, ast.Attribute):
            if node.attr in BANNED_ATTRS or (node.attr.startswith("__") and node.attr.endswith("__") and node.attr not in {"__init__", "__name__", "__main__"}):
                return f"attribute not allowed: {node.attr}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in BANNED_CALL_NAMES:
                return f"call not allowed: {node.func.id}"
            # Enforce COM ProgID allowlist strictly.
            fn_name = ""
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fn_name = node.func.attr
            if fn_name in {"Dispatch", "DispatchEx", "GetActiveObject", "EnsureDispatch"}:
                if not node.args or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str):
                    return f"COM {fn_name} requires a literal Office ProgID"
                prog = node.args[0].value.strip().casefold()
                if prog not in ALLOWED_COM_PROGIDS:
                    return f"COM ProgID not allowed: {node.args[0].value}"
    return None


def _clean_env() -> dict[str, str]:
    """Minimal safe env without API keys, tokens, or Freefall credentials."""
    keep = {
        "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT",
        "COMSPEC", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH",
        "PYTHONIOENCODING", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _run_script_sync(code: str, results_dir: Path, timeout_s: float = 30.0) -> tuple[int, str, str]:
    results_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".py", prefix="ff_office_", encoding="utf-8", delete=False) as tf:
        tf.write(code)
        script_path = Path(tf.name)
    try:
        proc = subprocess.run(
            [sys.executable, "-I" if sys.platform != "win32" else "-E", "-X", "utf8", str(script_path)],
            cwd=str(results_dir),
            env=_clean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return -1, "", f"timeout after {timeout_s:.0f}s"
    finally:
        try:
            script_path.unlink()
        except OSError:
            pass


def _resolve_output_path(stdout: str, results_dir: Path, fallback: Path | None) -> Path | None:
    m = re.search(r"^OUTPUT_FILE=(.+)$", stdout, re.M)
    if m:
        raw = m.group(1).strip().strip('"').strip("'")
        cand = Path(raw)
        if not cand.is_absolute():
            cand = (results_dir / cand).resolve()
        else:
            cand = cand.resolve()
        try:
            cand.relative_to(results_dir.resolve())
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
        except ValueError:
            pass
    if fallback is not None and fallback.is_file() and fallback.stat().st_size > 0:
        return fallback
    return None


def _summarize_target(target_file: Path | None) -> str:
    if target_file is None or not target_file.is_file():
        return "None (create a new file inside RESULTS_DIR if requested)"
    suf = target_file.suffix.lower()
    if suf == ".pptx":
        try:
            from pptx import Presentation
            pres = Presentation(target_file)
            titles = []
            for i, sl in enumerate(pres.slides, 1):
                t = next((sh.text.strip().replace("\n", " ")[:60] for sh in sl.shapes if sh.has_text_frame and sh.text.strip() and "/" not in sh.text), "")
                titles.append(f"  Slide {i} ({len(sl.shapes)} shapes): {t}")
            return f"{target_file.name} ({len(pres.slides)} slides, {pres.slide_width.inches:.2f}x{pres.slide_height.inches:.2f} in)\n" + "\n".join(titles[:15])
        except Exception:
            pass
    return f"{target_file.name} ({target_file.stat().st_size} bytes)"


async def _ask_llm(provider, messages: Sequence[Message], max_tokens: int = 4096) -> str:
    chunks = []
    async for chunk in provider.stream(list(messages), max_tokens=max_tokens):
        chunks.append(chunk)
    return "".join(chunks).strip()


async def run_office_task(
    provider,
    task: str,
    *,
    target_file: Path | None = None,
    results_dir: Path = RESULTS_DIR,
    timeout_s: float = 30.0,
) -> OfficeExecResult:
    """Generate, statically validate, run (with 1 self-heal retry), and verify Office Python code."""
    results_dir.mkdir(parents=True, exist_ok=True)
    if target_file is not None and not target_file.is_file():
        target_file = None
    if target_file is None:
        # Hint the most recent office artifact if user says "измени", "улучши", "поправь".
        if re.search(r"\b(?:эту|этот|текущ\w*|дизайн|цвет\w*|шрифт\w*|слайд\w*|улучш\w*|переделай|добавь|поправь|красивее)\b", task, re.I):
            cands = sorted(
                (p for p in results_dir.glob("*") if p.suffix.lower() in {".pptx", ".xlsx", ".docx"}),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if cands:
                target_file = cands[0]

    target_info = _summarize_target(target_file)
    user_prompt = (
        f"RESULTS_DIR = r\"{results_dir.resolve()}\"\n"
        f"TARGET_FILE = {repr(str(target_file.resolve())) if target_file else 'None'}\n"
        f"Target summary:\n{target_info}\n\n"
        f"User task:\n{task.strip()}\n"
    )
    messages = [
        Message("system", CODE_SYSTEM_PROMPT),
        Message("user", user_prompt),
    ]

    last_code = ""
    last_out = ""
    last_err = ""
    for attempt in range(1, 3):
        raw = await _ask_llm(provider, messages, max_tokens=4096)
        code = extract_python(raw)
        last_code = code
        violation = validate_code(code)
        if violation:
            last_err = f"sandbox rejected: {violation}"
            if attempt == 2:
                return OfficeExecResult(False, f"Скрипт отклонён защитой: {violation}", stdout=last_out, stderr=last_err, attempts=attempt, code=code)
            messages.append(Message("assistant", raw))
            messages.append(Message("user", f"Your script was rejected by the sandbox: {violation}. Rewrite it strictly following all sandbox rules."))
            continue

        rc, out, err = await asyncio.to_thread(_run_script_sync, code, results_dir, timeout_s)
        last_out, last_err = out, err
        if rc == 0:
            out_path = _resolve_output_path(out, results_dir, target_file)
            msum = re.search(r"^SUMMARY=(.+)$", out, re.M)
            summary = msum.group(1).strip() if msum else (
                f"Выполнено. Файл: Results/{out_path.name}" if out_path else "Готово."
            )
            return OfficeExecResult(True, summary, output_file=out_path, stdout=out, stderr=err, attempts=attempt, code=code)

        if attempt == 2:
            tail = (err or out or "unknown error").strip().splitlines()
            short = tail[-1][:180] if tail else "ошибка выполнения"
            return OfficeExecResult(False, f"Не удалось выполнить скрипт: {short}", stdout=out, stderr=err, attempts=attempt, code=code)

        messages.append(Message("assistant", raw))
        messages.append(Message("user", f"Execution failed (exit {rc}). Fix the script and output ONLY the corrected Python code:\n{(err or out)[-1500:]}"))

    return OfficeExecResult(False, "Не удалось выполнить задачу.", stdout=last_out, stderr=last_err, attempts=2, code=last_code)
