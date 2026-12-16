# V7 release status

> This is the V7.0 record. The 7.1.0-rc.1 stabilization status is in `RELEASE_STATUS_7_1.md`; the feedback upgrade is in `FEEDBACK_UPGRADE_HANDOVER.md`.

**Verdict: PARTIAL. Ready for owner review on a pull request; not released, not merged, not deployed.**

- Branch `feat/v7-realtime-ecosystem`, based on `d85bc7e`. Final product code: `58dfc4d`. `3db5682` only fixes a timing race in a browser test; later commits change documents only.
- Test gate on a fresh clone of `3db5682` (Windows, Python 3.10, Node 24): 30 of 30 checks pass, with 240 unit tests and 377 browser checks. The run before it, on `58dfc4d`, was 29 of 30 because of that race.

| Gate | Verdict | Evidence | What is missing |
|---|---|---|---|
| G0 baseline | PARTIAL | V6 latency measured live | QA read the baseline log but did not run it again |
| C0 contract | PASS | Contract and schema tests | - |
| G1 real-time gateway | PARTIAL | 1 h soak on two series, 0 corrections; gap recovery tests | The pack asks for 3 h and 24 h. The owner accepted 1 h, then 15 min |
| G2 storage | PASS | Migration, crash and restart tests | - |
| G3 latency and load | PASS | 15 min browser runs, 100 series x 20 clients | Localhost only. Last commit p95 20.2 ms against a 20 ms target |
| G4A web and desktop UI | PARTIAL | 157 settings checks, drawing tools, gap display | Desktop executables not built |
| G4B iPhone and private service | BLOCKED | Source and workflow are in the repository | Needs a Mac with Xcode, an Apple account and a Docker host |
| G5A Telegram | PARTIAL | Fake transport only | A real bot token and one approved test message |
| G5B plugins and diagnostics | PASS | Isolation and redaction tests | Plugins run inside the server process |
| G6 independent QA | PARTIAL | Four rounds, see `INDEPENDENT_QA.md` | No independent review of `58dfc4d` |

## Market-structure rules

V7 did not change the swing, Major, Internal, MSS, CISD or FVG rule engines. The Major and Internal policies are still provisional, as in V6.

## Owner decisions

1. `VERSION` says `5.4.0-major-rolling` and `/api/health` says `5.5.0`. Choose one number for V7.
2. XAU40 expects MH 3996.50 and ML 3991.00 since V5.5. This still needs your confirmation.
