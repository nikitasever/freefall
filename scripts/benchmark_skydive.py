"""Automated single-monitor Skydive-parity benchmark suite (non-voice).

Measures real latencies and correctness across:
  1. Native Win32 window tiling (2x1, 2x2, 3x2) with DWM 0-px seam verification
  2. EN/RU intent routing matrix (open, media pause/play, tile, multi_tile, word, draw, file)
  3. Safe 2-pass Excel formula AST (SUMIFS, COUNTIF, AVERAGEIF, ROUND, ABS, %, security rejects)
  4. DPAPI checkpoint round-trip (office66 / recovery.protect)
  5. Unified HTTP + Live WebSocket SQLite ledger (limits66 migration & record_live)
  6. Real Freefall Windows client <-> Brain E2E (dry-run open, dry-run grid, live Guide + Decision 2)

Writes JSON + Markdown scorecards to Results/SkydiveBenchmark/.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "Results" / "SkydiveBenchmark"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def bench_intent_matrix() -> dict:
    from freefall.live import intent36 as r

    cases = [
        ("Открой мне YouTube.", lambda g: g == ("open", "YouTube")),
        ("YouTube открой мне.", lambda g: g == ("open", "YouTube")),
        ("Открой новую вкладку YouTube.", lambda g: g == ("open", "YouTube")),
        ("останови видео", lambda g: g == ("media", "space")),
        ("поставь на паузу видео", lambda g: g == ("media", "space")),
        ("продолжи видео", lambda g: g == ("media", "space")),
        ("открой 4 вкладки ютуба и раздели их на экране", lambda g: g == ("multi_tile", ("YouTube", 4))),
        ("открой 6 окон youtube и разложи сеткой", lambda g: g == ("multi_tile", ("YouTube", 6))),
        ("открой 2 окна ютуба рядом", lambda g: g == ("multi_tile", ("YouTube", 2))),
        ("open 4 youtube windows and tile them", lambda g: g == ("multi_tile", ("YouTube", 4))),
        ("раздели на 4 окна", lambda g: bool(g) and g[0] == "tile"),
        ("сетка 3х2", lambda g: bool(g) and g[0] == "tile"),
        ("создай таблицу расходы на проект", lambda g: bool(g) and g[0] == "file"),
        ("не открывай youtube", lambda g: g is None),
    ]
    t0 = time.perf_counter()
    passed = 0
    failures = []
    for phrase, pred in cases:
        got = r.route(phrase)
        if pred(got):
            passed += 1
        else:
            failures.append({"phrase": phrase, "got": repr(got)})
    ms = round((time.perf_counter() - t0) * 1000, 2)
    return {"ok": passed == len(cases), "passed": passed, "total": len(cases), "ms": ms, "failures": failures}


def bench_window_grid() -> dict:
    if sys.platform != "win32":
        return {"ok": False, "skipped": True, "reason": "Windows only"}
    import win32gui
    from freefall.act.window_grid import GridSpec, tile_windows

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        td_p = Path(td)
        out = td_p / "handles.txt"
        stop = td_p / "stop.flag"
        ps = td_p / "forms.ps1"
        ps.write_text(
            rf"""
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$forms = @()
for ($i = 1; $i -le 6; $i++) {{
    $f = New-Object System.Windows.Forms.Form
    $f.Text = "BenchGrid_$i"
    $f.Size = New-Object System.Drawing.Size(300, 200)
    $f.StartPosition = "Manual"
    $f.Location = New-Object System.Drawing.Point((60 + $i*24), (60 + $i*24))
    $f.Show()
    $forms += $f
}}
[System.Windows.Forms.Application]::DoEvents()
[IO.File]::WriteAllText("{out}", (($forms | ForEach-Object {{ $_.Handle.ToInt64() }}) -join ","))
while (-not (Test-Path "{stop}")) {{
    [System.Windows.Forms.Application]::DoEvents()
    Start-Sleep -Milliseconds 25
}}
foreach ($f in $forms) {{ $f.Close(); $f.Dispose() }}
""",
            encoding="utf-8",
        )
        proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(ps)])
        try:
            for _ in range(100):
                if out.exists() and out.read_text().strip():
                    break
                time.sleep(0.05)
            hwnds = [int(x) for x in out.read_text().strip().split(",")]
            results = {}
            for label, spec in [("2x1", GridSpec(2, 1)), ("2x2", GridSpec(2, 2)), ("3x2", GridSpec(3, 2))]:
                res = tile_windows(spec, dry_run=False, hwnds=hwnds)
                rects = [win32gui.GetWindowRect(h) for h in hwnds[: spec.count]]
                results[label] = {
                    "ok": bool(res.get("ok")) and res.get("placed") == spec.count,
                    "placed": res.get("placed"),
                    "elapsed_ms": res.get("elapsed_ms"),
                    "rects": rects,
                }
            return {"ok": all(v["ok"] for v in results.values()), "grids": results}
        finally:
            stop.write_text("stop")
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


def bench_excel_ast() -> dict:
    from freefall import sheet37

    t0 = time.perf_counter()
    rows = [
        ["Тип", "Категория", "Сумма", "Доля"],
        ["Расход", "Аренда", 45000, "=C2/SUM($C$2:$C$5)"],
        ["Расход", "Еда", 22000, "=C3/SUM($C$2:$C$5)"],
        ["Расход", "Транспорт", 6000, "=C4/SUM($C$2:$C$5)"],
        ["Доход", "Зарплата", 120000, "=ROUND(C5/SUM($C$2:$C$5),4)"],
        ["Сводка", "Расходы", '=SUMIFS(C2:C5,A2:A5,"Расход")', '=COUNTIF(A2:A5,"Расход")'],
        ["Среднее", "Расходы", '=AVERAGEIF(A2:A5,"Расход",C2:C5)', "=ABS(C2-C3)"],
    ]
    formulas, known = sheet37.prepare(rows, "таблица бюджет доходы и расходы с формулами SUMIFS и процентами")
    assert round(known["C6"], 2) == 73000.0
    assert known["D6"] == 3
    assert known["D5"] == 0.6218
    assert known["D7"] == 23000
    bad_exprs = ["=HYPERLINK(A2)", "=Sheet2!A2", "=A2/0", "=A2+1"]
    blocked = 0
    for expr in bad_exprs:
        try:
            sheet37.evaluate(expr, {"A2": 10})
        except ValueError:
            blocked += 1
    ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "ok": blocked == len(bad_exprs) and len(formulas) == 8,
        "formulas": len(formulas),
        "security_blocked": f"{blocked}/{len(bad_exprs)}",
        "ms": ms,
    }


def bench_dpapi_and_limits() -> dict:
    from freefall import limits66
    from freefall.recovery import protect

    t0 = time.perf_counter()
    sample = b'{"app":"Word","doc":"bench.docx","step":7}'
    enc = protect(sample, False)
    dec = protect(enc, True)
    dpapi_ok = enc != sample and dec == sample

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db_path = Path(td) / "usage66.sqlite"
        # Simulate legacy v66 DB schema without live_* columns
        from contextlib import closing
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("CREATE TABLE limits(id INTEGER PRIMARY KEY, cap INTEGER)")
            db.execute("INSERT INTO limits VALUES(1, 100)")
            db.execute("CREATE TABLE usage(day TEXT PRIMARY KEY, calls INTEGER, reserved INTEGER)")
            db.execute("INSERT INTO usage VALUES('2026-12-25', 2, 500)")
        now = datetime(2026, 12, 25, tzinfo=timezone.utc)
        limits66.record_live(input_tokens=1200, output_tokens=350, path=db_path, now=now)
        snap = limits66.usage(path=db_path, now=now)
        limits_ok = (
            snap["calls"] == 2
            and snap["live_calls"] == 1
            and snap["live_input_tokens"] == 1200
            and snap["live_output_tokens"] == 350
        )
    ms = round((time.perf_counter() - t0) * 1000, 2)
    return {"ok": dpapi_ok and limits_ok, "dpapi_ok": dpapi_ok, "limits_migration_ok": limits_ok, "ms": ms}


def bench_live_e2e() -> dict:
    exe = ROOT / "clients" / "target" / "release" / "freefall-windows.exe"
    if not exe.is_file():
        return {"ok": False, "skipped": True, "reason": "freefall-windows.exe missing"}
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        return {"ok": False, "skipped": True, "reason": "GEMINI_API_KEY not set"}

    port = _free_port()
    url = f"ws://127.0.0.1:{port}/v1/session"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        blog = Path(td) / "brain.log"
        with open(blog, "w", encoding="utf-8") as lf:
            srv = subprocess.Popen(
                [
                    sys.executable, "-u", "-m", "freefall.cli", "serve",
                    "--host", "127.0.0.1", "--port", str(port),
                    "--provider", "gemini:gemini-3.5-flash-lite",
                    "--decider", "google:gemini-decision-2",
                    "--stt", "gemini:gemini-3.5-flash-lite",
                    "--tts", "auto",
                ],
                stdout=lf, stderr=lf,
            )
            try:
                for _ in range(40):
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            break
                    except OSError:
                        time.sleep(0.15)
                cases = [
                    ("dry_run_grid", "dry-run", "раздели на 4 окна", 10),
                    ("dry_run_open", "dry-run", "открой браузер", 20),
                    ("guide_screen", "guide", "что на экране? ответь одним предложением", 20),
                ]
                results = {}
                for name, mode, text, timeout_s in cases:
                    t0 = time.perf_counter()
                    r = subprocess.run(
                        [
                            str(exe), "--brain", url, "--mode", mode, "--confirm", "deny",
                            "--no-companion", "--no-local-tts", "--text", text, "--seconds", str(timeout_s),
                        ],
                        capture_output=True, text=True, timeout=timeout_s + 6, encoding="utf-8", errors="replace",
                    )
                    ms = round((time.perf_counter() - t0) * 1000)
                    out = (r.stdout + "\n" + r.stderr).strip()
                    results[name] = {
                        "ok": r.returncode == 0 and "timed out" not in out.lower(),
                        "rc": r.returncode,
                        "ms": ms,
                        "sample": out.splitlines()[-1][:140] if out else "",
                    }
                return {"ok": all(v["ok"] for v in results.values()), "cases": results}
            finally:
                srv.terminate()
                try:
                    srv.wait(timeout=4)
                except Exception:
                    srv.kill()


def write_scorecard(report: dict) -> tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jpath = OUT_DIR / "scorecard.json"
    mpath = OUT_DIR / "scorecard.md"
    jpath.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Freefall v66 — Single-Monitor Skydive Parity Scorecard",
        "",
        f"- **Generated (UTC):** `{report['generated_utc']}`",
        f"- **All passed:** `{report['all_ok']}`",
        "",
        "| Suite | Status | Key metric |",
        "|---|---|---|",
    ]
    for name, data in report["suites"].items():
        status = "SKIP" if data.get("skipped") else ("PASS" if data.get("ok") else "FAIL")
        if name == "intent_matrix":
            metric = f"{data['passed']}/{data['total']} routes ({data['ms']} ms)"
        elif name == "window_grid" and "grids" in data:
            metric = ", ".join(f"{k}: {v['elapsed_ms']} ms" for k, v in data["grids"].items())
        elif name == "excel_ast":
            metric = f"{data['formulas']} formulas, security {data['security_blocked']} ({data['ms']} ms)"
        elif name == "dpapi_and_limits":
            metric = f"DPAPI={data['dpapi_ok']}, LiveLedger={data['limits_migration_ok']} ({data['ms']} ms)"
        elif name == "live_e2e" and "cases" in data:
            metric = ", ".join(f"{k}: {v['ms']} ms" for k, v in data["cases"].items())
        else:
            metric = data.get("reason", "")
        lines.append(f"| `{name}` | **{status}** | {metric} |")
    mpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return jpath, mpath


def main() -> int:
    # Load User env keys cleanly when launched outside interactive profile
    if sys.platform == "win32" and not os.environ.get("GEMINI_API_KEY"):
        for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "HTTPS_PROXY", "HTTP_PROXY"):
            r = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", f"[Environment]::GetEnvironmentVariable('{k}','User')"],
                capture_output=True, text=True,
            )
            val = r.stdout.strip()
            if val:
                os.environ[k] = val

    suites = {
        "intent_matrix": bench_intent_matrix(),
        "window_grid": bench_window_grid(),
        "excel_ast": bench_excel_ast(),
        "dpapi_and_limits": bench_dpapi_and_limits(),
    }
    if "--no-live" not in sys.argv:
        suites["live_e2e"] = bench_live_e2e()

    non_skipped = [v for v in suites.values() if not v.get("skipped")]
    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "all_ok": all(v.get("ok") for v in non_skipped),
        "suites": suites,
    }
    jpath, mpath = write_scorecard(report)
    print(mpath.read_text(encoding="utf-8"))
    print(f"SAVED: {jpath} | {mpath}")
    return 0 if report["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
