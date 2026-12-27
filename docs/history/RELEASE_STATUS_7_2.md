# MSAS 7.2.0-rc.1: Feedback 3 trace and release status (candidate, NOT a public release)

Source: owner deck "Feedback 3 App Logic & UI" (11 slides). Contract: `FEEDBACK3_SPEC.md`. Engine `v7.2`; `static/engine.js`
(Swing, Inside Bar) is unchanged. This branch also contains Feedback 2 (`FEEDBACK2_REQUIREMENT_TRACE.md`).

## Requirement trace

| Slides | Rule | Code | Evidence |
|---|---|---|---|
| 2-4 | Example 1: the MH/ML/MSS result is right and must stay | `static/advanced_engine.js` | Reproduced on Bybit Spot BTCUSDT D1: MH 87401.9 / ML 80129.3 (delta 25.5 %), S+ DOWN at 80129.3 on 2026-10-29 |
| 5-7 | A Close beyond ML/MH still held by an Inside-Bar range is not an MSS. It is confirmed by a Close beyond the range candle, and that price becomes the MSS level (`fb3-inside-bar-gate-v1`) | `strictReversal`, `trackRange`; events `mss_pending`, `mss_cancelled` | Example 2: pending 2025-10-16, S+ DOWN on 2025-11-04, level 102329.5 |
| 8-11 | `delta = 2y/(x1+x2)`; `min < delta < max` keeps the preceding swing as ML/MH, otherwise one swing further back (`fb3-pullback-delta-v1`) | `assessPullback`, `pick` | Both examples; boundary, mirror and no-staircase cases in `tests/test_fb3_engine.js` |
| 8 | Min/max adjustable in the app, default 20 % / 40 % | Settings > Structure; server alerts: `realtime.mss_delta_min_pct` / `mss_delta_max_pct` | `tests/test_fb3_ui_browser.py`, `tests/test_fb3_plumbing.py` |

Verification: `tests/test_fb3_engine.js` (147 cases, 30 mutants), an independent Python oracle (`scripts/qa/fb3_oracle.py`,
`tests/test_fb3_oracle.py`), and a separate gate model inside `scripts/qa/stress_qa.js` (default and open policy).

## What changes for the user

* MSS is confirmed later and less often than in 7.1. On nine real series, 128 of 227 measurable pullbacks were deeper than 40 %.
* XAU48 (2025-06-18) ends Main UP with ML 3378.745 at the default; its delta is 43.6 %. With 0-200 % it is Main DOWN with
  ML 3373.545, as annotated earlier.
* The chart setting is stored per browser/app. Push alerts use the server configuration, not the chart setting.
* With the CSV backend, alerts of the latest candles may be sent once more at the first restart, because the engine version is
  part of the de-duplication key.

## Interpretations to confirm with the owner

1. "New price" is read as the edge of the mother candle, not the Close of the breakout candle.
2. "SL trước đó" is one step back. The older swing is not tested against min/max again.
3. If the swings do not form a staircase, delta is not defined and the preceding swing is kept. Example 2 needs this.
4. Slide 8 mentions strong/weak MSS. Only the level selection is implemented; no strength label is added.
5. A candle whose wick leaves the range but whose Close is still inside it stays pending (spec A3).
6. A new higher high in the same leg (lower low for Main DOWN) evaluates delta again (spec B7), which can move ML back down or
   MH back up. Separately, a Major roll can move the opposing level backwards when the swings form no staircase or the filter
   steps back one swing: 6 of 202 rolls on nine real series (4 no staircase, 2 too deep).

## Release state

Installers are built by GitHub Actions from the `desktop-build/v7.2.0-rc.1` branch; they are unsigned and not notarized.
Not run by a person on a real Mac. Provider, soak, restore and iOS gaps listed in `RELEASE_STATUS_7_1.md` are unchanged.
