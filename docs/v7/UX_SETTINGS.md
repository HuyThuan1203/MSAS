# V7 UX: settings, layers, live status badge (lane G4A)

Principle: **display preferences change only what is drawn.** They are never read by the engines, never alter an
analysis object, the notification feed content or any alert subscription. The E2E asserts this by comparing
`MSASStudio.snapshot()` analysis (diagnostics mode) and the feed DOM before/after every toggle.

## Settings drawer
Top-bar button `Settings` opens a modal drawer (`<dialog id="settingsDialog">`): Esc / x / backdrop / Close close it,
focus moves in on open and returns to the opener, Tab stays inside, switches are real checkboxes (`role="switch"`, Space).
Groups (progressive disclosure; only *Chart display* and *Structure layers* start expanded):
Data source & instrument (read-only: dataset, provider, symbol, timeframe, transport, feed status, freshness),
Chart display, Structure layers, Drawings & tools, Appearance & language, Advanced diagnostics. `Reset to defaults` in the footer.

## Layers and defaults (`static/settings.js` `DEFAULTS`, V7.1 I20)
First install = **compact view**: one large chart, the event stream, Main trend + MH / ML on the chart and the essential Main-change
alert (S+). Every advanced layer is opt-in. `LEGACY_DEFAULTS` is what V7 showed; the drawer's *Full analysis* preset restores exactly that.
| key | label | compact default | note |
|---|---|---|---|
| mhml | Main levels MH / ML (+ anchor markers) | **on** | |
| major_reversal | MSS S+ labels (Main change) | **on** | essential alert |
| priceLabels | Axis values, last-price line/pill, level values | **on** | |
| mss_weak / cisd | MSS C / CISD B labels | off | rendered when on, coincident C + B both |
| internal | Internal levels iSH / iSL | off | |
| swings | Swing points SH / SL and path | off | |
| inside | Inside Bars | off | |
| fvg | FVG strength suffix on MSS/CISD labels | off | |
| fvgZones | FVG zones | off | |
| raw | Candidate swings | off | |
| volume | Volume bars (only if the data has volume) | off | |
| drawTools | Drawing toolbar | off | saved drawings stay |
| advancedPanels | Internal-structure strip and the feed's structure snapshot | off | CSS hide only; the Main strip stays |
Critical data errors (`#errorbox`), the live notice and the status badge are never hidden by a layer. MH / ML prices live once in the
strip above the chart: the feed's snapshot table is part of the hidden panels (its cells stay in the DOM for audits); event
narratives are event text and are not rewritten.

The old overlay-bar buttons (Structure, Inside bar, S+, C, B, Candidates) remain and share state with the drawer
(`Structure` is the master for mhml + internal + swings).

## Persistence, versioning and migration
`localStorage["msas.prefs.v1"] = {"v":2,"layers":{...}}` (the key keeps its name: older builds and the first-paint script read it).
v2 stores **only the layers the user chose**; everything else follows `DEFAULTS`, so changing a default later never flips a choice and a
choice is never mistaken for a default. Rules (pure code `MSASPrefsCore`, tested in Node by `tests/test_v71_ui_settings.js`):
* v1 (`{v:1,layers:{14 keys}}`, or no `v`) = explicit choices on top of `LEGACY_DEFAULTS`: the same view as before. Not rewritten at load;
  the next change writes v2.
* No prefs, no `msas.prefs.seen` stamp, but older MSAS traces (`msas.feedCollapsed`, `msas-ui-language`, `msas.drawings.v1:*`): an
  install that never opened Settings. It keeps its view (the legacy set is stored once). Only a clean profile starts compact; the
  stamp `msas.prefs.seen` stops a second visit of a clean profile from being read as an upgrade.
* Corrupt JSON, wrong shape, junk values: defaults, never an exception; the raw text is kept in `msas.prefs.v1.corrupt`; the next change
  writes valid v2. A newer schema is read best-effort. Reset to defaults stores `{"v":2,"layers":{}}`.
* An inline head script mirrors `drawTools` / `advancedPanels` onto `<html data-hide-draw|data-hide-adv>` before first paint with the same
  rules (a test compares it with `MSASPrefsCore` on 23 storage states).
* Browser tests: `scripts/v7_ui_settings_e2e.py` section I (compact, every layer opt-in really appears, presets, C + B at 390 px) and J
  (seeded v1 / partial / v2 / newer / junk / six corrupt shapes / legacy upgrade).

## Live status badge (`#feedState`, next to the last price)
States: LIVE, DELAYED, GAP, RECONNECTING, MARKET CLOSED, OFFLINE, CONNECTING, BACKFILLING (+ STALE, ERROR, SOURCE CHANGED); EN and VI in `i18n.js`.
Inputs: client feed status from `MSASLive` (fed by `feed.status` events) plus `/api/live/status` `transport` ('ws'|'rest')
and `freshness_ms`, polled every second while a live series is open. Shows freshness age ("0.2 s") and transport (WS/REST).
Rules: LIVE only when status is exactly `live` (a not-live server status also vetoes it); `live` with `freshness_ms > 5000`
shows DELAYED (client side); missing freshness shows no age. Hidden for offline replay. Test hook (diagnostics mode only):
`MSASStudio.setLiveStatus({status,transport,freshness_ms})`, `null` clears it.

## Follow-live
Panning away from the newest candle never moves the view when candles close (live mode keeps `current`); a `LIVE ▸`
control (`#followLive`, replay datasets: `Latest ▸`) appears and snaps back via `returnLive`. In live mode the slot width
is constant even while history is shorter than the window (previously the width rescaled on every close).

## Chart interaction (V7.1 I21)
Implemented in `static/studio.js` (`viewSpan`, `setZoom`, `panTo`, pointer handlers). Display only; nothing here reaches an engine.
* **Slots.** The window is always `visibleBars` slots (default 40, range 8-200), also when the history is shorter or grows:
  the candle width depends only on the zoom level and the chart width. Replay: right edge = newest revealed candle unless
  the user panned (`viewRight`); live: the right edge is the replay cursor, one slot is kept for the forming candle.
* **Zoom.** Wheel is proportional (`exp(deltaY * 0.002)`, a trackpad pinch = ctrl+wheel is finer), clamped per event, pinch with two
  pointers, keys `+` / `-`. With the view panned into history the candle under the cursor stays put; otherwise the newest candle
  stays put. Horizontal wheel pans.
* **Pan.** Pointer Events (mouse, pen, touch; the canvas has `touch-action:none`). Replay pans the window; a live series moves its
  replay cursor, so a pan never shows candles that are not closed yet. Pinch -> one finger continues as pan without a jump.
* **No jump.** Closing candles, resyncs of the same series and `Next` never move a viewport the user panned; `Latest ▸` / `LIVE ▸`
  (button, double-click, key `End`) returns and follows.
* **Price scale** covers the visible candles and at least the 80 candles before the right edge (before: only the 80 candles before
  the replay cursor, so panning back left candles outside the plot).
* **Forming candle.** `setPartial` only stores the candle and schedules one frame: 300 updates in one task draw once.
* **Keyboard.** The canvas is focusable (`tabindex=0`): `+ -` zoom, Left/Right step, `End` follow.
* **Diagnostics** (`?diagnostics=1`): `MSASStudio.viewport()`, `MSASStudio.perf(reset)` (per-frame draw ms, input-to-frame-end latency).
* Tests: `tests/test_v71_ui_interaction.py` (real wheel / mouse / CDP touch, 500 and 5,000 candles, desktop and 390 px, frame and
  latency bounds), `tests/test_v71_ui_live.py` (live no-jump, coalescing), `scripts/qa/v71_render_parity.py` (oracle updated: slot
  count is the zoom level, not the history length).

## Tests
`python scripts/v7_ui_settings_e2e.py` (registered in `scripts/qa_gate.py --browser`): drawer open/close by mouse and keyboard,
every toggle changes canvas drawing and not analysis/feed, persistence/reset/corrupt storage, EN/VI, status states and the
5000 ms threshold, follow-live no-jump, three viewports, no JS errors. Screenshots go to `$MSAS_E2E_SHOTS` or the system temp dir.

## Known gaps
* `scripts/build_desktop_windows.py` stages an explicit file list; it must add `settings.js` (not an owned path of this lane). `studio.js` falls back to built-in defaults if `settings.js` is absent, so a stale stage degrades gracefully but has no drawer.
* Live badge is verified with injected states and the replay-derived live payload, not against a running gateway with real `freshness_ms`.
