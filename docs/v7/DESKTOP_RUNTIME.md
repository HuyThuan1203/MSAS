# Desktop runtime (V7.1 G5: I16-I19)

Scope: the Windows and macOS desktop builds (`scripts/build_desktop_windows.py`,
`scripts/build_desktop_macos.py`, `scripts/desktop_macos_entry.py`), the persistent native engine
session (`engine_worker/desktop_session.js`, `engine_worker/native_session.py`), the shared desktop
lifecycle (`app/desktop_service.py`) and the gateway queue bounds (`market_gateway/manager.py`,
`engine_worker/host.py`). Rule engines (`static/engine.js`, `static/advanced_engine.js`) are unchanged.

## 1. Persistent native engine session (I16)

`msas_engine(.exe)` is ONE QuickJS-NG bytecode module: `static/engine.js` + `static/advanced_engine.js`
+ `engine_worker/desktop_session.js` + a std I/O tail (`SESSION_TAIL`). It is started once by the
desktop service and serves every page session. Same canonical algorithm: the session drives the existing
incremental stream API (`AdvancedStructureEngine.createStream().append()`), no rule is ported or changed.
QuickJS bytecode is reversible: the build only guarantees that the raw core JS is neither served over
HTTP nor shipped as plain source. It is not encryption.

Protocol `msas-native-session/1` (stdin/stdout, line framed):

* request: one JSON object per line `{id, op, session, revision, ...}`;
* reply: exactly two lines, a small header `{id, ok, op, session, revision, count, code?, ms, ser_ms}`
  and a payload line (JSON or `null`) that the supervisor forwards to the page as bytes, unparsed;
* `open {lineage, revision, candles}` resets a session (new dataset, source switch, replay, reload);
  `append {revision, base, candles}` exact next closed candles (`NOT_NEXT` otherwise);
  `rebase {revision, from, candles}` history replaced from index `from` (correction, gap fill);
  `analyze {revision, index, count<=16, view, base}`; `cold {candles, end}` the original full-prefix
  `calculate()` (reference, self-test); `close`, `ping`, `stats`;
* revisions strictly increase per session; an analyze or mutation with an old revision is refused
  (`STALE`): late work is never applied;
* the session keeps the closed candles and two stream cursors: `lead` (moves forward only: live head,
  forward replay) and `scrub` (restarted from candle 0 for a backward seek). A rebase invalidates
  every cursor at or after `from`. Checkpoints (`snapshot/restoreStream`) are NOT used: measured slower
  than a replay (also found by G4);
* `view:"ui"` (page): the analysis without `advanced._state`, `candles` and `path` (the page re-attaches
  its own candles slice and `path = confirmed`), and with `base {index, lens}` the four append-only
  arrays (`events`, `advanced.events`, `advanced.roleChanges`, `advanced.fvgs`) as tails.
  `view:"full"` is exactly the cold analysis (parity tests).

Supervisor (`NativeEngine`): one dispatcher thread, bounded queue (`BUSY` when full), `analyze`
requests of one session coalesce (a queued one is answered `SUPERSEDED`; the one being computed and all
mutations never are), every acknowledged mutation is mirrored (candles + revision) so a crashed, hung
(timeout) or garbled child is restarted and every session re-opened before the interrupted request runs
once more; a second failure is answered `ENGINE_UNAVAILABLE` and shown by the page (no silent fallback).

Page bridge (`BRIDGE`, staged `studio.js` only): `getAnalysis(i)` returns the cached prefix, else the
nearest cached prefix `<= i` (never a later one: no lookahead) or an empty placeholder, and asks the
session asynchronously (`fetch`, never a blocking request). One request in flight per page; the newest
wanted index wins; mutations are derived from the `candles` array itself (open / append from the
acknowledged length / rebase from the first changed candle object), so none can be lost. A reply is
used only if its session and request id match and the closed prefix it was computed from is still the
same (object identity), otherwise it is ignored. While playing, 8 prefixes are fetched per request.

## 2. One desktop lifecycle (I17)

`DesktopService.start()`: single-instance lock (`desktop.lock`, OS-released) -> server paths, VERSION,
config (desktop defaults < `msas.config.json` < forced: loopback host, external notifications OFF,
`engine_worker` off unless configured, trusted plugins only when enabled) -> native session ->
`server.start_services(cfg, notifications=False)` (gateway, storage, plugins) -> loopback HTTP on the
configured port, an ephemeral one if taken. `stop()` is idempotent, reverse order, and undoes only what
that instance started. Both entries (Windows `ENTRY`, macOS `desktop_macos_entry.py`) use it; the web
server uses the same `start_services`/`stop_services`.

`run_self_test` (`--self-test` replay, `--live-test` simulated feed; also run by the unit tests on the
staged payload): health/VERSION, no engine script in the page, no `XMLHttpRequest`, the six core-JS
routes answer 404, every replay prefix (ui view + deltas) == the engine's own cold analysis, backward
seeks, live appends, a correction, a `STALE` refusal, a killed native process recovered, a candle closed
by the simulated gateway appended live; then stop, native process gone, port released, a second instance
refused while one runs, restart on the same data folder.

## 3. Bounded load behaviour (I18)

See section 5 for numbers. Changes: engine host queue capacity 4096 in memory, FIFO disk-backed spool
beyond (nothing dropped, coalesced or reordered); acknowledged candles kept as tuples; batch selection
without copying the backlog; per-series stream inbox capacity (`INBOX_MAX` 2048): a final that does not
fit is committed by the REST path (same as a missed close), counted in `status.queues.inbox_shed`;
replay ring 5000 -> 2000 events (a resume never replays more than one listener queue) stored as compact
JSON. Partial (forming) updates remain the only coalesced data.

## 4. Latency and memory (I19)

Per-stage trace: the gateway stamps `trace.receive_ms / normalize_ms / commit_ms / publish_ms` on each
closed candle (integer ms, `time.time_ns`); the page records SSE receive and paint
(`performance.timeOrigin + now()`), and `MSASNativeBridge.stats()` reports bridge round trip, parse,
native and paint times. Clock note: gateway and page are on one host, but they use two wall-clock reads
(Python and Chromium). Treat cross-process stages as accurate to about +-1 ms plus the integer-ms
truncation. Provider-to-host clock offset is not part of these desktop numbers (offline simulated feed).

Profile before optimising: the native session's warm final splits as follows, measured with
`ms`/`ser_ms` from the reply header:

| history | append (engine) | analyze total | of which JSON serialization |
|---|---|---|---|
| 1 000  | 0.018 ms | 3.5 ms  | 3.4 ms  |
| 5 000  | 0.019 ms | 17.3 ms | 16.7 ms |
| 20 000 | 0.029 ms | 92 ms   | 90 ms   |

The engine is not the cost. The cost is serializing `swings`, `confirmed`, `accepted` and `zones`
(about 200 B per element; they grow with history). These four arrays are NOT append-only: the stream
mutates recent elements in place. Measured over 3 278 consecutive prefixes, the first changed element
was at most 5 positions (swings), or 1 (confirmed, accepted, zones), from the end. An identity-based or
tail-window delta would therefore rest on an unproven invariant, so it is not shipped. Making those
deltas exact needs the frozen engine to expose a "mutable from index" per array. Only `events`,
`advanced.events`, `advanced.roleChanges` and `advanced.fvgs` (proven append-only by the per-prefix
parity test) are sent as tails.

## 5. Measurements

Synthetic data on one Windows 11 host shared with other work (Python 3.10.6, Node 24.12, QuickJS-NG 0.18.0).
Runs are noisy at the +-30 % level: the before/after load comparison was therefore run interleaved.

Engine benchmarks (`v7_latency_probe.py --desktop`; 200 warm finals per size, 3 cold runs):

| path | 1k | 5k | 20k | 50k |
|---|---|---|---|---|
| Node reference, stream append p95 | 0.036 ms | 0.017 ms | 0.016 ms | 0.016 ms |
| Node reference, cold full prefix | 8.2 ms | 37.8 ms | 115 ms | 335 ms |
| Node reference, RSS (heap used) | 50 (7) MB | 78 (19) MB | 190 (61) MB | 319 (147) MB |
| native persistent, warm final p50 / p95 | 3.5 / 4.2 ms | 17.1 / 23.4 ms | 79 / 114 ms | (limit 25k) |
| native persistent, round trip p95, payload | 5.9 ms, 223 KB | 29.5 ms, 1.05 MB | 137 ms, 4.2 MB | |
| native persistent, RSS | 28 MB | 45 MB | 103 MB | |
| old bridge: one process + full prefix per analysis | 90 ms, 1.7 MB | 421 ms, 8.5 MB | 1 757 ms, 33.8 MB | |

`engine_worker/worker.js` opening 50k candles: 7.7 s, RSS 371 MB, 12 735 seeded signals. The ~1 GB
reported by G4 was not reproduced in this configuration. A CPU profile of a 10k open puts the time in
notification-text composition for seeded history (`scripts/notify/extract_signals.js` `compose`/`px`
`toLocaleString`, i18n `fmt`). The engine itself (`advance`) takes 68 ms of it.

Page (headless Chromium, staged desktop payload, simulated feed, 499-candle history, 2 min, 60 finals):
gateway receive->commit p95 24 ms; commit->publish p95 1 ms; publish->page p95 11.9 ms;
page receive->paint p95 25.5 ms; gateway receive->paint p50 31.7 / p95 54.5 / max 75.4 ms; bridge
61/61 ok, 0 late, 0 errors; native p95 4.9 ms.

Packaged build (`build_desktop_windows.py` with PyInstaller 6.16.0, pywebview 6.1, Inno Setup 6.7.3;
`MSAS_DESKTOP_WORK` selects the generated build folder): exe parity PASS (21 datasets, 17 s);
frozen `MSAS.exe --self-test` and `--live-test` PASS (40 replay prefixes, 20 live appends, STALE refused,
1 crash restart, 499-candle simulated history plus 1 live append, native process exited, port released,
second instance refused, restart on the same home); native p50/p95 0.29/0.72 ms (replay) and
0.41/1.69 ms (simulated); `MSAS_7.1.0-rc.1_Setup_x64.exe` 12.2 MB, unsigned. The WebView2 window
itself (paint in the packaged GUI) was not measured.

Load (`v7_load_test.py`, 100 series / 20 SSE clients, 1 s bars, 10 trades/s/series, one process):

| run | finals sent / received w/o resync | closed publish->client p50/p95/p99/max | Python RSS max, slope after warm-up | engine queue max (age) |
|---|---|---|---|---|
| before, steady 120 s | 11 900 / 11 900 | 14.5 / 36.7 / 49.7 / 77 ms | 536 MB, 219 MB/min (no plateau) | 89 (210 ms) |
| after, steady 120 s | 11 900 / 11 900 | 26.1 / 64.5 / 84.6 / 130 ms | 304 MB, 100 MB/min (ring filling) | 88 (292 ms) |
| interleaved A/B 90 s (after1, base1, after2, base2) | 8 900 each, 0 lost | p95 60.2 / 57.6 / 88.9 / 60.5 ms | 255 / 417 / 253 / 418 MB | |
| after, steady 360 s | 35 900 / 35 900 | 25.5 / 58.7 / 76.4 / 154 ms | 501 MB plateau, 19 MB/min after 60 % | 89 (455 ms) |
| before, burst 300 finals x 100 at 50 % | 41 800 / 41 800 | 21 / 922 / 1 266 / 1 618 ms | 587 MB, 270 MB/min | 30 874 in memory (30.8 s) |
| after, burst 300 x 100 | 41 800 / 41 800 | 40 / 155 / 203 / 654 ms | 352 MB, 144 MB/min | 32 964 (29 009 spooled, 36 s) |

Replay ring at steady state: 2.76 MB per series (2 000 events as JSON). Before: 5 000 event dicts,
about 3.3 KB each, so about 16.5 MB per series once full. Node worker RSS max 319 MB in 360 s; it holds
the engine state of 100 series. No final was lost, no gap, and no resync in any run. Inbox shed: 0 (the
capacity was not reached).
Interleaved runs show closed-candle latency within host noise; the earlier 120 s "after" run was taken
under heavier host load. Burst: the backlog drains within the run; in-memory engine queue bounded by 4 096.
