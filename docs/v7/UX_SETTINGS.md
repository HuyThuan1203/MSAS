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

## Layers and defaults (`static/settings.js` `DEFAULTS`)
| key | label | default | note |
|---|---|---|---|
| mhml | Main levels MH / ML (+ anchor markers) | on | as before |
| internal | Internal levels iSH / iSL | on | as before |
| swings | Swing points SH / SL and path | on | as before |
| major_reversal / mss_weak / cisd | MSS S+ / MSS C / CISD B labels | on | coincident C + B both render |
| fvg | FVG strength suffix on MSS/CISD labels | on | suffix already shown today |
| fvgZones | FVG zones (gap boxes from the engine's causal FVG ledger) | **off** | new extra detail |
| inside | Inside Bars | on | as before |
| raw | Candidate swings | off | as before |
| volume | Volume bars (bottom 16%, only if the data has volume) | **off** | new, never drawn before |
| priceLabels | Axis values, last-price line/pill, level values | on | as before |
| drawTools | Drawing toolbar | on | saved drawings stay |
| advancedPanels | Internal-structure strip and feed internal rows | on | CSS hide only; Main strip stays |

The old overlay-bar buttons (Structure, Inside bar, S+, C, B, Candidates) remain and share state with the drawer
(`Structure` is the master for mhml + internal + swings).

## Persistence and first paint
`localStorage["msas.prefs.v1"] = {"v":1,"layers":{...}}`. Unknown or non-boolean keys are ignored; corrupt JSON falls
back to defaults. `settings.js` reads it synchronously before `studio.js` draws; a small inline head script mirrors
`drawTools` / `advancedPanels` onto `<html data-hide-draw|data-hide-adv>` before first paint (no flicker).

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

## Tests
`python scripts/v7_ui_settings_e2e.py` (registered in `scripts/qa_gate.py --browser`): drawer open/close by mouse and keyboard,
every toggle changes canvas drawing and not analysis/feed, persistence/reset/corrupt storage, EN/VI, status states and the
5000 ms threshold, follow-live no-jump, three viewports, no JS errors. Screenshots go to `$MSAS_E2E_SHOTS` or the system temp dir.

## Known gaps
* `scripts/build_desktop_windows.py` stages an explicit file list; it must add `settings.js` (not an owned path of this lane). `studio.js` falls back to built-in defaults if `settings.js` is absent, so a stale stage degrades gracefully but has no drawer.
* Live badge is verified with injected states and the replay-derived live payload, not against a running gateway with real `freshness_ms`.
