# Repository map

| Folder | What is in it |
|---|---|
| `app/` | HTTP server, file importer, news calendar, desktop service |
| `market_gateway/` | Exchange adapters, live series, storage (`db/`) |
| `engine_worker/` | Runs the structure engine on the server (alerts) |
| `notifications/` | Outbox, rules, pairing, one file per channel (Telegram, Gmail, Zalo) |
| `static/` | The page. `engine.js` and `advanced_engine.js` calculate; every other file only displays |
| `plugins/`, `clients/ios/` | Optional extensions, iOS client |
| `scripts/` | Builds, the QA gate and its browser runs. `qa/` oracles and stress, `notify/` alert tools, `perf/` latency, load, soak and provider probes |
| `tests/` | `test_fbN_*` = owner feedback round N, `test_v6/v7/v71_*` = release line, the rest = base rules |
| `fixtures/`, `samples/`, `schemas/`, `audits/` | Pinned test data and contracts |
| `ops/` | Private server deployment and backup |
| `research/` | Studies that are not wired into the app |
| `dist/` | Built offline page (made by `scripts/build_standalone.py`, checked byte for byte in CI) |

## Documents

- `advanced/` rulebooks and source traceability; `quality/` test plans; `live/` market data; `notify/` alerts (owner guide: `notify/SETUP_CHANNELS_VI.md`).
- `v7/` current specifications: `FEEDBACK3_SPEC.md`, `FEEDBACK4_SPEC.md`, `FEEDBACK5_SPEC.md`, `FEEDBACK6_SPEC.md` (the newest rules), architecture, data contract, security, settings.
- `history/` old release records, handovers and root-cause notes. They describe the state of their date.

`static/` and `tests/` stay flat on purpose: file names are public URLs, build lists and CI paths.
