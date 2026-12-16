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

The overlay-bar buttons (Inside bar, S+, C, B, Candidates) share state with the drawer. The former `Structure` master button and the
`swings` layer (zig-zag polyline and HH / HL / LH / LL / SH? / SL? labels) were **removed** (feedback UI-04): the engine still computes
the swings (`analysis.swings`, `analysis.confirmed`, JSON export), only the drawing and its controls are gone. MH / ML and the internal
levels have their own switches (`mhml`, `internal`) and no longer depend on a master. A stored preference that still carries the old
`swings` key (v1 Full profile, v2, newer schema) loads without error: unknown keys are ignored by `MSASPrefsCore`, every other choice is
kept, and the key disappears from storage on the next change (`tests/test_v71_ui_settings.js`, `scripts/v7_ui_settings_e2e.py` case
`v1-full-with-removed-swings`).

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

## Live status badge (`#feedState`, next to the last price; V7.1 I22)
The badge, the source-bar pill (`#liveStatus`) and the mode badge use ONE classification (`MSASPrefsCore.classifyLive`, tested
exhaustively in `tests/test_v71_ui_badge.js`). **LIVE is returned for exactly one combination**: feed status `live`, source age known
and <= 5 s, not a cached copy, continuity not uncertain.
| gateway state (real source) | badge EN / VI | LIVE allowed |
|---|---|---|
| `live`, age <= 5 s, continuous | LIVE / TRUC TIEP | yes |
| `live`, age 5-60 s | DELAYED / TRE | no |
| `live`, age >= 60 s | STALE / CHAM | no |
| `live`, age unknown (poll not answered / failed) | AGE UNKNOWN / CHUA RO DO MOI | no |
| `live`, `structure.continuity == uncertain` (hole the venue never filled) | UNCERTAIN / CHUA CHAC (+ "N gap(s)" chip) | no |
| `cached` (provider unreachable, stored closed history; gateway status is `error`) | CACHED / BO NHO DEM + chart notice | no |
| pending repair (`gaps_pending`) | GAP / THIEU NEN | no |
| `reconnecting`, `backfilling`, `syncing`, `connecting`, `source_changed`, `stale`, `error`, `offline` | as reported | no |
| `market_closed` | MARKET CLOSED / THI TRUONG DONG: only when the gateway itself reports it (no calendar is known to the page, nothing is inferred) | no |
(VI labels carry diacritics in `static/i18n.js`.) Three distinct facts, in three places: the state word, the source age and transport
(`0.3 s · WS|REST`), and the continuity chip; the tooltip lists them on separate lines (`Feed: ...`, `Structure: ...`, cache note,
gateway detail). Inputs: `MSASLive.status()` (SSE `feed.status`, `cached`, `uncertain`, `gaps`) and `/api/live/status` (`status`,
`transport`, `freshness_ms`, `cached`, `structure`, `gaps`) polled every second; the poll wins when it answers. Hidden for offline replay.
Test hook (diagnostics mode only): `MSASStudio.setLiveStatus({status,transport,freshness_ms,cached,continuity,gaps})`, `null` clears it.
Real-gateway browser tests: `tests/test_v71_ui_live.py` `TestBadge` (live -> delayed by the real clock -> live, gap, reconnecting, stale,
a permanent hole, cached start of the app with the venue down incl. the notice and a drawn chart, EN and VI).

## About line
The settings drawer shows `MSAS <version> · <mode> · schema <n>` (and `commit` / `arch` when the server sends them): `version` and
`schema_version` come from `/api/health` (the VERSION file), the standalone page reads `<meta name="msas-version">`. `/api/health` has no
`build` object yet: the page renders `build.commit` / `build.arch` as soon as the server adds them (request to the server lane).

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
  (button, double-click, key `End`) returns and follows (time only; a manual price range is kept).
* **Price scale** covers the visible candles and at least the 80 candles before the right edge (before: only the 80 candles before
  the replay cursor, so panning back left candles outside the plot).
* **Forming candle.** `setPartial` only stores the candle and schedules one frame: 300 updates in one task draw once.
* **Keyboard.** The canvas is focusable (`tabindex=0`): `+ -` zoom, Left/Right step, `End` Go to Live (time only), `R` Auto Scale (price only).
* **Price viewport (feedback UI-03).** Default = the automatic scale above (unchanged). A drag in the plot pans X **and** Y (diagonal
  allowed; the Y part starts after 4 px, like the click threshold); a drag on the right price axis (cursor `ns-resize`) scales the
  range around its centre (down = taller candles); the wheel over the axis scales around the price under the pointer. Either switches
  to a **manual** range `{min,max}` (`yManual`) that live ticks, closed bars, overlay re-renders and resizes never touch. It is kept
  only inside one data context (dataset, timeframe, symbol, provider, live-or-replay; decision D09) and dropped when that changes.
  While manual, a `Y: Manual · Reset Auto` pill is shown. Controls are independent: **Auto Scale** button / `R` / double-click on the
  price axis reset Y only; **Go to Live** (`Go to Latest` for an offline replay) / `End` / double-click in the plot restore the time
  window only. No drag ever fires the click-to-seek (a click without movement still seeks; a click on the axis never does). A lost
  button-up (released outside the window), `pointercancel`, `lostpointercapture` or window blur end the gesture. Candles, wicks and
  zones are clipped to the plot when the manual range puts them outside. Touch: the canvas owns every gesture (`touch-action:none`),
  one finger pans X/Y, two fingers zoom time.
* **Candles (feedback UI-01).** Drawn on the device-pixel grid: opaque black wick segments only outside the body (no wick through the
  90 % down body), body, one-device-pixel border; a doji keeps a one-device-pixel body line; body width is an integer number of device
  pixels, constant at one zoom, with at least one device pixel between neighbours once a slot is 4 device pixels wide. Theme tokens
  unchanged. The notification PNG renderer (`scripts/notify/render_snapshot.py`) draws the same way.
* **Last price (feedback UI-02).** ONE dashed line across the whole plot plus a price pill on the right axis. Live at the head: the
  forming candle's latest price (display only: it is not in `candles`, never analysed); replay, or a live series viewed behind its
  head: the Close of the cursor candle. A feed that is not provably live (`stale`, `delayed`, `offline`, `reconnecting`, `gap`,
  `cached` ...) draws the line muted amber with a `STATE . age` tag under the pill (not colour alone); `error` draws nothing.
  Label precision follows the data (2-6 decimals).
* **Diagnostics** (`?diagnostics=1`): `MSASStudio.viewport()`, `MSASStudio.perf(reset)` (per-frame draw ms, input-to-frame-end latency).
* Tests: `tests/test_fb_u1_candles.py`, `test_fb_u1_lastprice.py`, `test_fb_u1_viewport.py`, `test_fb_u1_structure.py`, `test_fb_u1_log02.py`
  (device-pixel sampling, quote / price-pill mapping, real-mouse price drags), `tests/test_v71_ui_interaction.py` (real wheel / mouse / CDP touch, 500 and 5,000 candles, desktop and 390 px, frame and
  latency bounds), `tests/test_v71_ui_live.py` (live no-jump, coalescing), `scripts/qa/v71_render_parity.py` (oracle updated: slot
  count is the zoom level, not the history length).

## Tests
`python scripts/v7_ui_settings_e2e.py` (registered in `scripts/qa_gate.py --browser`): drawer open/close by mouse and keyboard,
every toggle changes canvas drawing and not analysis/feed, persistence/reset/corrupt storage, EN/VI, status states and the
5000 ms threshold, follow-live no-jump, three viewports, no JS errors. Screenshots go to `$MSAS_E2E_SHOTS` or the system temp dir.

## Known gaps
* `scripts/build_desktop_windows.py` stages an explicit file list (already includes `settings.js`); the page-side desktop bridge replaces
  `getAnalysis` only and leaves the viewport / settings code untouched (`tests/test_v6_desktop_stage.py`).
* Packaged WebView2 / WKWebView interaction (real touch, pinch, wheel in the shipped windows) is NOT verified here; only Chromium.
* `/api/health` carries no commit / arch; the About line shows them once present.
* A calendar for MARKET CLOSED is not available to the gateway; the state exists but is never produced today.
