# Help content register (HELP-02, acceptance T34)

Source of truth for what the in-app Help (`static/help.js`, catalog `static/help_catalog.js`, version `help-engine-1.0`,
UI `help-ui-1.0`) says, and which implemented rule or document backs each statement. Rule: a topic is ACTIVE only when the
behaviour is implemented in this revision; anything the rulebooks leave open is shown as "Not defined by the current MSAS
rules" and is never presented as a rule. Diagram fixtures are `illustrative synthetic OHLC`; their annotations are asserted
against the real engines by `tests/test_fb_help_catalog.js` and drawn by `tests/test_fb_b2_*` (pixel level).

Status vocabulary: **ACTIVE** (implemented, source-backed), **ACTIVE / PROVISIONAL** (implemented, part of the rule is an
MSAS interpretation that the article flags), **EXPERIMENTAL** (shown with the "thresholds not approved" notice),
**NOT DEFINED** (no rule exists; shown only as the not-defined phrase), **UI GUIDE** (describes this UI, no engine fixture).

## Topics (13)

| ID | Topic (EN / VI) | Implemented rule / document | Accepted fixtures | Rejected fixtures | Diagram | Locales | Status |
|---|---|---|---|---|---|---|---|
| H01 | Getting started / Bắt đầu | UI of this revision: `static/index.html`, `static/studio.js` | n/a | n/a | SVG layout schematic (numbered) | en, vi | UI GUIDE |
| H02 | Live / Replay / Import / Trực tiếp / Phát lại / Nhập dữ liệu | UI + `docs/ingestion_contract.md`, `docs/live/`, former static `#helpDialog` text (format, mapping, privacy) | n/a | n/a | none (text, status list, CSV sample) | en, vi | UI GUIDE |
| H03 | Chart controls / Điều khiển biểu đồ | `static/studio.js` (pointer, wheel, `+ - End R U Space arrows`), `static/drawings.js` (`Alt+T R H V F M B`, Delete, Ctrl+Z), `static/layout.js` (two charts), `static/news.js` (USD news); `FEEDBACK4_SPEC.md` | n/a | n/a | SVG controls schematic | en, vi | UI GUIDE |
| H04 | Swing High / Swing Low | A4; `docs/market_structure_rules_ppt.md`, `docs/advanced/MAJOR_PIVOT_SELECTION.md` | h04-sh-accepted, h04-sl-accepted (mirror) | h04-equal-rejected | candles + swing dot + known-at line | en, vi | ACTIVE |
| H05 | Mother bar / Inside Bar | A6, A7; `docs/market_structure_rules_ppt.md` | h05-inside-breakout | h05-child-rejected | mother zone + breakout dot | en, vi | ACTIVE |
| H06 | Structural eligibility | B2, B3, USER 2026-11-21 #2/#3; `docs/advanced/MAJOR_PIVOT_SELECTION.md` | h06-isb-accepted, h06-same-type-superseded | h06-isb-rejected, h06-same-type-ignored | swing dots (rejected styled), known-at | en, vi | ACTIVE / PROVISIONAL |
| H07 | HH / HL / LH / LL and trends | A5; `docs/market_structure_rules_ppt.md`, `docs/advanced/SOURCE_TRACEABILITY.md` | h07-trend-up, h07-trend-down (mirror) | h07-mixed-unknown | classification dots (educational: overlay removed from the chart, still computed) | en, vi | ACTIVE (educational note) |
| H08 | Major and Internal structure | ADV S5, S6-7, S11, S13-14, USER 2026-11-21 #4; `docs/advanced/SOURCE_TRACEABILITY.md`, `MAJOR_PIVOT_SELECTION.md` | h08-internal-only | h08-internal-only (internal break is not a Major reversal) | MH / ML levels, internal level + Close | en, vi | ACTIVE / PROVISIONAL |
| H09 | Major reversal (S+) | ADV S3, S14, REV S3, S8; `docs/advanced/MSS_CISD_RULEBOOK.md` | h09-break-down, h09-break-up (mirror) | h09-wick-only, h09-close-equal | broken level + Close dot + known-at | en, vi | ACTIVE |
| H10 | CISD (B) | REV S5-S8; `MSS_CISD_RULEBOOK.md`, `docs/v7/FEEDBACK_ENGINE_NOTES.md` | h10-cisd-up, h10-cisd-down (mirror) | h10-no-cisd | reference Open line from its start candle + Close dot | en, vi | ACTIVE / PROVISIONAL (wave segmentation) |
| H11 | MSS (S+ and C) | REV S3, S4, S8; `MSS_CISD_RULEBOOK.md` | h09-break-down (S+), h09-wick-only, h09-wick-only-up (C) | h09-close-equal, h08-internal-only | level + wick + Close dots | en, vi | ACTIVE / PROVISIONAL (C Open check is an interpretation) |
| H12 | FVG (fair value gap) | REV2 S3-S5; `MSS_CISD_RULEBOOK.md` REV2, `docs/research/FVG_RESEARCH.md` | h12-fvg-strong-up, h12-fvg-strong-down (mirror), h12-fvg-weak-up | h12-fvg-touch | gap zone c1..c3 | en, vi | ACTIVE detection; **EXPERIMENTAL** strength thresholds (yellow "thresholds not approved" box) |
| H13 | Events, statuses and audit | FB LOG-01, REV S8; `docs/v7/FEEDBACK_ENGINE_NOTES.md`, `docs/event_schema.md` | h10-cisd-up (active slot replaced, audit keeps all) | h08-internal-only (nothing occupies the slot) | S+/B Close dots, known-at | en, vi | ACTIVE / PROVISIONAL |

All 25 catalog fixtures are shown (32 example slots; some fixtures serve two topics). EN and VI carry identical ids,
section counts, fixture ids and statuses (`tests/test_fb_b2_help.py::TestT36Parity`).

## Inventory reconciliation: implemented confirmation methods and events

| Implemented in this revision | Event kind / status (engine) | Covered by |
|---|---|---|
| 3-bar Swing High / Low, strict | swing `eligible` | H04 |
| Inside Bar / mother range, wick breakout | `inside`, `breakout`, swing `inside_rejected` | H05 |
| ISB breakout rule, SH/SL alternation, supersede / ignore | swing `isb_rejected`, `structStatus` confirmed / superseded / ignored, `replace`, `pair` | H06 |
| HH / HL / LH / LL, basic trend (UP / DOWN / UNKNOWN) | `classification`, `trend` | H07 |
| Major (MH / ML), Internal (iSH / iSL), immediate Major update | `major_established`, `major_updated`, `internal_established`, `internal_confirmed`, `internal_reversal` | H08 |
| Major reversal S+ (strict Close, tolerance 0) | `major_reversal` | H09, H11 |
| Weak MSS C (wick, Open check) | `mss_weak` | H11 |
| CISD B (reference Open of the last old-direction group) | `cisd` | H10 |
| FVG existence + strong / weak label, S+/C/B support only | `fvgs` (layer off by default) | H12 |
| One active reversal annotation, full audit | `reversal_projection` fb-1.0 | H13 |

## NOT DEFINED / not implemented (never shown as an active topic)

| Item | Where it appears | How Help shows it |
|---|---|---|
| Sideways trend | H07 | catalog phrase "Not defined by the current MSAS rules"; unclear structure is UNKNOWN |
| Other MSS variants | H11 | same phrase |
| FVG mitigation / fill | H12 | same phrase |
| Break of Structure (BoS / BO(S)) | none | not mentioned: not implemented, no source rule |
| Historical mode, HISTORICAL tab | none | not mentioned: this revision has no such mode (mode is implied by dataset and cursor) |
| FVG numeric thresholds as rules | H12 | only the catalog sentence "provisional policy, not approved by the source; alternatives are experimental research and switched off" plus the notice box |
| Owner decisions pending (EDGE-1, EDGE-2 in `FEEDBACK_ENGINE_NOTES.md`; D04 FVG gates in `FVG_RESEARCH.md`) | none | not presented as rules; articles describe the current behaviour only |

## Maintenance

- A new engine kind or rule change needs: a catalog article / example (lane E file), a row here, `node tests/test_fb_help_catalog.js`, `node tests/test_fb_b2_diagram.js`, `python -m unittest tests.test_fb_b2_help`.
- UI guides H01-H03 are hand-written in `static/help.js`; keep them in step with `static/studio.js` keys (the node test pins the key names).
- Private source decks are never referenced by path; only slide ids and local verified docs.
