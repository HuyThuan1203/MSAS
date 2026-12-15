# V6 rule audit and regression map

Baseline `460a16953f98ef585659b634d1eb368d70be07ab`. Reviewed original rendered
slides, including diagrams, against the V5.5 override in
[Major selection](../advanced/MAJOR_PIVOT_SELECTION.md), the
[reversal rulebook](../advanced/MSS_CISD_RULEBOOK.md), and both engines.
Page numbers below use file order, including covers, because printed footers repeat.
The duplicate BASE input counts once. All six SHA-256 values matched the supplied
contract. Private decks and renders are excluded from this repository.

| Key | Original file | Pages | SHA-256 |
|---|---|---:|---|
| BASE | Cau_truc_nen_va_Swing_points (1).pptx and Cau_truc_nen_va_Swing_points(1).pptx | 9 | 7742d873885b1aae303a6375eff17411a5e676d5dc46725fd104ba988c18a67f |
| IB | Vi_du_ve_swing_point_vo_hieu_do_Inside_Bar.pptx | 3 | 9c034c0a350ecb7eec6d9bb0167c01920360f57a07da19ccae70353763f8d468 |
| ADV | Cau_truc_nang_cao_-_Final (1).pptx | 14 | 6e7dbe626b17a5e6719c7e7c9849f7e305e9aab5753dd7f9f678ee7d37754a5e |
| REV1 | Mau_hinh_xac_nhan_ao_chieu_-_Final (2).pptx | 8 | a82cdb0fc0e0e2587d9206b5162e9fe813cc8856a5b8b0eedffd5ccc1547a9bf |
| REV2 | Mẫu hình xác nhận đảo chiều 2.pptx | 5 | 96e63b9baf30d8424b05b7f1391eeb69a37f80197f13eadb9fc916864d860b15 |

## Semantics

S means explicit slide or named owner instruction. I marks an implementation
choice. U marks an unanswered question. A test reference means encoded
coverage. Execution results belong in the candidate acceptance report.
Test names below omit `tests/test_` and `.js`. Basic means
`static/engine.js:analyzePrefix`. Other named functions belong to
`static/advanced_engine.js`. V5.5 overrides earlier contradictory prose.

| ID | Source | Meaning | Version | Basis | Function | Expected test | Status | Conflict or limit |
|---|---|---|---|---|---|---|---|---|
| B1 | BASE 2–4,9 | Closed rows per instrument and frame. Strict center high above both neighbors or low below both. Earliest local decision at right close. | basic | S | Basic | source_cases | mapped | BASE 4 illustrates local turns. Its final turns still face the mother filter. |
| B2 | BASE 5,9 | HH + HL up, LH + LL down, mixed or insufficient evidence unknown | basic | S | Basic, pairTrend | advanced_structure | mapped | No numerical sideways criterion |
| B3 | BASE 6–8, IB 2–3 | Children of the original unbroken mother remain invalid after escape. Closed wick beyond either edge ends containment. | basic | S | Basic | source_cases, v6_source_oracle | mapped | Boundary touch stays inside under the owner contract |
| B4 | Owner 2026-11-21 | Collapse left child to mother. Delay right-child SH until lower escape, SL until upper escape. Reject escape beyond candidate extreme. | V5.5 | S | Basic | immediate_swings | override | Supersedes simple right-close acceptance |
| B5 | B4 boundary | A delayed lower escape touching the upper extreme still admits SH, mirrored for SL. A two-sided escape rejects both candidates. | V5.5 | I | Basic | immediate_swings | provisional | “Below” in prose vs inclusive code. Ordinary three-bar comparison remains strict. Simultaneous SH/SL priority unresolved. |
| B6 | IB 2–3, owner 2026-11-21 | Accept eligible opposite immediately. Ignore weaker or equal same-type. Replace stronger at its own close and preserve acceptance history. | V5.5 | S | Basic, advance | immediate_swings, stream_causal | override | Earlier architecture doc waits for an opposite. That wait is obsolete. |
| A1 | ADV 2–6,14 | Independent Main and Internal. Establish 4/3 on HH and HL. Internal LH and LL alone cannot reverse Main. | advanced | S | initialize, refreshInternal | v6_source_oracle | synthetic | Competing initial pivot selection remains I |
| A2 | ADV 7–10 | Major 4/3 persists through Internal 6/5 then 8/9. Preserve historical roles when levels retire. | advanced | S | refreshInternal, clearInternal | v6_source_oracle | regression | Baseline cleared active Internal pair without ledger retirements on continuation |
| A3 | ADV 12–14 | Break 8 rather than newer 10 ends Internal decline. 9–13 confirms rise. 14/13 becomes Major. Close below 13 leaves 14 and pending ML. | advanced | S | advance, refreshInternal | advanced_structure, v6_source_oracle | synthetic | No source timestamps or OHLC |
| A4 | ADV 13 extrapolation | Protect opposite preceding latest progressing LL/HH. Separate trigger from confirmation by an ordered pair. | advanced | I | protectedLevel, refreshInternal | advanced_structure | provisional | Other paths need labels |
| A5 | ADV 7,11,14 and owner 2026-11-21 | In UP, accepted SH above MH rolls immediately with preceding accepted SL. Mirror DOWN. Pending compares against broken level. Follow same-leg replacement. | V5.5 | S | rollMajorOnSwing, advance | major_rolling_reversal | override | Close continuation distinct from role roll. Retire V5.4 extra wait. |
| A6 | ADV 1,14 | Numerical sideways states, nested degrees and arbitration across frames | advanced | U | pairTrend | advanced_structure | unresolved | Preserve unknown |
| R1 | ADV 3, REV1 2–3,8 | Strict Close beyond opposing pre-bar Major flips Main immediately. Keep opposite, await eligible edge. Equality fails. | V5.5 | S | strictReversal | major_rolling_reversal | mapped | Owner specifies zero tolerance and no previous-close gate |
| R2 | REV1 4,8 | Strict wick breach with Close strictly back inside gives C. Main unchanged. | V5.2 | S | scanReversalSignals | mss_cisd | mapped | Open inside or on threshold and consecutive dedup are I |
| R3 | REV1 5–8 | Counter candle closes strictly through first Open of final old-direction cluster. B warns only. | V5.2 | S | lastOldDirectionCluster | mss_cisd, v6_source_oracle | mapped | Wave starts at later of segment and last opposite pivot. Doji interrupts run. One B per reference and trend. These are I. |
| R4 | Owner V6, REV2 2 | C and B coexist. Confirmed S+ takes precedence over both in existing event ordering. | V6 | S/I | advance | v6_source_oracle | mapped | C before B is implementation ordering |
| F1 | REV2 3 | Three consecutive closes. Up if low3 > high1. Down if high3 < low1. Knowable on c3. | V5.6 | S | classifyFVG | fvg | mapped | No bridging different feeds or known holes per V6 |
| F2 | REV2 4–5 | c2 and c3 move with gap. c2 longer than c3. c3 broad body and short wicks. c1 shape irrelevant. | V5.6 | S | classifyFVG | fvg, v6_source_oracle | mapped | Doji or zero range cannot qualify as strong |
| F3 | REV2 5 interpretation | Length compares absolute bodies with strict greater-than | V5.6 | I | classifyFVG | fvg | provisional | Confirm body versus range |
| F4 | REV2 5 interpretation | c3 body/range at least 0.6 | V5.6 | I | classifyFVG | fvg | provisional | Confirm numeric threshold |
| F5 | REV2 4 interpretation | Match same direction at event−2 through event. First strong else last weak else null. Never change label or attach a future gap. | V5.6 | I | reversalFVG, log | fvg, v6_source_oracle | provisional | Confirm association window and tie-break |

## Fixed regression checkpoints

- XAU40 at index 22 retains SH-14 and SL-17. Index 23 confirms SL-21 after the inside candle and rolls to SH-18 and SL-21. Index 24 remains DOWN at 3996.50 and 3991.00. This V5.5 pair is pinned pending owner confirmation. V5.4 at index 24 used 4001.50 and 3991.10.
- XAU48 at 35 has SH-34 and SL-31. Index 37 at 15:15 UTC reverses DOWN with SH-34 retained and ML pending. Index 38 confirms SL-37. Final pair at index 47 is 3396.648 and 3373.545. Older prose describing final UP or first confirmation at 40 is superseded.
- Run `node tests/test_major_rolling_reversal.js` for these checkpoints. The two series contain 88 prefixes despite the older console message saying 80.

## Independent synthetic check

Run `node tests/test_v6_source_oracle.js`. The test supplies raw synthetic
OHLC and hand-written landmarks for both orientations of ADV 13. Bar 12
breaks point 10 only. Bar 13 breaks point 8. Bar 15 confirms the Internal
turn. Bar 16 breaks point 4, retires both Internal marks and cannot yet
supply the new peak. Bar 17 confirms point 14. Bar 18 touches point 13.
Bar 19 closes beyond it. Additional mirrored fixtures cover an original
mother with a touch, a rejected child and simultaneous C+B with a strong
FVG. These fixtures exercise the diagram independently of the accepted-pivot
sample. They provide no independent numerical labels for real feeds.
