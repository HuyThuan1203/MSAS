#!/usr/bin/env python3
"""Single MSAS quality gate: stdlib local tests, optional browser and Docker.

Local (Python 3.10+, no admin or pip): python scripts/qa_gate.py
On CI: python scripts/qa_gate.py --browser --require-node
Docker requires a working Docker daemon: --docker
This command has no installation side effects; a failing/missing gate is explicit.
--jobs N runs the unittest modules and node suites N at a time (default: a third of the CPUs, at most 6); the checks and the
exit code are the same. --jobs 1 runs everything one after another, with one unittest discovery.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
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
    # Feedback 4 lane A: magnet, Shift lock, validation, presets, per-drawing history
    "tests/test_fb4_drawing_core.js",
    # Feedback 4 lane C: news placement, grouping, validation, catalogue
    "tests/test_fb4_news_core.js",
    # Feedback 4 B: local higher timeframes and the two-chart protocol
    "tests/test_fb4_resample.js", "tests/test_fb4_layout_protocol.js",
    # Feedback 5 F4: New York clock (vs Intl, 2000-2040) and the sessions indicator (rules, prefix, brute-force differential)
    "tests/test_fb5_market_time.js", "tests/test_fb5_sessions.js",
    # Feedback 6: Fibonacci words, drawing templates, session timeframes
    "tests/test_fb6_core.js",
    "tests/test_stream_causal.js",
    "tests/test_v6_stream.js", "tests/test_v6_source_oracle.js", "tests/test_v6_fvg.js", "tests/test_v6_checkpoint.js",
    # Feedback 4: the replay path of studio.js equals the cold engines at every index, in every visiting order
    "tests/test_fb4_replay_parity.js",
)
# --jobs > 1: these assert wall-clock limits (frame cost, queue latency, "the producer never waits", server start-up), so they run
# alone after the parallel part. A new test with a time limit belongs here; never raise its limit instead.
EXCLUSIVE = {
    "test_v71_ui_interaction.py", "test_v71_ui_live.py", "test_fb4_perf_browser.py", "test_api.py",
    "test_v71_plugin_isolation.py", "test_v7_plugins.py", "test_v7_diagnostics.py", "test_v7_notify.py",
    "test_fb5_notify_channels.py",
}
# Longest first, so no long suite is left to run alone at the end of the parallel part (measured 2026-12-24; order only).
LONGEST = (
    "test_fb_b1_annotation.py", "test_fb_u1_viewport.py", "test_fb2_ui_browser.py", "test_v6_checkpoint.js", "test_v71_db_cutover.py",
    "test_fb3_ui_browser.py", "test_v71_desktop_parity.js", "test_fb4_replay_parity.js", "test_v71_parity.js",
)


LOG_DIR = ROOT / "qa-artifacts" / "gate-logs"     # git-ignored; CI uploads it so a red job is diagnosable in full
_LOG_SEQ = [0]
_REPORT = threading.Lock()    # one step prints and saves its log at a time
# The skip reasons of the browser modules (tests/v71_ui_harness.py require_browser, tests/test_fb2_offline_file.py).
NO_BROWSER = r"(?i)playwright not installed|chromium not launchable"
REQUIRE_BROWSER = False       # --browser: a browser module that could not start its browser is a failure


def unittest_verdict(text: str) -> tuple[str, list[str]]:
    """Exit code 0 of a unittest run also means "everything was skipped": a run that executed no test is a SKIP, never a PASS."""
    skipped = [line.strip()[:400] for line in text.splitlines() if re.search(r"\bskipped ['\"]", line)]
    if REQUIRE_BROWSER and any(re.search(NO_BROWSER, line) for line in skipped):
        return "FAIL", [line for line in skipped if re.search(NO_BROWSER, line)][:40]
    ran = re.findall(r"^Ran (\d+) tests?", text, re.M)
    # A skipped setUpModule / setUpClass is reported as one skip but is no test of the "Ran N" count.
    tests = sum(not line.startswith(("setUpModule", "setUpClass")) for line in skipped)
    return ("SKIP" if ran and int(ran[-1]) <= tests else "PASS"), []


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


def report_step(label: str, argv: list[str], completed, seconds: float) -> dict:
    detail = (completed.stdout + completed.stderr).strip()
    log = save_log(label, f"$ {' '.join(argv)}\n[exit {completed.returncode}]\n--- stdout ---\n{completed.stdout}\n--- stderr ---\n{completed.stderr}")
    status = "PASS" if completed.returncode == 0 else "FAIL"
    # The tail alone can hide the one line that matters: always show (and report) the failing checks.
    failed = [line[:400] for line in detail.splitlines()
              if line.startswith(("FAIL", "ERROR:"))][:40] if status == "FAIL" else []
    if status == "PASS" and "unittest" in argv:
        status, failed = unittest_verdict(completed.stderr)
    if detail:
        print(detail[-2500:])
    if failed:
        print("failing checks:", *failed, sep="\n  ")
    print(f"[{status}] {label} ({seconds:.2f}s)")
    result = {"name": label, "status": status, "exit_code": completed.returncode}
    if log:
        result["log"] = log
    if status == "FAIL":
        result.update(failed=failed, tail=detail[-2500:])
        if log:
            print(f"full log: {log}")
    return result


def run(label: str, argv: list[str], timeout: int = 120, env: dict | None = None) -> dict:
    started = time.monotonic()
    try:
        completed = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=timeout, check=False,
                                   env={**os.environ, **env} if env else None)
        with _REPORT:
            return report_step(label, argv, completed, time.monotonic() - started)
    except (OSError, subprocess.TimeoutExpired) as exc:
        with _REPORT:
            print(f"[FAIL] {label}: {exc}")
            # A step that ran out of time still shows how far it came.
            text = "\n".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else x for x in (getattr(exc, "stdout", None), getattr(exc, "stderr", None)) if x)
            log = save_log(label, f"$ {' '.join(argv)}\n{exc}\n{text}")
        return {"name": label, "status": "FAIL", "error": str(exc), "tail": f"{exc}\n{text[-2400:]}", **({"log": log} if log else {})}


def run_all(steps: list[tuple], jobs: int) -> list[dict]:
    """Run (label, argv, timeout) steps; results in the given order. With jobs > 1 the EXCLUSIVE ones run alone at the end."""
    if jobs == 1:
        return [run(*step) for step in steps]
    name = lambda i: Path(steps[i][1][-1]).name
    rank = lambda i: LONGEST.index(name(i)) if name(i) in LONGEST else len(LONGEST)
    # compileall too: on Windows it cannot replace a .pyc file that a running suite is reading.
    tail = [i for i in range(len(steps)) if name(i) in EXCLUSIVE or "compileall" in steps[i][1]]
    with ThreadPoolExecutor(jobs) as pool:
        # The timeout only stops a hanging suite; on a loaded machine a healthy one needs several times its usual time.
        futures = {i: pool.submit(run, *steps[i][:2], steps[i][2] * 5) for i in sorted(set(range(len(steps))) - set(tail), key=rank)}
        results = {i: f.result() for i, f in futures.items()}
    results.update((i, run(*steps[i])) for i in tail)
    return [results[i] for i in range(len(steps))]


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
    parser.add_argument("--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 1) // 3)),
                        help="Suites to run at the same time (default: a third of the CPUs, at most 6); 1 = one after another")
    parser.add_argument("--json-report", type=Path, help="Write machine-readable QA report")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    global REQUIRE_BROWSER
    REQUIRE_BROWSER = args.browser
    results: list[dict] = []
    unittests = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    # Per file through discovery, not `python -m unittest tests.x`: the modules import each other from tests/.
    steps = [("Python unittest: data/API/schema", unittests, 1800)] if args.jobs == 1 else [
        (f"Python unittest: {file.name}", [*unittests, "-p", file.name], 1800) for file in sorted((ROOT / "tests").glob("test*.py"))]
    steps += [("Python compile: backend and tests", [sys.executable, "-m", "compileall", "-q", "app", "scripts", "tests"], 120),
              ("Secret scan: tracked files and git history", [sys.executable, "scripts/v71_secret_scan.py", "--history"], 300)]
    node = shutil.which("node")
    if node:
        for file in sorted((ROOT / "static").glob("*.js")):
            steps.append((f"Syntax {file.name}", [node, "--check", str(file)], 120))
        steps += [(suite, [node, suite], 120) for suite in NODE_SUITES]
    results += run_all(steps, args.jobs)
    if not node:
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
    if os.environ.get("GITHUB_ACTIONS"):       # readable on the run page without opening the full log (GitHub keeps ten per step)
        escape = lambda text: text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        for x in [x for x in results if x["status"] == "FAIL"][:10]:
            tail = str(x.get("tail") or x.get("reason") or "")
            print(f"::error title=Gate: {escape(x['name'])}::{escape(tail[-3000:]) or 'no output'}")
    return int(report["summary"]["FAIL"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
