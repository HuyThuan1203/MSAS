# Feedback 2 requirement trace (slide -> rule -> code -> fixture -> verdict)

Branch `fix/feedback2-major-signal-fvg-scope` (from `origin/main` e5bd6e1). Engine files `static/engine.js` and
`static/advanced_engine.js` are **unchanged**; `tests/test_fb2_engine_chronology.js` proves 14 series / 345 prefixes
produce byte-identical raw output to e5bd6e1 (Inside Bar, Swing, MH/ML preserved).

| Item | Rule | Code | Evidence | Verdict |
|---|---|---|---|---|
| Slide 4 / P-2 | Only a confirmed strict-Close `S+` occupies the Major slot, notification, banner, hero. B, C, Internal are audit-only; a newer B never overwrites an S+. | `static/reversal_projection.js` (`fb2-major-slot-v1`), `static/studio.js` | kit REV-01..10 (`fixtures/feedback2/reversal_cases.json`, sha256 pinned), REV-11..20, 330-prefix Main-flip oracle, 21 reversal mutants, browser tests | CLOSED (implementation); baseline reproduced 3 FAIL (REV-01, 02, 09) |
| Slide 5 | Draw only eligible FVGs: strong, confirmed Major leg at cursor, triple and gap band inside the leg, same direction, `range2>0`, `gap/range2>=0.10`; numeric reasons EN/VI; announce once when eligible | `static/fvg_projection.js` (`feedback2_candidate_v1`), `studio.js`, `i18n.js`, `index.html` panel | kit FVG-01..19, FVG-20..30, real-data stream/restore parity, 19 FVG mutants, threshold sweep | IMPLEMENTED; threshold / denominator / direction **APPROVED by the owner 2026-12-19**; float-noise epsilon bounded (FVG-31/32) |
| Slides 2/3 | Inside Bar, Swing, MH/ML | untouched | chronology digests | PRESERVED |
| P-1 | Clear B/S+ on later Major roll | untouched | - | OPEN |
| EDGE-1, EDGE-2 | Waiting-reversal edge cases | untouched | - | OPEN |
| P-3 | Push kinds (Telegram/APNs) | `notifications/rules.py` unchanged | - | OPEN (owner) |

## Real-data counts (4 approved samples, 176 candles)

Raw FVG 65, raw-strong 8; display-eligible at some cursor: 5 zones (btcusd-sample at 27 up; xauusd-sample at 7 and 16 down; btcusd-20250618 at 29 down; xauusd-20250618 at 33 up). `range2` threshold sweep (0 .. .30) retains 8, 8, 8, 8, 8, 7, 6, 6 of the strong zones before leg gating, matching the technical audit.

## Owner decisions (2026-12-19)

1. 10% threshold, `range2` denominator, same-direction gating: **approved** (still not in the original PPT).
2. A zone vanishes when its Major leg rolls: **follow the rule** (kept as implemented).
3. Flexible epsilon for decimal edge cases: implemented as float-noise tolerance (requested `epsilonRel`, `epsilonAbs`, `tickSize` bounded by 8 × machine epsilon × scale; gap threshold additionally bounded by 1e-5 × range2). 9.99% stays rejected including high notional / narrow range (FVG-32).
4. Push channels (Telegram/APNs) keep their own opt-ins: confirmed as understood (no change).

Still open: P-1, EDGE-1, EDGE-2, P-3 alignment; screenshot OHLC unavailable (exact screenshot reproduction NOT VERIFIED).

Release verdict: the FVG policy is owner-approved; production still needs a green CI (Linux, Windows, Docker) on the pushed branch.
