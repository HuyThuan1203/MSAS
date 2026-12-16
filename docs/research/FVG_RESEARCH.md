# LOG-03 — FVG strength research (research only, production unchanged)

Status: **experimental, OFF by default, not approved.** Production FVG existence and
strength (`classifyFVG` in `static/advanced_engine.js`, `FVG_MIN_BODY_RATIO = 0.6`,
body-longer, strict `>`) are unchanged. The experimental classifier lives only in
`research/fvg/fvg_research.js` and returns `null` unless called with
`{enabled: true}`. FVG is structural annotation support, **not a trade signal**.

Reproduce: `node research/fvg/fvg_research.js` (tables below) and
`node tests/test_fb_fvg_research.js` (T10-T15 assertions).

## 1. Baseline (current MSAS rule, REV2 slides 3-5)

- Existence: 3 consecutive closed candles, no missing interval. Bullish
  `Low(c3) > High(c1)`, zone `High(c1)..Low(c3)`; bearish `High(c3) < Low(c1)`,
  zone `High(c3)..Low(c1)`. Equality is not a gap. Known at the c3 close.
- Strong (source, qualitative): c2 and c3 move with the gap; c2 longer than c3;
  c3 wide body / short wicks; c1 shape irrelevant.
- Implementation (provisional): "longer" = `body(c2) > body(c3)`; "wide body" =
  `body(c3)/range(c3) >= 0.6`; no separate wick test; range 0 gives ratio 0.
- Mitigation / fill: not implemented.

## 2. Feature table (per candle i in c1..c3; all ratios `null` when undefined)

| Feature | Formula | Notes |
|---|---|---|
| `B_i` | `abs(C-O)` | body |
| `R_i` | `H-L` | range; 0 makes every ratio `null` (never NaN/Inf) |
| `U_i`, `D_i` | `H-max(O,C)`, `min(O,C)-L` | upper / lower wick |
| `b_i`, `w_i` | `B/R`, `(U+D)/R` | `b + w = 1`: one piece of evidence, not two |
| `u_i`, `d_i` | `U/R`, `D/R` | distinguish wick asymmetry |
| `qBody`, `qRange` | `B2/B3`, `R2/R3` | two readings of "c2 longer than c3" (D03) |
| `gap` | `L3-H1` (up), `L1-H3` (down) | flagged `belowTick` if smaller than a given tick |
| `gapAtr` | `gap / mean TR(14)` ending at c3 | causal (only candles closed by c3); diagnostic only |

Candidate checks (all must pass for "strong"): c2 and c3 directional with the gap
(strict Close vs Open, so a doji fails); c2 longer by `body` or `range`, either
literal `> 1` or `>= ratio`; `b3 >= bodyMin`; optional per-wick cap `u3, d3 <= cap`;
optional `gapAtr >= min`. With `bodyMin 0.6, body, > 1`, no cap and no gap gate,
the candidate reproduces production on all 65 dataset FVGs (0 disagreements,
asserted in the test).

## 3. Synthetic discriminating fixtures (illustrative synthetic OHLC, section E)

| Case | Result |
|---|---|
| Bull candidate c1 100/102/99/101, c2 101/111/100/110, c3 107/113/105/112 | gap 3, qBody 1.8, qRange 1.375, b3 0.625, w3 0.375: strong at bodyMin 0.60, **weak at 0.70** (borderline by design) |
| High-body c3 105.5/113/105/112.5 | b3 0.875, qBody 9/7: strong at 0.85; weak if longer ratio >= 1.35 |
| c1 Open/Close swapped (same H/L) | identical gap and strength for baseline and every parameter set (T11) |
| Mirror `p -> 220 - p` | direction flips, gap and strength identical (T11) |
| c3 Open/Close inverted | gap still valid, never strong (T12) |
| c2 doji | never strong (T12) |
| c3 zero range | gap valid, all ratios `null`, never strong, no NaN (T13) |
| non-finite price | features `null`, no throw (T13) |
| gap 0.3 vs 0.1+0.2 float | strict baseline sees a gap; research flags `belowTick` (T13); existence not changed |
| B2 8 > B3 5 with R2 = R3 = 10 | strong by body, weak by range (T14) |
| B2 3 < B3 5 with R2 14 > R3 6 | weak by body, strong by range (T14) |
| B2 = B3 | literal "longer" fails (baseline and candidate) (T14) |

## 4. Descriptive distributions on the 4 approved datasets

**No gold labels exist** for FVG strength in this repository, so there is **no
accuracy, precision or recall** here; numbers are counts only. The samples are
small (40-48 M15 candles each, 65 FVGs total), so they cannot support a choice of
thresholds. Halves are chronological by candle index (no optimisation was done
on either half).

| Dataset | bars | FVG up/down | early/late | baseline strong |
|---|---:|---:|---:|---:|
| BTCUSD_M15_sample.csv | 40 | 9/7 | 9/7 | 4 |
| XAUUSD_M15_10Hours.csv | 40 | 10/17 | 15/12 | 2 |
| BTCUSD_M15_12h_2025-06-18_UTC | 48 | 4/10 | 7/7 | 1 |
| XAUUSD_M15_12h_2025-06-18_UTC | 48 | 3/5 | 5/3 | 1 |

Total 65 FVGs; c2 and c3 both directional in 35.

| Feature (all FVGs) | min | median | max | undefined |
|---|---:|---:|---:|---:|
| b3 body/range | 0 | 0.55 | 1 | 1 |
| u3 upper wick/range | 0 | 0.082 | 1 | 1 |
| d3 lower wick/range | 0 | 0.176 | 1 | 1 |
| qBody B2/B3 | 0 | 1.793 | 122 | 3 |
| qRange R2/R3 | 0.068 | 1.325 | 40.667 | 1 |
| gap/ATR14 | 0.002 | 0.384 | 2.33 | 0 |

## 5. Sensitivity (strong counts out of 65)

c3 body ratio (longer = body, literal `>`):

| bodyMin | strong | early | late | differs from baseline |
|---:|---:|---:|---:|---:|
| 0.50 | 10 | 6 | 4 | 2 |
| 0.60 (production) | 8 | 5 | 3 | 0 |
| 0.65 | 7 | 5 | 2 | 1 |
| 0.70 | 7 | 5 | 2 | 1 |
| 0.75 | 5 | 3 | 2 | 3 |
| 0.80 | 5 | 3 | 2 | 3 |
| 0.85 | 4 | 3 | 1 | 4 |

Per-wick cap on c3:

| bodyMin | cap 0.10 | cap 0.15 | cap 0.20 | no cap |
|---:|---:|---:|---:|---:|
| 0.6 | 4 | 6 | 7 | 8 |
| 0.7 | 4 | 6 | 7 | 7 |

"c2 longer than c3" (bodyMin 0.6); last column = FVGs where the body and range
readings of the `c2Longer` check disagree:

| ratio | by body | by range | disagree |
|---:|---:|---:|---:|
| > 1 (literal) | 8 | 11 | 11 |
| >= 1.05 | 8 | 11 | 11 |
| >= 1.10 | 7 | 11 | 13 |
| >= 1.20 | 7 | 11 | 15 |
| >= 1.35 | 6 | 8 | 17 |
| >= 1.50 | 6 | 7 | 18 |

gap/ATR14 gate (bodyMin 0.6, body-longer): 0 / 0.05 / 0.10 / 0.20 -> 8 strong; 0.30 -> 7.
On these samples, the gap/ATR gate barely matters below 0.3.

## 6. Disagreement cases (body-longer vs range-longer, ratio > 1)

| Dataset | c3 at | dir | B2 | B3 | R2 | R3 | b3 | baseline |
|---|---:|---|---:|---:|---:|---:|---:|---|
| XAUUSD_M15_10Hours | 12 | down | 2.7 | 0.5 | 2.7 | 4.1 | 0.122 | weak |
| XAUUSD_M15_10Hours | 13 | down | 0.5 | 0.8 | 4.1 | 1.5 | 0.533 | weak |
| XAUUSD_M15_10Hours | 15 | down | 1.8 | 2.6 | 3.5 | 2.7 | 0.963 | weak |
| XAUUSD_M15_10Hours | 23 | up | 0.3 | 0 | 1.6 | 0.7 | 0 | weak |
| XAUUSD_M15_10Hours | 31 | down | 0.1 | 0 | 2.5 | 0.7 | 0 | weak |
| BTCUSD_M15_12h | 3 | down | 222.89 | 133.36 | 231.74 | 242.39 | 0.55 | weak |
| BTCUSD_M15_12h | 4 | down | 133.36 | 112.94 | 242.39 | 282.02 | 0.4 | weak |
| BTCUSD_M15_12h | 23 | up | 196.06 | 222.68 | 309.59 | 257.39 | 0.865 | weak |
| BTCUSD_M15_12h | 45 | down | 141.69 | 201.12 | 441.92 | 279.25 | 0.72 | weak |
| XAUUSD_M15_12h | 12 | up | 1.95 | 0.3 | 3.063 | 3.457 | 0.087 | weak |
| XAUUSD_M15_12h | 37 | down | 7.263 | 2.537 | 8.623 | 13.303 | 0.191 | weak |

Note XAU10h@15 and BTC12h@23: c3 has b3 >= 0.86 and c2 is longer by range but not by
body. They are weak today and would be strong under a range reading if the
directional checks pass. This is exactly the D03 question.

## 7. Supplementary literature (retrieved 2026-12-16; NOT MSAS rules)

| Source | Supports | Does not support |
|---|---|---|
| https://ninjatrader.com/futures/blogs/fair-value-gaps/ ; https://www.fxpro.com/help-section/education/beginners/articles/fair-value-gap-fvg-trading-how-to-identify-and-trade-price-imbalances ; https://www.gate.com/learn/articles/what-is-a-fair-value-gap-in-trading | Common 3-candle wick geometry (bull `L3 > H1`, bear `H3 < L1`), evaluation after c3 closes, c2 as the displacement candle; matches the MSAS existence rule | Any numeric strength threshold; some sources use body boundaries instead of wicks (MSAS keeps wicks) |
| https://www.luxalgo.com/library/concept/marubozu.md ; https://bitsgap.com/academy/indicators/marubozu.md ; https://lemonn.co.in/blog/knowledge-hub/marubozu-candlestick/ | Body/range is the usual way to express "wide body, short wicks"; ~0.9 is a popular marubozu cutoff and "no official threshold" exists | A body-ratio cutoff for FVG c3; these are marketing/education pages, not studies |
| https://ideas.repec.org/a/eee/jbfina/v30y2006i8p2303-2323.html (Marshall, Young, Rose 2006, J. Banking & Finance 30(8)) | Empirical-study method for candlestick patterns (out-of-sample, bootstrap); the authors' related work finds no general value | Any FVG-specific claim; full text not read (restricted) |

No query contained repository data, paths or market data.

## 8. Limitations

- No gold labels: no accuracy claims; the counts above describe these samples only.
- 65 FVGs from 4 short M15 samples (2 instruments) is too few for calibration or a holdout; any threshold chosen from them would be overfitted.
- The candidate reuses production existence (including the missing-interval check). It does not study mitigation/fill or outcomes, and outcome analysis would be a separate question with no performance claim.
- ATR(14) uses fewer candles near the series start (causal, shorter window).

## 9. OWNER DECISIONS (open; production stays unchanged until decided)

- **D03** Does "c2 longer than c3" mean **body** (current) or **range**, and is it literal `>` or a ratio such as `>= 1.2`? The two readings disagree on 11 of 65 FVGs here.
- **D04** Numeric gates: c3 `bodyMin` (current provisional 0.6; borderline example fails at 0.70), whether a **per-wick cap** (0.10/0.15/0.20) is wanted on top of the body ratio, and the c2/c3 ratio.
- **D04b** Should **gap/ATR** affect the strong label at all? Recommendation: keep it diagnostic only (the source does not mention it, and it barely changes these samples).
- Should the `[event-2, event]` attachment window and the "zero range -> ratio 0" behaviour stay as they are?
