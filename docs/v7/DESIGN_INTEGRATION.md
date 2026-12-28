# Design integration: "Slate Atelier" shell, Event Rail, on-chart annotation (Feedback phase B, lane B1)

Scope: how the approved design (variant A "Slate Atelier": dual strip + right Event Rail) was implemented in the real app, which parts are
implemented as drawn and every place where the product deviates. The design boards are mock data ("design specification only"); nothing in
this repository is copied from them except the layout, the proportions, the colour roles and the wording of the labels. No design image is
stored in the repository.

## 1. Component map

| Design component | Implementation | Notes |
|---|---|---|
| Top bar: logo, symbol chip, mode control, Import, status pill, EN/VI, rail toggle, settings, Help | `#topbar` in `static/index.html`: `.brand-mark`, `#datasetSelect` (chip), `#modeSwitch`, `#uploadData`, `#exportAudit`, `#removeData`, `#modeBadge` + `#feedState`, `#languageSelect`, `#railToggle`, `#openSettings`, `#helpData` | 48 px, one row from 1280 px up in EN and VI (at 768 px EN is one row; VI wraps to two rows and the canvas falls to about 61.7 % of the height, below the 64 % floor that is asserted in EN only); labels collapse to icons below 1280 px, Help keeps its text label |
| Overlay strip: OVERLAYS, layer toggles, no Structure | `#overlaybar` > `#layersPanel` (`#toggleInside`, `#toggleReversal`, `#toggleRaw`) | S+ / C / B toggles are ONE "Major reversal" layer (see deviation D2); at <= 840 px the layers are a popover (`#layersMenu`) |
| Tools: crosshair, pan, zoom in / out, Auto Scale, Go to Live | `.chart-tools`: `#toolCrosshair` (C), `#toolPan`, `#zoomIn`, `#zoomOut`, `#autoScale` (R), `#goLive` (End) | Auto Scale restores the price range only; Go to Live restores the time window only (UI-03), never the replay cursor |
| Live source controls | `#liveSlot` in the overlay strip (`live_controller.js` appends `#liveBar` there) | provider / symbol / timeframe / Open live / status / back to live: unchanged behaviour, new home; fixes the 3-row wrap at 1280x720 |
| Info strip: OHLC, last price, MAJOR / INTERNAL chips | `.infobar`: `#dataDetails`, OHLC ids, `#lastClose`, `#lastDelta`, `#majorStrip`, `#internalStrip` | chips = trend icon + word + (>= 1400 px, `.structure-pivots` in `static/studio.css`) MH / ML values; INTERNAL stays behind the existing advanced-panels preference |
| Chart: price line, gutter badges, ONE active annotation | `static/studio.js` `draw()`, `static/chart_labels.js` | 104 px badge gutter right of the candles (see D5) |
| Event Rail | `#feedPanel`: pinned alerts, active card, stream, snapshot, `#auditSection` | 304 / 280 / 256 px at 1920 / 1440 / 1280; 36 px tab collapsed; bottom sheet at <= 840 px |
| Replay dock (appears only in Replay) | `#replayDock` | hidden while following the live head |
| Icons | inline SVG sprite, `docs/v7/ICONS.md` | Lucide-style, 24x24, stroke 1.75 |

## 2. Deviations from the design (all deliberate)

* **D1, no HISTORICAL mode.** The design's mode control lists LIVE / REPLAY / HISTORICAL. The product has no historical-browse mode: offline
  datasets are replays and a live series is either at its head (LIVE) or stepped back (REPLAY). The control therefore has two buttons that map
  onto existing behaviour (`returnLive`, opening the first live source, stepping back one candle). Offline, LIVE is disabled with a tooltip.
* **D2, one reversal layer.** The owner decision (one active slot for S+ and B, C only in the audit) makes the S+ / C / B toggles meaningless.
  They are replaced by a single "Major reversal" layer, preference schema 3 with migration (`docs/v7/UX_SETTINGS.md`).
* **D3, drawing toolbar stays inside the chart.** The design shows a floating tool group; the existing nine-tool drawing toolbar (with magnet,
  colour, hide, clear and its shortcuts) keeps its place on the left edge of the plot. The strip tools above are the view tools only.
* **D4, rail hero is the active reversal.** The design lists the stream newest first. The implementation pins the ACTIVE reversal card (the same
  event the chart draws) on top, then earlier slot occupants tagged "superseded on chart", then Major continuation / established steps. The
  full append-only history, weak C and internal events included, is in the collapsed "Historical audit". When no reversal is active the card
  says so instead of repeating the last candle's text.
* **D5, badge gutter is part of the plot.** *Replaced by Feedback 6, A (`FEEDBACK6_SPEC.md`): the badges stand on the price axis, there is no gutter.* The level badges (MH, ML, iSH, iSL, the reversal badge) sit in a 104 px gutter between the
  candle area and the price axis, so a line never ends under a label and a badge can step aside (leader line) without moving its line. The
  gutter is dropped below 760 px canvas width (the badges then overlay the right edge of the plot). The price pill and axis ticks start after
  the gutter.
* **D6, status redundancy kept.** `#feedState` (icon + text), `#modeBadge` and the live bar's `#liveStatus` all remain because tests, the
  desktop bridge and the live controller write them; they render the same classification (`MSASPrefsCore.classifyLive`). `#modeBadge` hides
  below 1100 px.
* **D7, Go to Latest stays in an offline replay.** The design hides Go to Live in Replay. The offline replay still needs "return the time window
  to the newest candle", so the button stays (label "Go to Latest"); it never moves the replay cursor.
* **D8, plot-share numbers.** The design table quotes chart shares of 81.4 / 80.1 / 77.4 / 74.0 % for 1920x1080 / 1440x900 / 1280x720 /
  768x600. They are not reproducible as a single geometric quantity (they are neither canvas width over viewport width nor canvas area over
  viewport area). The measured canvas height over viewport height in an offline replay with the dock visible is: 1920x1080 83.1 %, 1440x900
  81.2 %, 1280x720 76.5 %, 768x600 66.2 % (73.3 % when the dock is hidden, i.e. following a live head; live 1280x720: 82.8 %). The 768x600
  figure is lower because a replay dock (43 px) and the info strip are on screen; the bottom sheet itself costs 36 px. Tests assert floors
  (74 / 79 / 81 / 64 %) rather than the design numbers.
* **D9, rail widths follow the design table** (304 / 280 / 256 px at 1920 / 1440 / 1280) as breakpoints: >= 1600, 1281-1599 and <= 1280 px.
  The width is stable per breakpoint rather than fluid.

## 3. Parity (UX-01)

Every item of the 97-item inventory is kept except the two the design removes (Structure master toggle, swings preference). Items whose home moved:
P13 Help (button label + icon in the top bar; the Help centre is lane B2), P22-P24 (one layer), P53 `#followLive` and `#goLive` (unchanged ids), P83
`#feedToggle` (now also `#railToggle` and the `E` key), P87 hero (active reversal, D4), P89 stream (up to six rows, superseded tagged). `tests/test_fb_b1_shell.py`
T37 asserts presence, reachability and absence of dead controls (every button in `index.html` is referenced by a script) and removal of the dropped ids.

## 4. Accessibility and quality gates

* Focus ring: 2 px solid `#7fe3dc`, 2 px offset, on every control (T39 tabs through the shell and reads the computed outline).
* Status is never colour alone: icon + word (`#feedState`), word + fill on the mode control and trend chips, ALERT label on pinned alerts.
* Live regions: `#railLive` (polite, written by `primaryNotification` only), `#chartSignal` is `aria-live="off"` (the banner would announce the same
  event a second time), `#events` is off. Announcements fire once per newer active reversal per scope (R3 tests).
* EN default, VI selectable; +25 % text and VI keep the top bar and overlay strip on one row at 1280 px and wider (T38); the 768 px VI case wraps (see the top-bar row above).
* Help must not dim the chart: the chart box keeps `filter: none; opacity: 1` while a dialog is open (checked).
* Chart tokens untouched: solid `#c6d2df`, no grid, up body white, down `#66bb6a` at 90 %, black borders 60 %, wicks black 100 % (T39).

## 5. Evidence

Screenshots (untracked, private folder) for 1280x720, 1440x900, 1920x1080 and 768x600 at DPR 1 and 2, plus live 1280x720 / 1440x900 / 1920x1080, are written by
`tests/test_fb_b1_shell.py` to `$MSAS_B1_RECEIPTS` (or the private receipts folder when present) together with `b1_layout_metrics.json`.
Not verified here: packaged WebView2 / WKWebView rendering, real touch devices, Safari / Firefox.
