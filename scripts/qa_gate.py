#!/usr/bin/env python3
"""Single MSAS quality gate: stdlib local tests, optional browser and Docker.

Local (Python 3.10+, no admin or pip): python scripts/qa_gate.py
On CI: python scripts/qa_gate.py --browser --require-node
Docker requires a working Docker daemon: --docker
This command has no installation side effects; a failing/missing gate is explicit.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
NODE_SUITES = (
    "tests/test_source_cases.js",
    "tests/test_sample_replay.js",
    "tests/test_advanced_structure.js",
    "tests/test_major_selection.js",
    "tests/test_major_rolling_reversal.js",
    "tests/test_mss_cisd.js",
    "tests/test_fvg.js",
    "tests/test_ui_theme_i18n.js",
    "tests/test_immediate_swings.js",
    "tests/test_v71_parity.js",
    "tests/test_v71_signal_semantics.js",
    "tests/test_v71_stream_ui.js",
    "tests/test_v71_desktop_parity.js",
    "tests/test_v71_ui_settings.js",
    "tests/test_v71_ui_badge.js",
    "tests/test_fb_projection.js", "tests/test_fb_projection_mutants.js", "tests/test_fb_engine_edges.js",
    "tests/test_fb_help_catalog.js", "tests/test_fb_fvg_research.js", "tests/test_fb_b2_diagram.js", "tests/test_fb_b1_labels.js",
    # Feedback 2 (Major slot = confirmed S+ only; FVG display eligibility): kit acceptance, extended REV/FVG, raw-chronology pin, 40 mutants
    "tests/test_fb2_kit_acceptance.js", "tests/test_fb2_reversal_extended.js", "tests/test_fb2_fvg_extended.js",
    "tests/test_fb2_engine_chronology.js", "tests/test_fb2_mutants.js", "tests/test_fb2_ui_wiring.js",
    # Feedback 3 (engine v7.2): Inside-Bar MSS confirmation A1-A8, pullback filter B1-B7, real Bybit examples, stream/checkpoint, 30 mutants
    "tests/test_fb3_engine.js",
    "tests/test_stream_causal.js",
    "tests/test_v6_stream.js", "tests/test_v6_source_oracle.js", "tests/test_v6_fvg.js", "tests/test_v6_checkpoint.js",
)


LOG_DIR = ROOT / "qa-artifacts" / "gate-logs"     # git-ignored; CI uploads it so a red job is diagnosable in full
_LOG_SEQ = [0]


def save_log(label: str, text: str) -> str | None:
    """Full, untruncated output of one gate step (the console keeps only the tail)."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        _LOG_SEQ[0] += 1
        slug = "".join(c if c.isalnum() else "-" for c in label)[:60].strip("-")
        path = LOG_DIR / f"{_LOG_SEQ[0]:02d}-{slug}.log"
        path.write_text(text, encoding="utf-8")
        return path.relative_to(ROOT).as_posix()
    except OSError:
        return None


def run(label: str, argv: list[str], timeout: int = 120, env: dict | None = None) -> dict:
    started = time.monotonic()
    try:
        completed = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=timeout, check=False,
                                   env={**os.environ, **env} if env else None)
        detail = (completed.stdout + completed.stderr).strip()
        log = save_log(label, f"$ {' '.join(argv)}\n[exit {completed.returncode}]\n--- stdout ---\n{completed.stdout}\n--- stderr ---\n{completed.stderr}")
        status = "PASS" if completed.returncode == 0 else "FAIL"
        # The tail alone can hide the one line that matters: always show (and report) the failing checks.
        failed = [line[:400] for line in detail.splitlines()
                  if line.startswith(("FAIL", "ERROR:"))][:40] if status == "FAIL" else []
        if detail:
            print(detail[-2500:])
        if failed:
            print("failing checks:", *failed, sep="\n  ")
        print(f"[{status}] {label} ({time.monotonic() - started:.2f}s)")
        result = {"name": label, "status": status, "exit_code": completed.returncode}
        if log:
            result["log"] = log
        if status == "FAIL":
            result.update(failed=failed, tail=detail[-2500:])
            if log:
                print(f"full log: {log}")
        return result
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[FAIL] {label}: {exc}")
        return {"name": label, "status": "FAIL", "error": str(exc)}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):  # cp1252 consoles cannot print child UTF-8 output
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-node", action="store_true",
                        help="Fail if Node.js is not installed (recommended in CI)")
    parser.add_argument("--browser", action="store_true",
                        help="Run optional Playwright Chromium UI test against localhost server")
    parser.add_argument("--docker", action="store_true",
                        help="Build Docker image (requires Docker daemon)")
    parser.add_argument("--stress", action="store_true",
                        help="Run deterministic synthetic market/regression test and create report")
    parser.add_argument("--stress-cases", type=int, default=360,
                        help="Number of generated random OHLC scenarios (default 360)")
    parser.add_argument("--stress-bars", type=int, default=128,
                        help="Candles in each generated scenario (default 128)")
    parser.add_argument("--stress-seed", type=int, default=20261118,
                        help="Fixed random seed (default 20261118)")
    parser.add_argument("--json-report", type=Path, help="Write machine-readable QA report")
    args = parser.parse_args()
    results: list[dict] = []
    results.append(run("Python unittest: data/API/schema", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], timeout=1800))
    results.append(run("Python compile: backend and tests", [sys.executable, "-m", "compileall", "-q", "app", "scripts", "tests"]))
    results.append(run("Secret scan: tracked files and git history", [sys.executable, "scripts/v71_secret_scan.py", "--history"], timeout=300))
    node = shutil.which("node")
    if node:
        for file in sorted((ROOT / "static").glob("*.js")):
            results.append(run(f"Syntax {file.name}", [node, "--check", str(file)]))
        for suite in NODE_SUITES:
            results.append(run(suite, [node, suite]))
    else:
        status = "FAIL" if args.require_node else "SKIP"
        print(f"[{status}] Node.js not available; JS regression suite not executed")
        results.append({"name": "Node.js regression suite", "status": status,
                        "reason": "Optional for local runtime, required for full CI"})
    if args.stress:
        if not node:
            results.append({"name":"Deterministic market stress", "status":"FAIL", "reason":"Node.js required for stress"})
        else:
            results.append(run("Deterministic synthetic OHLC stress / S+ C B / no-lookahead",
                [node,"scripts/qa/stress_qa.js",f"--cases={args.stress_cases}",
                 f"--bars={args.stress_bars}",f"--seed={args.stress_seed}",
                 "--out=qa-artifacts/stress-report.json"],timeout=150))
            # Feedback 3: the same independent oracles with the pullback filter open (V7.1 Major selection); the Inside-Bar gate is checked in both.
            results.append(run("Deterministic synthetic OHLC stress, pullback filter open (V7.1 selection)",
                [node,"scripts/qa/stress_qa.js",f"--cases={args.stress_cases}",
                 f"--bars={args.stress_bars}",f"--seed={args.stress_seed}","--policy=open",
                 "--out=qa-artifacts/stress-report-open.json"],timeout=150))
            results.append(run("Generate reproducible stress dashboard and ledger",
                [sys.executable,"scripts/qa/report_stress.py",
                 "--report","qa-artifacts/stress-report.json",
                 "--output","qa-artifacts/stress-dashboard.html"],timeout=30))
    if args.browser:
        results.append(run("Playwright browser UI + API integration",
                           [sys.executable, "scripts/browser_smoke.py"], timeout=150))
        results.append(run("SSE live parity", [sys.executable, "scripts/v6_browser_parity.py"], timeout=180))
        results.append(run("Rendered chart vs engine parity (V7.1)", [sys.executable, "scripts/qa/v71_render_parity.py"], timeout=240))
        results.append(run("Drawing tools / feed toggle / responsive E2E", [sys.executable, "scripts/ui_tools_e2e.py"], timeout=600))
        results.append(run("V7 settings / status badge E2E", [sys.executable, "scripts/v7_ui_settings_e2e.py"], timeout=600))
        # Chromium on the single-file offline build (S+ only in the slot; B/C audit-only; default and open pullback filter). Built into
        # qa-artifacts so the committed dist/ file is not touched by a local gate run.
        offline = ROOT / "qa-artifacts" / "MSAS_Standalone_Offline.gate.html"
        built = run("Build offline single-file HTML (gate copy)", [sys.executable, "scripts/build_standalone.py", "--output", str(offline)], timeout=120)
        results.append(built)
        if built["status"] == "PASS":
            results.append(run("Chromium offline single-file UI: EN/VI, S+ only, B/C audit, import, no-network",
                               [sys.executable, "scripts/offline_smoke.py"], timeout=300, env={"MSAS_OFFLINE_HTML": str(offline)}))
    if args.docker:
        docker = shutil.which("docker")
        if docker:
            results.append(run("Docker build", [docker, "build", "-t", "msas:quality-gate", "."], timeout=240))
        else:
            print("[FAIL] Docker not installed")
            results.append({"name": "Docker build", "status": "FAIL", "reason": "Docker not installed"})
    report = {"tool": "msas-qa-gate", "version": "1.0", "checks": results,
              "summary": {name: sum(x["status"] == name for x in results)
                          for name in ("PASS", "FAIL", "SKIP")}}
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("RESULT", report["summary"])
    return int(report["summary"]["FAIL"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
