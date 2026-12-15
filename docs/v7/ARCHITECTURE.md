# MSAS V7 architecture

A modular monolith: one Python process (HTTP + SSE + gateway) plus one
persistent Node worker for the canonical engine. No Kafka, Redis or
microservices. Every V7 feature has a rollback switch.

```
 venue WS (aggTrade, kline k.x / OKX candle confirm)        venue REST (bootstrap, reconcile, repair)
        │                                                         │
  StreamHub (1 connection / endpoint, backoff, heartbeat,         │   Series REST thread (V6 loop, now
  23 h rotation, resubscribe)  market_gateway/streaming.py        │   30 s reconcile + end+settle verify)
        │ on_stream()                                             │
        ▼                                                         ▼
  Series (market_gateway/manager.py) ── one ordered writer per series ──────────────────────────────┐
   path A  latest-value cache ─▶ coalesced candle.partial (≤ 1 / 50 ms)   ── never analysed           │
   path B  final ─▶ OHLC check ─▶ exact next index (gap/reorder held until REST repairs)            │
           ─▶ store.append (csv | shadow | sqlite, durable) ─▶ candle.closed (+ durable cursor)      │
        │                         │                                                                  │
        │ SSE ring + listeners    │ EngineHost queue (never blocks, never drops a final)             │
        ▼                         ▼                                                                  │
  browser / iOS client      engine_worker/worker.js (static/advanced_engine.js + extract_signals.js)  │
  (snapshot + after=id)            │ notification records (seeded history, no bootstrap spam)        │
                                   ▼                                                                  │
                         LiveManager.signal_listeners ─▶ notifications.Notifier ─▶ durable outbox ─▶ Telegram / APNs (fake)
```

## Modules

| Path | Role | Owner lane |
|---|---|---|
| `market_gateway/ws_client.py` | stdlib RFC 6455 client (TLS verified, timeout-safe frames) | G1 |
| `market_gateway/streaming.py` | `StreamHub`: shared connection, routing, supervision | G1 |
| `market_gateway/adapters.py` | REST adapters + V7 `ws_*` hooks (Binance Spot/USD-M, OKX) | G1 |
| `market_gateway/manager.py` | `Series` dual path, `LiveManager` hubs/engine/backend/signals | G1/G3 |
| `market_gateway/db/` | SQLite WAL store, shadow store, event log, checkpoints, outbox | G2 |
| `engine_worker/` | persistent Node engine + supervisor with replay-safe recovery | G3 |
| `app/server.py` | HTTP/SSE, `/api/live/signals`, token auth, backlog 128 | G3 |
| `notifications/` | rules, outbox worker, Telegram transport, pairing, bot commands, APNs fake | G5A |
| `static/settings.js` + studio | settings drawer, layer toggles, status badge, follow-live | G4A |
| `clients/ios/`, `ops/` | SwiftUI app + private service packaging | G4B |
| `plugins/`, `market_gateway/diagnostics.py` | trusted plugin host, metrics | G5B |

## Invariants kept

* Only closed candles reach any engine (browser, desktop, server worker).
* No candle is fabricated; distinct venues are never stitched (fallback = new lineage).
* Partial (forming) data is replaceable and coalesced; finals, corrections and
  signals are never dropped: a slow SSE listener gets `resync`, the engine
  queue is unbounded in memory and replayed after a worker crash.
* Rule engines (`static/engine.js`, `static/advanced_engine.js`) are unchanged
  in V7; the server worker runs the same files.

## Rollback switches

| Switch | Effect |
|---|---|
| `realtime.transport = "rest"` | V6 REST polling only |
| `realtime.engine_worker = "off"` | no server engine / alerts |
| `storage.backend = "csv"` (default) | V6 storage; `shadow`/`sqlite` are opt-in |
| `notifications.enabled = false` (default) | no notifier |
| unset `MSAS_API_TOKEN` | V6 loopback behaviour |

## Threads per streamed series

REST thread (bootstrap, reconcile, repair; may block on network) and stream
thread (`run_stream`: applies finals and forming updates; never does network
I/O). Both mutate state under `Series.lock`, then `store.lock`, in that order.
