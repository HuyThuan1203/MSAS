# V7.1 stream continuity, gaps and recovery (lane G3)

Status: **implemented, owner sign-off pending** for section 2 (the structural meaning of a hole). No rule of the core engine
(`static/engine.js`, `static/advanced_engine.js`) was changed.

## 1. Two independent questions

| Question | Field | Values |
|---|---|---|
| Is the data current? (transport freshness) | `status` / `feed.status` | `live`, `delayed`, `stale`, `gap`, `reconnecting`, `error`, `source_changed`, ... (DATA_CONTRACT 2.3) |
| Is the closed history continuous? (structural continuity) | `structure` in `status_view()` and `snapshot().live` | `continuous` or `uncertain`, `unresolved_gaps`, `gap_spans` |

A series can be `live` and `uncertain` (the venue never had the candle), or `stale` and `continuous` (the venue went quiet).
Neither implies the other. The UI pill shows the first, the notice line shows the second.

## 2. Policy for a hole that stays in the closed history

1. Nothing is fabricated: no bar, no interpolation, no carried-forward OHLC. The candle after the hole is the neighbour in the
   array only; it carries `gap_before: true` (snapshot candles and every candle event).
2. The series keeps running. `gaps` counts the holes, `gaps_pending` those still being repaired. A late fill restores
   continuity (history.reset + engine rebase), nothing is remembered about the hole.
3. **Marker** (`structure.continuity == 'uncertain'`): the whole retained history that still contains a hole.
4. **Held alerts** (default, `realtime.hold_uncertain_signals = true`): a NEW swing record whose confirming 3-candle window
   (`index-2 .. index`) contains both sides of a hole is *uncertain*. It is recorded in `recent_signals` with
   `continuity: 'uncertain'` and kept in `LiveManager.held_signals`, but it is **not** passed to `signal_listeners`
   (Telegram, push, plugins). A later `update` / `retract` of such a held alert is not forwarded either (it was never
   announced). `update` / `retract` of announced alerts always pass. Set the option to `false` to push them anyway; the flag
   `continuity` is attached in both cases.
5. Major / Internal levels that were set before the hole are price facts and are **not** marked: only the swing window that
   physically spans the hole is. This is the narrowest definition; whether a wider one is needed is the owner decision below.
6. Not done: re-releasing a held alert when the hole is later filled. After the fill the engine rebase reports changes only;
   the previously held alert stays visible in the API and on the chart (browser engine) with its flag.

### Owner decisions required

| Decision | Implemented default | Alternative |
|---|---|---|
| Which signals are "across" a hole | swing confirmed by a window spanning the hole | everything after the hole while it is in the history |
| Held alert delivery | not pushed, kept in API | push with an "uncertain" label (needs notifier change, `notifications/`) |
| Re-release after a late fill | no | engine diff must report unchanged held keys |
| DATA_CONTRACT 2.3 sentence "candles next to the gap are neighbours" | superseded here | keep and reword |

## 3. Recovery states (I07)

* Provider unreachable at start, store has closed rows: `snapshot()` returns them with `live.cached = true`
  (display only: no event, no engine input; rows the local clock has not closed plus the settle margin are left out). The
  first successful bootstrap emits `history.reset` and clears the flag.
* Source switch: new `lineage_id`, its own store folder, `source.changed` + `history.reset`. Stream items, held finals and
  forming candles of the old lineage are dropped. The browser keeps the previous chart and says it is not updating until the
  new history arrives.
* Outage with the app running: the chart stays; polls page from the re-read cursor; the prefix after recovery equals an
  uninterrupted run (test `test_outage_replay_gives_the_same_prefix_as_an_uninterrupted_run`).

## 4. Adversarial inputs (I09) - behaviour

| Input | Behaviour |
|---|---|
| Duplicate native final (identical) | dropped, no event |
| Native final differing from the stored candle | not applied; REST poll scheduled now; REST decides (`candle.corrected`, revision + 1) |
| Final older than the retained window / unknown old open | not stored; REST asked |
| Out-of-order burst | held in `_pending_finals` (cap 512, farthest dropped), applied in order in one pass once the gap is closed |
| Gap before a native final | held, REST repairs first, never skipped |
| Invalid OHLC / non-finite / negative volume (stream) | dropped, `stream_errors`++ |
| Invalid row in a REST page | quarantined per candle (`quarantined_rows`), the other rows of the page are used; an invalid new candle is a hole, an invalid revision of a stored candle is ignored (last good revision stays); never triggers a venue fallback by itself |
| Repeated identical REST observation | no new revision |
| Price text precision (`105.50000000` vs `105.5`) | parsed to the same float: no correction |
| Late data of the previous lineage | dropped by lineage check (sink, inbox, pending, retry) |
| Snapshot then listen(after = high-watermark) | every later event exactly once, else `resync` |
