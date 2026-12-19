# Feedback V7 — engine-side notes (LOG-01 projection, LOG-02 edge cases)

Scope: view selection over the existing event stream. The frozen core engines
(`static/engine.js`, `static/advanced_engine.js`) are **unchanged**; no event is
created, edited or removed. Structural replay only, not a trading signal.

## 1. Active reversal projection (`static/reversal_projection.js`, `fb-1.0`; superseded by `fb-2.0` / `fb2-major-slot-v1`: S+ only, see P-2 below)

Owner decision (feedback slide 2): the chart and the primary notification show
**one** active Major reversal. This supersedes, for what is *drawn* and
*primary-notified*, the earlier rule "show both MSS and CISD / never drop
coincident C+B". The append-only audit, the feed and exports still keep every
S+ / C / B / internal event.

| Rule | Status |
|---|---|
| Slot kinds: `major_reversal` (MSS **S+**) and `cisd` (CISD **B**) | owner decision |
| Newest visible slot event is active, irrespective of direction; older ones are `superseded` (view only) | owner decision |
| `mss_weak` (**C**) never occupies the slot | owner decision |
| Events with `layer === 'internal'` (and every `internal_*` kind) never occupy the slot | LOG-01 |
| Only events with `at < visibleLen` count; result for prefix *n* = result from the first *n* candles | no-lookahead |
| Duplicate ids (`kind:at:seq`, deterministic) count once; first delivery wins | idempotence |
| An event carrying its own `scope` with a different key is excluded; engine events carry none, so the caller passes only the current symbol/timeframe/dataset events | context isolation |
| **Same-candle tie: S+ before B, then higher engine `seq`** | **PROVISIONAL** |

Tie rule rationale: REV slides 3 and 8 make S+ the strict Close-confirmed Major
reversal, while REV slide 5 defines B as early evidence only. The engine already
suppresses C and B on a candle that produced S+ (`advance`, "A confirmed S+ takes
priority"), so the tie never occurs in engine output today; the rule is defensive
and needs owner confirmation if the engine ever emits both on one candle.

Anchor (never invented):

| Kind | `anchor.level` | `anchor.lineStartIndex` |
|---|---|---|
| S+ | `data.brokenLevel` (the broken active MH/ML) | pivot index of `data.majorPivotId` (engine id `SH-i`/`SL-i`), else `null` |
| B | `data.referenceOpen` | `data.referenceStartIndex` |

`anchor.at = anchor.knownAt = event.at` (the closing candle where it became
knowable); the pivot index is reported separately.

Primary notification: `primaryNotification(projection, state)` keeps a per-scope
high-water mark `{scopeKey: {at, id}}`. It fires only when the active event closed
on the cursor candle and is newer than what that scope already announced, so
rerender, re-delivery, checkpoint reconnect, rewind/seek and switching context
back and forth never re-announce.

Evidence: `node tests/test_fb_projection.js` (T01-T04, T09-style parity: batch,
replay-step, live `createStream`, checkpoint `restoreStream` reconnect, every
prefix of the 4 approved datasets and 5 synthetic series) and
`node tests/test_fb_projection_mutants.js` (12 mutants killed). Maximum
simultaneous reversal annotations under the previous drawing rule (40-candle
view): BTC40 2, XAU40 5, BTC48 6, XAU48 6, synthetic 4; with the projection: 1.

Open (owner decision pending):

- **P-1** Should a B (or S+) be *cleared* without replacement when a later Major
  roll (`major_updated`) or continuation changes the context? Current: no; it stays
  active until the next S+/B.
- **P-2 (CLOSED by Feedback 2, `fb2-major-slot-v1`)** CISD B is judged against the
  last old-direction candle group, not MH/ML, so it is not a Major reversal. Owner
  slide 4: only a confirmed strict-Close `S+` may occupy the Major slot; B, C and
  Internal events are audit-only (`rejected[]`). A newer B can no longer overwrite a
  prior S+. See `docs/v7/FEEDBACK2_REQUIREMENT_TRACE.md`. The engine still emits B.

- **P-3** Push notifications (`notifications/rules.py`: S+ is the default kind, B and C are opt-in) were NOT
  aligned with the one-slot rule. They are unchanged by this work. The in-app primary notification follows the slot
  (S+ and B, newest replaces older, C never); Telegram/APNs destinations still use their own kind opt-ins. Align them
  only after the owner decides.
- **P-4** (resolved in the release-remediation branch) `CLAUDE.md` and `.claude/skills/msas-engineering/SKILL.md` said
  "show both MSS and CISD / never drop coincident C+B". Owner decision (b): the single-slot rule wins for what is drawn
  and primary-notified. Both files now state it. The audit still keeps every event, C and coincident C+B included.

## 2. LOG-02 edge cases where a reversal waits (current rule, not changed)

G0 confirmed that Main flips on the first closed candle beyond the active Major
level in both directions (`tests/test_fb_engine_edges.js`, T05/T06/T07). The
"pending confirmation" wording is a presentation label (UI lane). Two edge cases
remain where the engine, by its current documented rule, waits:

### EDGE-1 — consecutive opposite S+ leave no Major level — OWNER DECISION PENDING

Fixture `rollThenBreak` (illustrative synthetic OHLC, `tests/test_fb_fixtures.js`):
S+ down at candle 12 (ML 98 broken, ML becomes null), S+ up at candle 13 (MH 118
broken, MH becomes null). On candles 13-15 both MH and ML are `null`, phase
`awaiting_major_high`; closes 100 and 98 cannot be evaluated against any level.
Same in `whipsaw` at 13. Nothing can reverse until a new swing is accepted.
Question: should the retained opposite level (or the broken level) stay testable?

### EDGE-2 — a level that becomes active on a closing-beyond candle fires one candle later — OWNER DECISION PENDING

Fixture `rollThenBreak`: candle 16 breaks the inside range of mother 13, SH-13 is
accepted and the Major pair rolls to MH 120 / ML 96 on candle 16, but candle 16
itself closes 86 < 96. Rulebook: "a pair that becomes active on this candle is first
tested by the NEXT closed candle", so S+ down is emitted on candle 17. `whipsaw`
shows the same (roll on 14 with close 91, S+ on 15). Question: should a level that
becomes active on a candle be tested against that same candle's Close?

Both are pinned (not approved) by `tests/test_fb_engine_edges.js`; changing them
requires a core-engine change, an owner decision and new regression values.
