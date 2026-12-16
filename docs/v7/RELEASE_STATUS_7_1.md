# MSAS 7.1.0-rc.1: release status (candidate, NOT a public release)

Supersedes the status table in `RELEASE_STATUS.md` (the V7.0 pre-stabilization record). Written from the stabilization receipts; where
something was not run it says so. Version source of truth: `VERSION` = `7.1.0-rc.1`.

## What is built and how far it was verified

| Item | State |
|---|---|
| Windows x64 installer `MSAS_7.1.0-rc.1_Setup_x64.exe` | Built locally from commit `8ea429b` (SHA-256 `e8b6bf9acb9ae94082af87c58e2bb66719d8885653757111d0a09ee6978220f0`, 12,273,862 bytes), unsigned. Packaged self-test, engine parity (21 datasets), WebView2 GUI run and an install / upgrade / uninstall cycle into a temp directory passed. **STALE:** it predates the feedback upgrade and the payload-hygiene fix; rebuild from the final commit before distributing. |
| macOS universal2 DMG | Built by GitHub Actions run 49738468046 (commit `8ea429b`); full gate on the runner passed. The artifact digest was not recorded locally (download needs authentication). Never run by a person on a Mac, not notarized, the arm64 slice was never executed. |
| Linux/Docker | Not built or run (no Docker on the build host). I31 restore drill NOT run. |
| Auto-update (I30) | Not built. |
| Telegram, iOS, APNs, mobile PWA | Frozen; code kept. |

## Issue ledger (the ones that were open or easy to over-read)

| Id | State |
|---|---|
| I01 tamper test could pass vacuously | FIXED with negative controls |
| I02 one version number | FIXED in source (`VERSION` drives health, builders, workflows, standalone meta) |
| I03 independent review of the final SHA | PARTIAL: review of `8ea429b` (ACCEPT_WITH_CONDITIONS) and of the feedback upgrade at `2999067` (ACCEPT_WITH_CONDITIONS). Later commits (the fixes for those conditions) were verified by the full gates, not by a second independent review. |
| I06 XAU40 values | OWNER DECISION (unchanged, golden fixtures untouched) |
| I19 engine budget | PARTIAL: receive-to-paint p95 54.5 ms; warm-final engine budget of 10 ms holds only up to about 3k candles (79 ms at 20k) |
| I24 XAU/FX/equity sources | BLOCKED (no licensed free source) |
| I25 soak | Tooling only for 3 h / 24 h. A 30-minute run on the final candidate is recorded in `FEEDBACK_UPGRADE_HANDOVER.md` (not the full requirement) |
| I28 Windows installer | Built, but stale (see above) |
| I31 private service / restore | NOT verified |
| I34 evidence fragmentation, CI artifact retention | NOT addressed: receipts live in untracked private folders; CI artifact retention is the repository default |

## Facts the earlier text over-claimed or left out

* CI actions are pinned by SHA except `ios.yml` (frozen workflow, one unpinned reference).
* The main CI workflow `ci.yml` was not run on GitHub for this branch (it is not a `feat/**` push).
* The stress policy-gap counter reports 16 cases in the 360-case gate configuration where a Close was already outside after a role assignment; they are covered by the Close-only
  regression and listed in the stress report, not resolved by new policy.
* Browser gate numbers in older notes are for older SHAs; the numbers for the final candidate are in `FEEDBACK_UPGRADE_HANDOVER.md`.
* The native engine binary hash (`99de4731...4391`) belongs in `BUILD_MANIFEST.json`; the bundled QuickJS licence download is not hash-checked.
* Open low-severity items from the independent review: `MSAS_ALLOW_INSECURE_BIND=1` is baked into the Docker image (move it to compose
  before exposing the image), `app/server.py` re-reads the global live manager in the event-stream loop (shutdown-time 500), the HTTP `Server`
  header still says `MarketStructureStudio/5.0`, and the server-status override in `static/settings.js` has no dedicated mutation test.
