# Feedback 5 (owner deck "Feedback App Ver 26 Dec 2026"): specification

Status: owner requirements, 2026-12-26. Items marked **[choice]** are ours, not in the deck; they were reported to the owner (three confirmed on 2026-12-28, see `FEEDBACK5_TRACE.md`).
**Replaced in part by `FEEDBACK6_SPEC.md`:** the badge gutter (F1, F4b), the look and the upper timeframe of session lines (F4b: solid, no names, up to M30) and the word "forming" (F5).
Everything here is presentation or delivery. `static/engine.js` and `static/advanced_engine.js` are NOT changed; engine output stays byte-identical.

## F1. No "Y: Manual - Reset Auto" chip (slide 2)

- The chip is removed completely (element, CSS, i18n keys, help text), in chart 1 and chart 2. No other notice replaces it.
- A manual price range still works (drag plot, drag axis, wheel over axis). Reset stays available through the existing Auto Scale button, key `R` and
  double-click on the price axis.
- Nothing floating may cover an indicator badge in the badge gutter: the `LIVE` / `LATEST` follow chip (`#followLive`) must not intersect any badge
  rectangle or the price-axis labels, at 1 and 2 charts, dpr 1 and 2.

## F2. Left click does nothing on the chart (slide 3)

- A click (mouse, pen, touch) in the plot never moves the replay cursor, the view, or the price range, and does not stop playback.
- Hold and drag pans as before. The price axis keeps drag, wheel and double-click (Auto Scale).
- **[choice]** Double-click in the plot is also left clicks, so "Go to Live" by double-click in the plot is removed. The Go to Live button, the follow chip and
  `End` stay.
- Drawing tools keep their clicks when a drawing tool is active or a drawing is hit. List rows (events, FVG, audit) still seek: they are not the chart.

## F3. Candle border contrast (slide 4)

- Up and down candles: border `#000000` at opacity 0.6. This was already the token; the visible defect is the width: always ONE device pixel, so half a CSS
  pixel on a HiDPI screen. Measured from the owner's slide 6 reference (TradingView), the border is one CSS pixel.
- Border width in device pixels: `max(1, round(dpr))`, reduced so at least 1 device pixel of body colour stays inside whenever `bodyDev >= 3`
  (and the interior height likewise while the body is tall enough). No double painting: corners are not darker than edges.
- All edges stay on whole device pixels; wick, body width and spacing do not change. Wicks stay black 100 %.

## F4. New York time and sessions (slides 5-6)

### F4a. Clock
- Every time shown for a chart is New York time: UTC-5 in winter (EST), UTC-4 in summer (EDT), switched automatically. This covers axis, crosshair tag,
  tooltip, sync tag, replay time label, first / last time, feed, audit, FVG list, structure panel pivot times, inside-bar tag, news times, help diagrams that use the live
  chart. The header names the zone (`New York · EST` or `EDT`), never a wrong "UTC";
  the corner under the price axis names it at every window size.
- Presentation only. Candle objects, dataset ids, drawing anchors, audit export, stored data, event ids, sync protocol and engine input keep the source time.
- `static/market_time.js` (UMD, `MSASMarketTime`) is the ONE converter. Rule-based (US rule: 2nd Sunday of March 02:00 to 1st Sunday of November 02:00; 1987-2006: 1st Sunday of April
  to last Sunday of October), no dependence on `Intl`; the tests compare it with `Intl` `America/New_York`.
- Daily and longer candles show the source trading date unchanged (**[choice]**, as TradingView): 2026-12-17 D1 must not become 12-16 19:00.
- A dataset without a time zone is never guessed. It keeps its written clock and the header says the zone is unknown. **[choice]** Settings offer an explicit zone for such data
  (not set / UTC / New York / other fixed offsets), stored per dataset; "New York" there means the written clock is New York wall time.

### F4b. Sessions indicator (built in)
| Session | New York time | Default colour (sampled from the owner's picture) |
|---|---|---|
| Asia | 20:00-00:00 | `#df6b92` |
| London | 02:00-05:00 | `#55b9d1` |
| New York AM | 09:30-11:00 | `#762326` |
| New York PM | 13:30-16:00 | `#3861f6` |

- For every session: highest High and lowest Low of the CLOSED candles inside it (`open >= start` and `close <= end`). No session background is drawn.
- Each level is a dashed line, 1 CSS px, starting at the candle that made it (the earliest one on a tie), going right.
- A running session shows its level so far (it only uses closed candles). Mitigation is tested only after the session has ended.
- Mitigated: first closed candle after the session end with `High >= level` (highs) or `Low <= level` (lows); touching counts. The line ends at that candle and stays visible.
- Unmitigated: the line runs past the cursor candle by a reasonable offset (**[choice]** 10 slots), clipped to the plot. The deck's text ("extend to right till mitigated") rules; its
  picture also ends lines when the same session starts again. **[choice]** this is an option, default OFF.
- Shown: sessions whose start lies in the last 2 days (48 h) before the close of the cursor candle, at most 8 sessions / 16 lines. **[choice]** days adjustable 1-5.
- No look-ahead: nothing uses a candle that closes after the cursor candle's close. In a live chart at its newest candle, the newest closed companion candle is allowed.
- Exact boundaries need candles whose interval divides 30 minutes. Order of sources: (1) for local data the dataset as stored (`basePayload`), even if the chart shows a higher
  timeframe; (2) for live data the chart's own candles when they qualify AND reach back far enough, else the same instrument's M15 series (M15 gives the same extremes).
  A live M1 chart holds 500 candles (8 h) and an H4 candle cannot be split, so both need the companion.
- Data that begins inside a session: that session is not drawn (its extreme is unknown). Holes inside a session: drawn from the candles that exist, never invented.
- Chart timeframes up to H4. Above it, or with an unknown zone or a base above M30, nothing is drawn and the Settings row says why (EN / VI).
- `static/sessions.js` (UMD, `MSASSessions`): pure `compute(...)` testable in Node, plus settings UI. Settings: on / off, one switch and colour per session, days, labels on / off (default off,
  as the picture), stop at the next same session on / off (default off). **[choice]** Default ON.
- On a level that is also MH/ML both lines stay visible: the session line is drawn after the structure lines, with another dash period.
- Lines never enter the badge gutter, never cover candles (drawn below them), and never change the price scale.
- Works in chart 1, chart 2, the offline single-file build and the desktop build.

## F5. Synced crosshair shows OHLC in both charts (slide 7)

- With crosshair sync on, the chart that only receives the pointer shows for its own candle at that instant: the tooltip box (time, O, H, L, C, Volume) AND the O/H/L/C readout in its header,
  with its OWN values. Both directions.
- Different timeframes: the candle that contains the instant (existing `candleAt` rule). No candle there, sync off, crosshair off, chart covered, pointer gone: no box, and the readout returns to the cursor
  candle. No look-ahead (never a candle after that chart's cursor).
- Live: an instant inside the candle a chart is still forming shows that candle, as drawn, with the word "forming" in its box. It is not analysed.
- Playback, a new live candle and the end of a drag keep the boxes under a resting pointer; the user's own step hides them until the pointer moves.
- The box follows the marked candle, stays inside the chart, does not cover the marked candle, and disappears together with the sync line.
- A live tick, a new closed candle, a correction, a pan or a zoom while the pointer rests keeps box, readout and line on the same candle.
- No message loop; a pointer move does not redraw the canvas of either chart.

## N. Notifications: Telegram, Gmail, Zalo

- One outbox, several channels. The existing guarantees stay (idempotent enqueue, no automatic resend when delivery is uncertain, corrections, quiet hours).
- Secrets only from environment variables, never in config, database, logs, API answers or UI. Everything is OFF by default.
- Alert texts state the candle time in New York time and in UTC.
- A test-send command and a status page per channel; the owner's guide is `docs/notify/SETUP_CHANNELS_VI.md`.

## Acceptance

`docs/v7/FEEDBACK5_TRACE.md` maps every line of the deck to code, test and evidence. An independent QA agent writes its own tests from the deck and this file, not from the implementation.
