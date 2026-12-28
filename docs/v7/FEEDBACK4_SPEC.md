# Feedback 4: drawing tools, two charts, news alerts, S/R model

Source: owner deck "Feedback App UI và tính năng" (8 slides, 2026-12). Not published.
Replaced in part by `FEEDBACK6_SPEC.md`: templates (A8, their controls) and Fibonacci lines and label places (A10).
Status: **S** = stated on a slide, **I** = our interpretation where the slide is silent. Nothing here changes the
market-structure engine: `static/engine.js`, `static/advanced_engine.js` and every raw event stay byte-identical in output.

## A. Drawing tools (slides 2-4)

| # | Requirement | |
|---|---|---|
| A1 | Magnet ON: the FIRST anchor snaps to O/H/L/C, exactly like the second. Applies to trend, ray, hline, vline, rect, fib, measure, and to dragging a handle. | S |
| A2 | The snap target is shown BEFORE the click (hover marker on the candle value) so the user sees where the first anchor will land. | I (the reported defect is that anchor 1 depends on the mouse) |
| A3 | Snap radius is measured in screen pixels in both axes, picks ONE nearest target, and has hysteresis (enter radius < leave radius) so the pointer never flickers between close O/H/L/C values. Outside the radius the pointer is free. Holding Ctrl/Cmd inverts magnet temporarily. | S (sensible offset) / I (values) |
| A4 | A magnet-snapped anchor stores the exact OHLC number (no float drift) and the exact candle time, `d = 0`. | S |
| A5 | Shift while placing/dragging the second anchor of a two-point line (trend, ray): exactly horizontal (0°) or vertical (90°), chosen from the relative position of the pointer, with hysteresis around the switching diagonal. Pressing or releasing Shift updates the preview without a mouse move. | S |
| A6 | Shift has priority over the magnet on the constrained axis: a horizontal line keeps price 1 exactly equal to price 2; a vertical line keeps the time of anchor 1 exactly. The free axis may still snap. | I |
| A7 | Text annotation on every line and box (trend, ray, hline, vline, rect, fib), editable afterwards; position and size selectable. | S |
| A8 | Named presets per tool: save, choose before drawing, apply to a selected drawing, rename/overwrite, delete, one default per tool. Persisted across reloads. | S |
| A9 | Line colour (any colour), width, and style solid / dashed / dotted. Boxes: border and background colour and opacity separately. | S |
| A10 | Fibonacci: each level on/off, own colour, own value, own text; background on/off, opacity; labels (value / price) on/off; custom levels. | S |
| A11 | Settings are reachable from a small floating toolbar next to the selected drawing and a settings dialog (style / text / levels tabs as applicable), like TradingView; also lock, duplicate, delete. Undo AND redo. | I ("tham khảo setting của TradingView") |
| A12 | Old saved drawings (`msas.drawings.v1:*`) keep loading and look the same. Corrupt or hostile stored values never throw and never reach the canvas/DOM unvalidated. | I |
| A13 | Two documents showing the same dataset (pane 1 and pane 2) keep drawings in step through the `storage` event. | I |

Contract: pure logic in `static/drawing_core.js` (`window.MSASDrawingCore`, also `module.exports`). `window.MSASDraw.state()` keeps every
existing field and adds `presets`, and per item `style`, `text`. DOM ids: `#drawTools`, `#drawMagnet`, `#drawBar` (floating toolbar), `#drawSettings` (dialog),
`#drawPresetSelect`, `#drawPresetName`, `#drawPresetSave`, `#drawPresetDelete`, `#drawUndo`, `#drawRedo`.

## B. Two charts on one screen (slides 5-6; the owner's PRIORITY)

| # | Requirement | |
|---|---|---|
| B1 | Layout menu: 1 chart, 2 charts left/right, 2 charts top/bottom. | S |
| B2 | The size of each pane is adjustable with a draggable divider (mouse, touch, keyboard arrows); double-click = 50/50. | S |
| B3 | Each pane has its own instrument and its own timeframe, independent of the other. | S |
| B4 | The same instrument can be shown on a large and a small timeframe. Live series use the provider's timeframes. Offline/imported datasets offer higher timeframes aggregated locally from their CLOSED candles; an incomplete bucket is never shown as closed, a missing candle inside a bucket is reported. | S / I |
| B5 | Sync switches, each independent: Symbol, Interval, Crosshair (by time), Visible range. | S (slides 5 and 6) |
| B6 | Crosshair sync is by absolute time: on a different timeframe the other pane marks the candle whose interval contains that instant; no candle there = no mark. | S |
| B7 | Range sync: the other pane shows the same time span as far as its data and zoom limits allow. In replay the other cursor moves to the last candle CLOSED at or before the source candle's close: never a look-ahead. With Range sync off the replay cursors are independent. | S / I |
| B5b | TradingView's separate "Time" and "Date range" switches are one switch here (Visible range), because slide 5 lists exactly three items: timeframe, cursor position, visible range. Symbol comes from the slide 6 picture. | I |
| B8 | No feedback loops: one user action gives at most one update of the other pane. | I |
| B9 | Layout, split ratio, sync switches and pane 2's instrument/timeframe survive a reload. | I |
| B10 | Works in the live server, the single-file offline build (`file://`) and the desktop builds; usable at 1366x768 and stacks sensibly on a narrow window. | I |
| B11 | One active pane (visible outline). Keyboard shortcuts act on the active pane only. Reversal notices are not duplicated for the same series. | I |

Design: pane 2 is the same page in a same-origin `<iframe>` with `?pane=2` (compact chrome), so each chart keeps its own engine, live stream, drawings and
replay with no shared mutable state. Host and pane talk only through a small versioned `postMessage` protocol (works for `file://` too; the sender
window is checked). Code: `static/layout.js` (`window.MSASLayout`), `static/layout.css`, `static/resample.js` (`window.MSASResample`).
DOM ids: `#layoutMenu`, `#layoutPanel`, `[data-layout="1|2v|2h"]` (2v = left/right, 2h = top/bottom), `#paneDivider`, `#pane2` (iframe),
`#syncSymbol`, `#syncInterval`, `#syncCrosshair`, `#syncRange` (role=switch, `aria-checked`). `MSASLayout.state()` returns `{layout, ratio, sync, active}`.

## C. High-impact USD news (slide 7)

| # | Requirement | |
|---|---|---|
| C1 | Source and impact level: Forex Factory (its public weekly export `https://nfs.faireconomy.media/ff_calendar_thisweek.json`). Only impact High (red folder) and country USD. | S |
| C2 | Markers on the TIME AXIS of the chart, at the exact moment, on every timeframe (H4/D1: inside the candle that contains the event). | S |
| C3 | Compact marker; click expands a short explanation of the event (what it is, why it matters, time, forecast, previous). Click again, Escape or outside closes. EN and VI. | S |
| C4 | Several events at one moment collapse into one marker with a count; markers that would overlap are grouped. | I |
| C5 | Upcoming events are markers at their own FUTURE time on the axis, right of the newest candle, as in the slide 7 picture (flags on 8 and 9 July, last candle 7 July). The chart can be panned into empty future space (no candle, no price is drawn there); the default view and candle width stay as they are. | S (picture) |
| C5b | A chip at the right end of the axis names the next event with a countdown; clicking it brings the event into view when it is within reach and opens its explanation. | I |
| C5c | A market that closes at weekends (recognised from the weekend breaks of the series itself) keeps its rhythm in the future space: after Friday's last slot comes the first slot of the next session. A series that shows no such break is assumed to trade on. Time labels and the crosshair time use the same grid. | I |
| C6 | Times are converted from the feed's explicit UTC offset; DST is never guessed. | I |
| C7 | The server fetches at most once per hour with back-off, caches on disk, and keeps a growing archive so past weeks stay available. A failed fetch keeps the last data and shows its age. Never a fabricated event or value; the feed has no "actual" value and the UI says nothing about it. | I |
| C8 | Off switch (chart layer + server config `news.enabled`). With real-time off and in the single-file offline build there is no network access. | I |
| C9 | A dataset without a known time zone: markers are not placed by guesswork; the panel says why. | I |

Code: `app/news_calendar.py`, `GET /api/news?from=&to=` → `{enabled, source, fetched_at, stale, error, events:[{id,title,at (UTC ISO),country,impact,forecast,previous}]}`,
`static/news.js` (`window.MSASNews`), `static/news_catalog.js` (explanations), `static/news.css`. DOM: `#newsLayer` container, `.news-marker[data-event-ids]`, `#newsPopover`, `#newsNext`, `#toggleNews`.

## D. Speed (owner's message: "the system is getting slow")

| # | Requirement |
|---|---|
| D1 | A replay step costs O(1) amortised engine work instead of re-analysing the whole prefix, with output identical to `analyzePrefix` + `analyzeAdvancedPrefix` at every index. |
| D2 | Pointer moves do not redraw candles, rebuild the feed or touch unrelated DOM. |
| D3 | Static files: validators (ETag/304) and gzip; API JSON gzip for large bodies. Security headers unchanged. |
| D4 | The QA gate runs independent suites in parallel (`--jobs`), same checks, same verdicts. |
| D5 | Before/after numbers are measured with one script on the same data and recorded. |

## E. Top-down S/R model (slide 8; separate task, not part of the app)

| # | Requirement | |
|---|---|---|
| E1 | Quantitative logic based on traded volume at price. | S |
| E2 | Uses the fractal property of price (same behaviour at each timeframe, different formation and influence time) and Wyckoff cause and effect. | S |
| E3 | Multi-timeframe: H4 for the big picture and potential S/R zones, M15 for early confirmation and entry signal. | S |
| E4 | One instrument at a time. | S |
| E5 | Proposed workflow and backtest data. | S |
| E6 | Separate PDF. | S |

Code: `research/sr_model/`. Results are reported as measured, including negative ones; not wired into the app without the owner's approval.

## Shared rules

* New UI strings: each module extends `MSASI18N.UI.en` / `.vi` itself (same keys in both); no edits in the middle of `i18n.js`.
* New CSS in the module's own file, using the tokens of `studio.css`. No external requests, no new dependency.
* New static files are added to `static/index.html`, `scripts/build_standalone.py` and `scripts/qa_gate.py`.
* Never edit an existing test expectation to get green. If an old test contradicts this spec, report it.
