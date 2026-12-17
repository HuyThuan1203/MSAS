# MSAS repo instructions (Claude Code / local agent)

Read `.claude/skills/msas-engineering/SKILL.md` before implementing market structure, dataset importer, UI or CI changes.

- **Source of truth:** original PPT-defined rules are described, with provenance, in `docs/advanced/SOURCE_TRACEABILITY.md`. Do not claim unsupported behaviors as source-backed.
- **Separation:** `app/importer.py` (normalize), `static/engine.js` (3-bar/Inside Bar), `static/advanced_engine.js` (provisional Major/Internal), `static/i18n.js` (display translation), `static/chart-theme.js` (palette), `static/studio.js` (display only).
- **No lookahead:** event `at` is the closed right-hand candle, not the pivot center. Preserve metadata, raw source hashes and timeline tests.
- **No silent fixes:** price/time ambiguities require mapping or explicit errors. Missing Volume is null, not 0.
- **Visible UI:** EN is default, VI is selectable. The chart canvas is solid `#c6d2df`, no grid; up white body 100%, down `#66bb6a` 90%, black borders 60%, black wicks 100%.
- **Testing:** run `python scripts/qa_gate.py --require-node` where Node is installed. Browser CI smoke and Docker health gates required before production claims. Record gaps rather than unsupported PASS.
- **Public repo safety:** never include raw confidential files, credentials, local artifacts, or source PPT binaries without explicit authorization. Keep repository scope only.

- **V5.1 active Major selection:** consult `docs/advanced/MAJOR_PIVOT_SELECTION.md`. Do not promote a weaker, more recent SH in place of a stronger confirmed candidate after a Close breakout. Validate exact pivot index/time and active Major/Internal status at every replay prefix. This policy remains provisional without user-labeled OHLC ground truth.

- **V5.2 MSS/CISD:** Read `docs/advanced/MSS_CISD_RULEBOOK.md` and the user's reversal PPT slides 3-8 before editing reversal labels. `S+` uses strict Close vs active opposing MH/ML (zero tolerance) and flips Main immediately. Wick-only `C` and delivery change `B` are NOT Major reversals. Only closed bars; do not backdate events.
- **Review:** Test two directions, multiple same-direction clusters, equality, no-lookahead, all four approved datasets, EN/VI chart labels, high-level notifications, Windows checkout and Docker CI.

- **Stress QA:** after any structural rule change, run `python scripts/qa_gate.py --stress --require-node` and inspect `qa-artifacts/stress-dashboard.html`. Never call provisional Major/Internal policies source-certified based only on randomized test PASS. Source traceability: `docs/quality/STRESS_QA_PLAN.md`. Synthetic CSVs are not training or ground truth labels. The user-approved XAU MH/ML regression remains mandatory.


- **V5.5 real-time rules (user 2026-11-21):** a swing whose right candle is an Inside Bar is only confirmed when a later candle breaks the mother range (SH valid only if that breakout stays below it; SL symmetric); SH/SL alternate causally (weaker same-type ignored, stronger supersedes at its own candle, `accepted` log, no repaint); a confirmed SH above MH (Main UP) immediately becomes MH and ML moves to the preceding SL (DOWN symmetric). See the V5.5 section of `docs/advanced/MAJOR_PIVOT_SELECTION.md` and `tests/test_immediate_swings.js`.
- **Rolling Major regression:** always run `tests/test_major_rolling_reversal.js`. XAU40 at 25/40 requires DOWN, MH 3996.50 and ML 3991.00 (V5.5; V5.4 had 4001.50/3991.10, pending user confirmation); XAU48 final requires MH 3396.648 and ML 3373.545 (Main DOWN after S+ at 15:15). No-lookahead and S+ Close-only/tolerance=0 are hard gates. Do not fake an event time or force a second crossing. The corrective-pair selection remains provisional.
- **V5.6 FVG (REV2 slides 3-5):** strong/weak FVG in `classifyFVG` supports S+/C/B strength via `data.fvg`, never changes the label; body-ratio 0.6 and the [event-2,event] window are provisional. See `docs/advanced/MSS_CISD_RULEBOOK.md` REV2.
- **UI (reversal annotation, owner decision 2026-12, supersedes the older "show both MSS and CISD / never drop coincident C+B"):** the chart and the primary in-app notification show ONE active reversal slot holding the latest eligible Major `S+` (MSS) or `B` (CISD); a newer one replaces the older. Weak `C` and a `C` coincident with `B` are NOT drawn as the active annotation but stay in the append-only audit/export (nothing is erased from history). Rules: `docs/v7/FEEDBACK_ENGINE_NOTES.md`. Push channels (Telegram/APNs) keep their own opt-ins and are not part of this rule (P-3). CI checks actual canvas text and in-chart signal indicator.
