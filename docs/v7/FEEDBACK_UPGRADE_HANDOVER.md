# Feedback upgrade (logic, chart, Help, design shell): handover

Branch `feat/msas-feedback-help-chart`, on top of the V7.1 stabilization branch. This single document carries the baseline, requirement trace,
root causes, QA report, release decision, changelog and apply/rollback notes. Companion documents: `FEEDBACK_ENGINE_NOTES.md` (engine
behaviour and open decisions), `FVG_RESEARCH.md` (`docs/research/`), `DESIGN_INTEGRATION.md`, `HELP_CONTENT_REGISTER.md`, `UX_SETTINGS.md`,
`ICONS.md`. No design image, slide, source PPT or private input file is stored in this repository.

## 1. Baseline (before the work)

| Item | Finding |
|---|---|
| LOG-01 several reversal annotations at once | REPRODUCED: up to 6 overlays in one frame; XAU48 draws S+ up and S+ down together for 11 prefixes. Cause is presentation selection in `studio.js`, not detection and not duplicate events. |
| LOG-02 "pending" after a Major break | The ENGINE is correct: Main flips on the first closed candle beyond the active Major level, both directions. The "pending confirmation" text came from `structureDirection()` in `studio.js` (it printed the engine `phase` `awaiting_major_*`). |
| LOG-03 FVG strength | Production FVG is unchanged; no approved thresholds. Research only (section 5). |
| UI-01 .. UI-05 | All reproduced (wick drawn inside the body, no last-price line, no vertical drag, Structure toggle with zigzag/pivot labels, MSS/CISD text offset from its level). |
| HELP | Absent (a three-line dialog only). |

## 2. Requirement trace

| Req | Implementation | Main tests |
|---|---|---|
| LOG-01 one active reversal | `static/reversal_projection.js` (pure, prefix-causal; S+ and B occupy one slot, newest replaces, C and Internal never; audit keeps every event) | `test_fb_projection.js` (9 series, every prefix; annotations 6 to 1), `test_fb_projection_mutants.js` (12/12 killed), `test_fb_b1_annotation.py`, `test_fb_b1_rail.py` |
| LOG-02 immediate Main | Label only (engine untouched): no "pending" wording for Main; `phase` stays an engine field | `test_fb_engine_edges.js`, `test_fb_u1_log02.py` |
| LOG-03 FVG research | `research/fvg/fvg_research.js`, `docs/research/FVG_RESEARCH.md`; default off, thresholds not approved, no accuracy claim | `test_fb_fvg_research.js` |
| UI-01 wick only outside body | `drawCandle` single geometry; wick delta 20.86 px to 0 at DPR 1/1.5/2; exact colour tokens kept | `test_fb_u1_candles.py` |
| UI-02 last-price line | dashed line + axis label, STALE shown by text and dash, error shows none; unknown feed age shows AGE UNKNOWN in the badge | `test_fb_u1_lastprice.py` |
| UI-03 vertical/diagonal drag | drag moves price domain; Auto Scale and Go to Live separate; touch emulated only | `test_fb_u1_viewport.py` |
| UI-04 no Structure | toggle, zigzag and pivot labels removed, engine swings still computed, preference schema 3 migrates old storage | `test_fb_u1_structure.py` |
| UI-05 MSS/CISD line | thin horizontal line at the exact level, one gutter badge, label collision solver; MH/ML ring plus ONE gutter badge | `test_fb_b1_labels.js`, `test_fb_b1_annotation.py` |
| HELP-01/02 | `static/help_catalog.js`, `help.js`, `help.css`: directory, one article, Back/Close, EN/VI, 25 engine-verified fixtures with 74 annotations | `test_fb_help_catalog.js`, `test_fb_b2_diagram.js`, `test_fb_b2_help.py` |
| UX-01/02 | Slate Atelier shell, Event Rail, 97-item parity inventory with 95 kept (only Structure and swings removed), deviations D1-D9 | `test_fb_b1_shell.py`, `DESIGN_INTEGRATION.md` |

## 3. Root cause summary

* LOG-01: the chart drew every S+/C/B whose `at` was inside the viewport. The fix selects ONE event from the append-only list (a projection), so
  nothing is deleted and replay, rewind and reconnect recompute the same slot from the visible prefix.
* LOG-02: wording in the presentation layer. Engine behaviour is pinned by tests (`ext()` sequences, both directions, wick-only and equality do not flip).
* UI-01: wick and body were two strokes with different anti-aliasing; now one geometry in device pixels.
* UI-04/UI-05: layers and label placement were independent; labels now go through one solver and the exact data-to-pixel mapping.

## 4. Owner decisions that shape the result

1. The single active slot holds S+ (MSS) and B (CISD); the newest replaces the older; C does not occupy it (audit only).
2. This single-slot rule wins over the older repo rule "show both MSS and CISD, never drop coincident C+B" for what is DRAWN and primary-notified.
   **`CLAUDE.md` and `.claude/skills/msas-engineering/SKILL.md` still carry the old sentence and were deliberately not edited; the owner must update them.**
3. Same-candle tie: S+ before B (provisional; the engine already suppresses B and C on an S+ candle).

Open (see `FEEDBACK_ENGINE_NOTES.md`): P-1 clearing on a Major roll, P-2 an Internal-only candle that also closes across the CISD reference Open
emits B and that B takes the slot (pinned in `test_fb_engine_edges.js`), P-3 push notifications not aligned with the slot, P-4 the CLAUDE.md sentence;
EDGE-1/EDGE-2 (two cases where a reversal waits); FVG body-vs-range disagreement (11 of 65 baseline FVGs) and numeric gates.

## 5. FVG research (LOG-03)

Baseline 65 FVGs, 0 disagreements at production-equivalent settings; body-vs-range definitions of "longer" disagree on 11/65. No threshold is
approved, nothing is promoted into the engine, and Help states the numbers are provisional.

## 6. QA report

Independent review (fresh clone, real Chromium, mutation testing, privacy grep): **ACCEPT_WITH_CONDITIONS, no blocker**. 31 of 35 mutations were
caught; the four survivors (diagram line one candle late for S+ and CISD, audit dropping C, shortcuts acting inside inputs) now have killing tests.

| G5 finding | Disposition |
|---|---|
| F1 MH/ML labelled twice | FIXED: ring kept, pill text dropped when the gutter badge exists; regression test `test_g5_f1_*`; the older render-parity and settings E2E gates that counted the pill were updated to one label per level |
| F2 "Internal break never takes the slot" over-claimed | FIXED: Help wording corrected (EN/VI), original internal-only case pinned as P-2 |
| F3 diagram line positions unpinned | FIXED: start/end indices asserted; both mutants now fail |
| F4 unknown feed age keeps the normal last-price line | NOT CHANGED, comment corrected: the badge says AGE UNKNOWN (never LIVE) and the line stays normal; an existing live test pins this. Owner may prefer STALE styling |
| F5 audit keeps C untested | FIXED: `test_r1a_*` |
| F6 push notifications vs slot | DOCUMENTED (P-3); behaviour unchanged |
| F7 doc drift (VI 768 px, 1400 px chips) | FIXED in `DESIGN_INTEGRATION.md` |
| F8 receipts written into the checkout | FIXED: `qa-artifacts/` (git-ignored) or `$MSAS_B1_RECEIPTS` / `$MSAS_B2_RECEIPTS` |
| F9 shortcut guard untested | FIXED: `test_r5a_*` |

Release-review findings that were also closed here: stress oracle could not see a missing C or B (now an independent C completeness oracle plus
pinned S+/C/B totals 335/684/1689 for the default configuration; mutation-checked), Windows payload shipped `.pyc` files with build paths
(plugins staged without caches, payload scanned for the build path, tested), badge stayed LIVE on a hung status endpoint (3 s abort + ageing),
plugin bundling and DB downgrade documentation.

### Results on the final candidate

Commit `557e777` (later commits change documents only):

* `python scripts/qa_gate.py --browser --require-node`: PASS 47 / FAIL 0 / SKIP 0 (672 unit tests in about 630 s, one deliberate skip; 224 + 298 browser checks).
* `python scripts/qa_gate.py --stress --require-node`: PASS 44 / FAIL 0 / SKIP 0 (stress oracle now includes the C completeness check and pinned S+/C/B totals).
* A first run of the same gates on the previous commit failed 4 checks (render parity, settings E2E, one last-price test) because two older gates counted the
  duplicate MH/ML pill label and one test pinned the unknown-age line colour; they were aligned and the full gates re-run (the numbers above).
* Soak (NOT the 3 h / 24 h requirement): 30 minutes on commit `75d0af7` (no later change touches live or server code) over the real gateway path,
  six series (Binance spot, Binance USD-M, OKX and Kraken at M1; Binance and OKX at M5) against an independent REST reference:
  28/28/28/28/5/5 finals compared equal, 0 mismatches, 0 corrections, 0 holes. The 23 h rotation marker was not reached. Coinbase and Bybit were not in this run
  (Bybit WebSocket was unreachable from this host in the reachability probe).
* Measured: wick delta 20.86 px to 0 (DPR 1, 1.5, 2); vertical drag moved the price domain by 26.654 and returned exactly; at most 1 reversal annotation per frame (6 before).

### Not verified (do not read these as passed)

Packaged WebView2/WKWebView rendering of the new UI, a real Mac, Safari and Firefox, real touch hardware, signing and notarization, an
installer rebuilt from the final commit (the installer built earlier predates this work), Docker health on the final commit, long soaks
(3 h / 24 h), accuracy of the provisional rules against labelled data (none exists), push-notification behaviour for the one-slot rule.

## 7. Release decision

**Correction after the merge:** the GitHub push runs at `ccfb724` were RED (`test-python` 3.10/3.12 and `browser-e2e`; stress-qa, test-structure, test-windows-csv-checkout and docker-build PASS). The local Windows gates did not catch it because the failing tests are Linux-specific. See `CI_ROOT_CAUSE.md`. The candidate below is NOT release-ready until CI is green on the fix SHA.

Candidate for owner review: merge to `main` was mechanically safe (fast-forward) (fast-forward from the V7.1 base), the app is pure static plus the existing
server, and nothing in the engines or golden fixtures changed (`static/engine.js`, `static/advanced_engine.js`, `fixtures/` are byte-identical to base).
Conditions that remain with the owner: (the CLAUDE.md / SKILL sentence is updated on the release-remediation branch) decide P-1/P-2/P-3 and FVG gates, rebuild and sign the
desktop installers from the final commit before distributing them.

## 8. Changelog

* Added: one active Major reversal (S+/B) with supersede and full audit; Event Rail; Slate Atelier shell; last-price line; vertical drag;
  Help drawer (10 engine articles x EN/VI plus app articles, fixture-verified diagrams); label solver; FVG research tooling (off).
* Changed: MSS/CISD drawn as a thin line at the exact level; Main trend text has no "pending"; preference schema 3 (S+/C/B toggles merged into one layer).
* Removed: Structure toggle, zigzag and pivot labels (engine swings are still computed).
* Fixed: wick inside body, duplicate MH/ML labels, stale-feed handling, build payload hygiene, stress oracle completeness.

## 9. Apply and rollback

Apply: merge the branch, run `python scripts/qa_gate.py --browser --require-node`, rebuild `dist/MSAS_Standalone_Offline.html`
(`python scripts/build_standalone.py`; it must reproduce the committed file). User preferences migrate by themselves (schema 1/2 to 3).
Rollback: revert the merge commit. Older code with schema 3 preferences was NOT tested; if it misbehaves, clear the browser key `msas.prefs.v1` (layers reset, no data is lost).
