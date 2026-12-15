# V7 independent QA

Four review rounds were done on 2026-12-15 by a separate Claude agent that did not write the code. It worked on fresh clones, ran its own attack scripts and changed nothing in the repository. This is not a human review.

| Round | Commit reviewed | Result | Fixed in |
|---|---|---|---|
| 1 | `d1f6d0b` | Do not merge: 3 High, 4 Medium, 3 Low | `2fda26b`, `9c5cae7` |
| 2 | `9c5cae7` | Outage alert flood, lost retraction, incomplete event log, slow start | `db619b7` |
| 3 | `db619b7` | No blocker: 1 Medium, 2 Low | `589e8ea`, `8a03a7e` |
| 4 | `8a03a7e` | No blocker: 3 Medium, 5 lower | `58dfc4d` |

`58dfc4d` itself had no fresh independent review. The round 4 attack scripts were run again on it by the author, and they no longer show the defects listed as fixed below.

## Main defects found and fixed

- Alerts, retractions and durable events could be lost after a restart, a late gap fill or an engine crash.
- After a long outage, old signals were sent as new alerts.
- A provider switch could put a candle of the old venue into the new series.
- The login redirect accepted an injected header (a valid token was needed).
- Round 4:
  - the chart kept the old venue's candles after a fallback if the new history had a gap;
  - a failing request for old candles stopped the new ones;
  - a signal that came back after its retraction was not sent again (1 of 25 simulated outages before, 0 of 25 after);
  - holes behind an empty query window were not filled;
  - a failed open left the previous chart without a warning.

## Known and accepted

- If the very first write to an empty event log fails, those first candles are not logged later. Candles and alerts are not affected.
- After a hole that is filled in several steps, the signals API and plugins can receive hundreds of old corrections. The notifier drops them.

## Checks that held

- 480 and 2 900 candles of downtime: no old signal sent.
- Random outages: the final signals equal a single analysis of the complete history.
- No candle was closed before the provider clock allowed it. Forming candles never reached the engine.
- 20 s of thread stress: no error.
- With a token configured, the tested private routes returned 401 without it, and the token did not appear in the logs.

## Not reviewed

Desktop executables, Docker, the iPhone app on a device or simulator, real Telegram delivery, and the 23 h connection rotation on a live venue.
