# V7 handoff

## What V7 adds

- Binance prices over WebSocket. A closed candle reaches the chart about 0.2 s after it ends (V6 published it after about 2.6 s). REST still fills, checks and corrects the history.
- A server-side engine for alerts, so no browser has to be open.
- Optional SQLite storage, Telegram alerts, plugins and an API token. All are off by default.
- A settings panel, an honest feed status badge, and an iPhone app (source only).
- Recovery after downtime: missing candles are fetched before the chart opens, and the chart never goes blank because of a gap.

## Run it

```powershell
git switch feat/v7-realtime-ecosystem
start_local_windows.bat          # http://127.0.0.1:8081
```

After an update, close the old server window, start again and press Ctrl+F5 in the browser.

| You see | Meaning |
|---|---|
| LIVE | The newest closed candle is in, and the feed is current |
| GAP and "fetching the missing candles" | The chart is frozen for a few seconds while the server asks again |
| LIVE and "the exchange returned no candles there" | The exchange gave no data for that period. Nothing was made up. Candles on both sides count as neighbours, so check signals close to the gap by hand |
| "Could not open ..." | The chart behind is the previous series and is not updating |

## Test it

```powershell
pip install -r requirements-qa.txt
python -m playwright install chromium
python scripts/qa_gate.py --browser --stress --require-node
python scripts/perf/v7_browser_latency.py --transport ws --minutes 15 --out qa-artifacts/v7
```

## Where to look when reviewing

| Topic | File |
|---|---|
| Live feed, gaps, corrections | `market_gateway/manager.py`, `market_gateway/streaming.py` |
| Alert engine process | `engine_worker/host.py`, `engine_worker/worker.js` |
| Storage and event log | `market_gateway/db/` |
| Alerts | `notifications/outbox.py` |
| Live chart | `static/live_controller.js`, `static/settings.js` |
| Event contract | `docs/v7/DATA_CONTRACT.md`, `schemas/live_event.v7.schema.json` |
| Gap recovery tests | `tests/test_v7_gap_recovery.py`, `tests/test_v7_no_lost_signals.py` |

## Next steps for the owner

1. Review the branch and open a pull request to `main`. Opening it also starts the iOS workflow on a macOS runner.
2. Decide the version number and confirm the XAU40 levels (`RELEASE_STATUS.md`).
3. Telegram: create a bot, follow `TELEGRAM_SETUP.md`, then approve one real test message.
4. iPhone: build on a Mac with `IOS_BUILD_AND_INSTALL.md`.
5. Docker: run `docker compose up --build -d` on a Docker host and check `/api/health`.

## Roll back

Switch back to `main` and restart. The default CSV storage stays readable by V6. For SQLite, see `DEPLOYMENT_AND_ROLLBACK.md` first.
