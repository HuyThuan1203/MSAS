# CI root cause: post-merge failures on ccfb724 (7.1.0-rc.1)

Scope: the two GitHub push runs at `ccfb724` were red in `test-python` (3.10, 3.12) and `browser-e2e`. This file records
what was reproduced, what was changed, and what is still unproven. Evidence level is stated per item.

## How it was reproduced

The CI logs and artifacts are not readable without a GitHub login, so the failures were reproduced locally on Linux:
Ubuntu 22.04 (WSL), Python 3.10.12, Playwright 1.66 with Chromium 160 (user-space install, no root), Node 20.20.2.
`ccfb724` run in an isolated copy gives **5 failures of 672 tests** on Linux. The same tree gives 672/672 on Windows.

| # | Failing test (Linux, `ccfb724`) | Root cause | Evidence |
|---|---|---|---|
| 1 | `test_v71_provider_reach.TestWs.test_connection_closed_by_venue` | Test harness defect. The script called `conn.close()` while the harness reader thread was blocked in `recv()` on the same socket. On Linux the kernel keeps the connection open until that call returns, so no FIN was sent and the client (correctly) reported `connected_no_data`. Not a client bug. | Reproduced 3/3 on Linux before, 20/20 OK after; negative controls added |
| 2 | `test_fb_b1_shell.TestLayout.test_t38_viewports_and_dpr` (768x600 at DPR 1 and 2) | Top bar wrapped to a second row (75 px, expected 48 px). On Linux the generic `sans-serif` is DejaVu Sans, wider than Segoe UI, so the source chip pushed the Help button to row two. | Measured per child box; fixed by one nowrap row at 521-840 px with a shrinking source chip |
| 3 | `test_fb_b2_help.TestT35Diagrams/TestT35Dpr2.test_t35_every_diagram_dpr1/2` (H08, candle 19) | Test sampling defect. In the 379 px drawer a body is about 8 px tall; the sample point at the body centre column hit the dotted known-at line and the close dot. Renderer output is correct. | Pixel column dumped in the failing context; sample moved off the centre column and away from dots and level lines. The token colour check is unchanged (tolerance 0 for up bodies). |

## Favicon (R2 candidate)

Confirmed mechanism: Chromium's full ("new") headless mode requests `/favicon.ico`; the server answered 404; the console text
("Failed to load resource ... 404") does not contain the word "favicon", so the test filters (`'favicon' not in m.text`)
do not drop it and every test that asserts an empty console fails in `tearDown`. A `<link rel="icon">` with an inline data URI
(`static/index.html`) removes the request. Verified with a real browser on Windows and Linux (no 4xx response, no console error),
and the offline single-file build stays network-free (`scripts/offline_smoke.py` PASS).

**Not proven:** that this explains the 32 browser failures reported by CI. With the default Chromium and with the full
headless channel, `ccfb724` showed no favicon failure in the test suite on Windows or Linux. The 32 failures are NOT reproduced
here. Whether they are gone can only be shown by a GitHub Actions run on the candidate SHA, with the full logs this change now saves
(`qa-artifacts/gate-logs/`, uploaded by the browser job's `if: always()` step).

## Other changes

- `scripts/qa_gate.py` saves the full stdout/stderr of every step to `qa-artifacts/gate-logs/NN-<step>.log` (git-ignored) and records
  the path in the JSON report; the console still prints only the tail.
- P-4: `CLAUDE.md` and `.claude/skills/msas-engineering/SKILL.md` now state the one-active-reversal-slot rule.

## Not done / still open

P-1, P-2, P-3, EDGE-1, EDGE-2, F4 and the FVG gates need owner decisions and are unchanged. No engine, fixture, golden value or
production flag was touched. The 3 h / 24 h provider soak, real macOS hardware, push channels and a private Docker restore are separate gates.
