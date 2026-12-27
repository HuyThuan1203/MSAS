# V7.1 CI remediation: handover for review

Written for: the owner/reviewer who will check the fix branch before it is merged to `main`.

## 1. Where the code is

| Item | Value |
|---|---|
| Fix branch (remote) | `feat/v71-cross-platform-release` |
| Code commits | `4fed8e8`, `d17eae5`, `fb1e7e1` on top of `ccfb724`; a fourth, docs-only commit adds this file |
| `main` | fast-forwarded to the branch tip once CI on that exact SHA was green (see the git log for the SHA). No tag, no release, no PR |
| Green CI on the code tip | GitHub Actions run `49978433656` at `fb1e7e1`: browser-e2e, test-python 3.10 and 3.12, stress-qa, test-windows-csv-checkout, test-structure, docker-build all success. The docs-only commit has its own run on the final SHA |
| Red CI being fixed | runs `49860352695` and `49860323327` at `ccfb724` |

Review the change:

```
git fetch origin
git log --oneline origin/main..origin/feat/v71-cross-platform-release
git diff origin/main...origin/feat/v71-cross-platform-release --stat   # 13 files, +138/-12
```

Merge path, if accepted: fast-forward `main` to the tip (history is linear). No force-push.

## 2. What was wrong and what changed

Full evidence and before/after output: `docs/history/CI_ROOT_CAUSE.md`.

| # | Failure | Root cause | Fix | Files |
|---|---|---|---|---|
| 1 | `test_connection_closed_by_venue` (test-python) | The fake venue called `close()` while another thread was blocked in `recv()` on the same socket. On Linux the kernel then keeps the connection open and sends no FIN. The client classifier was right; the harness was wrong. | The harness now ends sockets with `shutdown(SHUT_RDWR)`. The assertion set was not widened. Added negative controls: close frame gives `closed_by_venue`, a TCP reset is not `connected`, a silent open socket stays `connected_no_data`. | `tests/v71_provider_ws_harness.py`, `tests/test_v71_provider_reach.py` |
| 2 | Narrow-width top bar (768x600) wraps to 75 px instead of 48 px on Linux (DejaVu Sans is wider than Segoe UI) | Source chip did not shrink | `.chip-source` gets a flex basis and `min-width:0` inside the max-840px block. `nowrap` was tried and rejected: the live badge then covered the language select. | `static/studio.css` |
| 3 | Help diagram H08 body colour sample | The sample landed on the dotted known-at line, the wick or the 1 px border | The sample is taken off-centre, on an interior row far from every dot and level line. The expected colour and tolerance are unchanged. | `tests/test_fb_b2_help.py` |
| 4 | `GET /favicon.ico 404` and "console HTTP 404" in teardown | The page had no icon, and new headless Chromium requests one | Inline self-contained SVG data-URI icon in the chart tokens. 404 is not suppressed. The offline build is unchanged in kind. | `static/index.html`, `dist/MSAS_Standalone_Offline.html` |
| 5 | Gate logs lost on failure | `qa_gate.py` kept only a tail | Full stdout/stderr per step in `qa-artifacts/gate-logs/NN-<slug>.log`. The CI browser job already uploads `qa-artifacts/`. | `scripts/qa_gate.py` |
| 6 | Policy text contradicted the engine (P-4) | `CLAUDE.md` and `SKILL.md` said to render S+, C and B all on the chart | Replaced by the one-active-reversal-slot rule. C and coincident B+C stay in the append-only audit. | `CLAUDE.md`, `.claude/skills/msas-engineering/SKILL.md`, `docs/v7/FEEDBACK_ENGINE_NOTES.md` |

Untouched: `static/engine.js`, `static/advanced_engine.js`, fixtures, golden values (XAU40/XAU48), production flags, FVG classifier (still off).

## 3. Honest limits

- **The 32 browser failures in CI were not reproduced locally.** On Windows, the baseline `ccfb724` passed 672/672 in both headless modes. On Linux (WSL, Chromium 160) it failed 5 of 672: the WS test, the 768x600 viewport at two device pixel ratios, and H08 at two device pixel ratios. All 5 are fixed.
- The favicon is a confirmed mechanism, **not proven** to explain all 32. The CI job logs and artifacts require a login and cannot be read from here. The green run `49978433656` shows the fix branch passes on the real runner, but the original 32 were never inspected one by one.
- **Not verified:** Python 3.12 on Linux locally, macOS, packaged WebView, push channels (Telegram/iOS/APNs/PWA are frozen), 3 h / 24 h soak, private Docker restore.
- **No independent agent review of the final SHA was done.** The owner inspected the Help UI on this branch in a browser and approved the merge; that is an owner acceptance, not a code review.
- The Help drawer (H01-H13) exists only in this line of code. Builds made from `feat/v7-realtime-ecosystem` still show the old "Using MSAS Offline" dialog; deploy from `main`.

## 4. Local evidence (before CI)

| Gate | Result |
|---|---|
| Linux unittest, new headless | 675 OK, skipped=2 |
| `qa_gate.py --browser`, Windows at `d17eae5` | PASS 47/0/0; E2E 224/0 and 298/0 |
| `qa_gate.py --stress`, Windows | PASS 44/0/0 |
| `offline_smoke.py` | PASS desktop and mobile |
| WS test repeated on Linux | 20/20 |
| `git diff --exit-code dist/MSAS_Standalone_Offline.html` after rebuild | clean (built twice, reproducible) |

## 5. Owner decisions still open (not resolved by this branch)

P-1, P-2, P-3, EDGE-1, EDGE-2, F4, and the FVG numeric gates. Details are in `docs/v7/FEEDBACK_ENGINE_NOTES.md`.
P-2 in particular: a bar whose internal-reversal CISD B takes the single slot is shown, not hidden, and labelled unresolved. The recommendation is to separate "CISD early warning" from confirmed Major, but the owner decides.

## 6. What remains before a release candidate

1. (Optional, recommended) independent code review of `4fed8e8..fb1e7e1` (harness, CSS, sampling test, favicon).
2. Confirm CI on `main` at the merged SHA.
3. Build macOS from the new `main` SHA with `desktop-macos.yml` (ad-hoc signed, not notarized), then inspect the SHA, architecture and hash, and test on a real Mac.
4. Rebuild the Windows installer from the final SHA. The existing `MSAS_7.1.0-rc.1_Setup_x64.exe` and the old DMG (run `49738468046` at `8ea429b`) are stale; do not reuse them.
5. The owner decides the RC scope. No public release before that.

## 7. Rollback

All changes are on a separate branch. Until `main` is fast-forwarded nothing needs rolling back: delete or ignore the branch. After a fast-forward, `git revert fb1e7e1 d17eae5 4fed8e8` as new commits. Never force-push.

RELEASE STATUS: **CI fixed and merged to `main`; no release candidate declared.** Still open: macOS build and real-Mac test, owner decisions (section 5), RC scope, fresh Windows installer from the final SHA.
