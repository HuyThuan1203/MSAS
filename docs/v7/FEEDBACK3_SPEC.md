# Feedback 3: MSS confirmation (Inside Bar) and pullback filter (delta)

Source: owner deck `Feedback (2).pptx` (title "Feedback 3 App Logic & UI", 11 slides, sha256 `681d67e7...ec4f`; not published).
Status labels: **S** = stated on a slide, **I** = interpretation where the slides are silent.
Policy ids: `fb3-inside-bar-gate-v1`, `fb3-pullback-delta-v1`. Engine: `static/advanced_engine.js` `v7.2`. `static/engine.js` is unchanged.

Everything below is written for Main UP / Major Low (ML). Main DOWN / Major High (MH) is the exact mirror.
All decisions use CLOSED candles only, at the candle that closes them. Price tolerance is 0; equality never crosses.

## 0. Unchanged behaviour confirmed by the owner (slides 2-4, S)

Major pair selection timing, "no MH while the new swing is held by an Inside Bar", MH and ML moving on the same candle, and S+ on the
very candle that closes beyond ML when that candle is not held by an Inside Bar.

## A. Inside Bar gate on MSS S+ (slides 5-7)

Range: the Inside-Bar zone of `engine.js`. A candle is *inside* when `high <= mother.high && low >= mother.low` for the active mother,
otherwise for the previous candle, which then becomes the mother. Children never replace the mother.

| # | Rule | |
|---|---|---|
| A1 | `Close < ML` on a candle that is not inside, that did not just leave a range as in A3, and with no pending MSS: S+ at once, level = ML. | S (slide 4) |
| A2 | `Close < ML` on an inside candle: no S+. The MSS becomes **pending**; Main, MH and ML do not change. Confirm level = mother low. | S (slide 6) |
| A3 | The candle that leaves the range (either side, or both) but closes with `mother.low <= Close < ML` is still held by that range: pending, as A2. Only a Close beyond the mother low resolves the range downward; a wick on either side does not. | I (from slide 7) |
| A4 | While pending, a candle that is not inside and has `Close < confirm level` (strict) gives S+. The MSS level (`brokenLevel`) is the confirm level; the original ML is kept as `majorLevel`. | S (slide 7) |
| A5 | While pending, another held Close (A2/A3) in a different range may move the confirm level only further away from ML, never closer; the pending range is then the union of the ranges. The move is logged as a further `mss_pending` with `movedFrom`. A3 is judged before A4: a Close beyond the old confirm level that is still inside the range just left is held, and the level moves. | I |
| A6 | Pending ends without S+ when (a) a candle that is not inside breaks the *opposite* side of the pending range (`high > range high`) and closes back at or above ML, or (b) the ML itself is replaced (Major roll). A Close still below ML but not below the confirm level always stays pending, whatever the wicks. | I |
| A7 | Price closing back above ML inside the range does not end the pending MSS (slide 7 shows exactly this). | S |
| A8 | If no Close below ML was ever held, a candle that closes below both ML and the mother low is A1 (level = ML). | I |

Events: `mss_pending` (when it starts, and when the confirm level moves), `mss_cancelled` (`reason`: `range_broken_opposite` or `major_changed`), and `major_reversal` with
`confirmation` = `direct_close` | `inside_bar_breakout`, `majorLevel`, `pendingSince`, `motherIndex`. Only S+ may occupy the Major reversal slot.
Weak C and CISD B rules are unchanged; neither is a confirmation.

## B. Pullback filter (slides 8-11)

Evaluated whenever a Major pair is assigned: at initialization and at every Major roll (a confirmed swing beyond the active Major).
Accepted swings alternate. With the new Major High `HH2`:

    level2 (SL) -> HH1 (SH) -> level1 (SL) -> HH2 (SH, new MH)
    x1 = HH1 - level2     y = HH1 - level1     x2 = HH2 - level1
    delta = 2y / (x1 + x2)

| # | Rule | |
|---|---|---|
| B1 | `min < delta < max` (both strict): ML = level1. | S (slide 11) |
| B2 | Otherwise ML = level2, the SL just before level1. One step; level2 is not re-tested, even if an earlier roll had rejected it. | S (slide 11, "SL trước đó"); recursion is an open owner question |
| B3 | Defaults min = 20 %, max = 40 %, both adjustable in the app. Valid: `0 <= min < max <= 200 %`. | S / I (limits) |
| B4 | The model needs a real staircase: `level1 > level2` (level1 is a HL), `HH2 > HH1` and `HH1 > level1` (there is a pullback; an Inside Bar can hide the turn between them). If not, delta is undefined and ML = level1. | I, required by the owner's own example 2 (below) |
| B5 | Fewer than four swings: delta is undefined, ML = level1. | I |
| B6 | An exact bound is excluded; a 1e-9 epsilon only absorbs binary rounding. | S / I |
| B7 | The decision is taken once per assignment, on the confirming candle. A later, higher HH in the same leg is a new roll and is evaluated again. Past candles are never rewritten; changing min/max re-evaluates the whole series from candle 0. | I |

`min = 0, max = 200 %` accepts every staircase pullback, i.e. the V7.1 Major selection.

### Why B4 (real data)

Bybit Spot BTCUSDT D1, the exact series of the owner's screenshots:

| Example | level2 | HH1 | level1 | HH2 | delta | Slide says |
|---|---|---|---|---|---|---|
| 1 (slides 2-4, 2026-10-08) | 74961.2 | 81950 | 80129.3 | 87401.9 | 25.5 % | ML 80129.30 correct: accepted |
| 2 (slides 5-7, 2025-10-07) | 109958.2 | 117911.7 | 108611.9 | 126195.5 | 72.8 % if computed blindly | ML 108611.90 |

In example 2 level1 is *below* level2 (a LL made while Main was DOWN), so there is no push wave from level2 and "moving back" would raise the
ML to 109958.2, against the slide. B4 keeps 108611.9.

Expected end to end: example 2 pending on 2025-10-16 (Close 108182.3), still UP on 2025-11-03, S+ DOWN on 2025-11-04 (Close 101491.7) at level
102329.5 (low of 2025-10-10).

## Consequences the owner should know

- On 9 real series (BTC/ETH/SOL, H1/H4/D1, 9000 candles) 340 rolls: 227 staircases, of which 87 accepted, 12 too small, **128 too deep**. With
  max = 40 % the usual effect is to move the Major back, so MSS fires later and less often than in V7.1.
- XAU48 (annotated earlier by the owner as MH 3396.648 / ML 3373.545, Main DOWN) has delta = 43.6 % at index 35. With the new default ML is
  3378.745, no S+ happens at index 37 and Main stays UP. The earlier values are still produced with the filter open (0-200 %).
