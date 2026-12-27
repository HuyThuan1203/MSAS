# Feedback 5: requirement trace

Owner deck of 2026-12-26, requirements in `FEEDBACK5_SPEC.md`. Engine files are unchanged. Every item has a test that fails when the defect comes back.

| Item | Code | Regression tests |
|---|---|---|
| F1 no "Y: Manual" chip; follow chip covers nothing | `static/studio.js`, `studio.css` | `test_fb5_chart_ux_browser.F1*` |
| F2 a click on the chart does nothing; drag works | `static/studio.js` | `test_fb5_chart_ux_browser.F2*` |
| F3 border `#000000` 60 %, one CSS pixel | `static/studio.js` (`drawCandle`) | `test_fb5_chart_ux_browser.F3*` (pixel reads at dpr 1 and 2) |
| F4a New York clock | `static/market_time.js` | `test_fb5_market_time.js`, `test_fb5_sessions_browser.NewYork` |
| F4b sessions | `static/sessions.js`, `GET /api/live/companion` | `test_fb5_sessions.js`, `test_fb5_sessions_browser.py`, `test_fb5_companion.py` |
| F5 O/H/L/C in both charts | `static/studio.js`, `static/layout.js` | `test_fb5_chart_ux_browser.F5*` (replay, live, forming candle, offline file) |
| N Telegram, Gmail, Zalo | `notifications/`, `scripts/notify/channels.py`, `static/notify_panel.js` | `test_fb5_notify_channels.py`, `test_fb5_notify_browser.py` |

## Independent QA

Two reviewers worked from the deck and the specification with their own scripts, on a frozen copy. Neither found a wrong value: 47,321 session checks against a separate
Python calculation, 3,832 clock checks, 994 synced-box checks, 556 click checks, 1,183 pixel checks. What they did find, and what was done:

| Finding | Result |
|---|---|
| Clock zone invisible below 1500 px | The corner under the price axis names it (`NY · EST`, or `no time zone`) |
| Session line hidden when its level is also MH/ML | Drawn after the structure lines, dashes of another period |
| Price tag of the pointer covered the box | The box stays inside the plot and moves to the other side of the pointer |
| No box in H4 for M1 candles inside the open H4 candle | Shows the forming candle's values, named "forming" |
| Synced box covered MH/ML badges | Kept inside the plot when one side has room |
| Box lost after a drag and during playback | Kept under a resting pointer |
| "UTC" in two sample names; H4 axis repeated one hour | Removed; the axis names the day |
| Waiting alerts sent after a pause | Dropped; corrections of delivered alerts still go out |
| Telegram 429 used up attempts; "Send again" kept the old count | Neither counts |
| Any HTTP 403 unlinked the chat | Only an answer of the platform itself does; other pages hold the channel |
| PC clock set back delayed all alerts | Times noted ahead of the clock no longer count |
| BOM or typing mistake in the config gave a traceback | BOM is read; a mistake is one line |
| Unlimited companion blocks | Last 400 days only, two fetches at a time |
| Malformed update ended the bot reader; mailed code could link a chat; odd error answers; nested JSON | Fixed |
| Second alert after a provider fallback (suspected) | One followed series does not repeat an alert already sent from another exchange |

## Not verified

- No message was ever sent to the real Telegram, Gmail or Zalo; the owner's accounts are needed.
- The companion series against a real exchange (simulated exchanges only), Safari and Firefox, real touch hardware.
- Packaged Windows and macOS builds, Docker.

## Our choices

Those marked **[choice]** in the specification. The owner confirmed three on 2026-12-28: 2 days as 48 hours, lines that end only when touched, no double-click to Live. Most visible: "2 days" is 48 clock hours, lines end only when touched, double-click no longer goes to Live, sessions are on by default and shown up to H4.
