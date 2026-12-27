# MSAS 1.0.0: Feedback 4 trace and release status

Source: owner deck "Feedback App UI và tính năng" (8 slides). Contract: `FEEDBACK4_SPEC.md` (requirement ids below). The
market-structure engines (`static/engine.js`, `static/advanced_engine.js`) are unchanged. 1.0.0 is the first complete release; it
follows the internal candidates numbered up to 7.2.0-rc.1. Windows installs over an older candidate in place (`ignoreversion`).

## Requirement trace

| Slides | Ids | What the user gets | Code | Evidence |
|---|---|---|---|---|
| 2 | A1-A4 | The magnet holds both anchors the same way, shows the target before the click, stores the exact OHLC value | `drawing_core.js`, `drawings.js` | `test_fb4_drawing_core.js`, `test_fb4_drawings_browser.py` |
| 3 | A5-A6 | Shift gives an exactly horizontal or vertical line | same | same |
| 4 | A7-A13 | Text, named presets, colours, line styles, Fibonacci levels, floating toolbar, settings dialog, undo / redo; old drawings load unchanged | same | same |
| 5-6 | B1-B11, B5b | One or two charts, draggable divider, own instrument and timeframe, four sync switches, higher timeframes from closed candles, state kept across a reload | `layout.js`, `resample.js`, `studio.js` (`pane`) | `test_fb4_layout_protocol.js`, `test_fb4_resample.js`, `test_fb4_layout_browser.py` |
| 7 | C1-C9, C5b, C5c | USD high-impact markers at the exact time, also in the future; explanation EN / VI; countdown | `news_calendar.py`, `news.js`, `news_catalog.js` | `test_fb4_news_core.js`, `test_fb4_news_server.py`, `test_fb4_news_browser.py`, `test_fb4_future_browser.py` |
| owner message | D1-D5 | Speed, see below | `studio.js` (`createReplay`, playback loop), `server.py`, `importer.py` | `test_fb4_replay_parity.js`, `test_fb4_perf_browser.py`, `test_fb4_http_cache.py`, `test_fb4_dataset_cache.py` |
| 8 | E1-E6 | Separate S/R study with its own PDF (kept outside this repository); not wired into the app | `research/sr_model/` | `test_fb4_sr_model.py` |

`tests/test_fb4_acceptance.py` was written from the specification by a reviewer who did not write the features.

## Speed

Measured with `python scripts/qa/fb4_perf.py --against <7.2.0-rc.1 checkout>` on one machine: both versions served at the same time and
measured in turn, median of 3 rounds. Milliseconds of script work per event (p50), before -> after. The machine was busy with other
work, so read the ratios rather than the absolute values.

| | 500 candles | 1,000 | 5,000 | 5,000, two charts |
|---|---|---|---|---|
| Step forward | 9.1 -> 1.6 | 6.7 -> 1.6 | 48 -> 4.3 | 2.1 |
| Far seek | 9.4 -> 4.4 | 6.9 -> 3.8 | 19 -> 5.0 | 4.4 |
| Pointer move | 5.4 -> 0.5 | 3.1 -> 0.4 | 4.3 -> 0.4 | 1.2 |
| Zoom | 2.2 -> 2.2 | 1.3 -> 1.6 | 2.7 -> 1.3 | 1.2 |
| Pan | 0.2 -> 0.4 | 0.2 -> 0.3 | 0.3 -> 0.3 | 1.3 |
| Live candle | 4.0 -> 1.3 | 2.4 -> 0.7 | 6.3 -> 2.3 | 1.5 |

* Playback at 1x: 233 -> 70 ms of main-thread time per second; at 8x: 289 -> 187.
* Reopening a 20,000-candle dataset on the server: about 290 -> 5 ms. Importing (reading and normalising): 1.7 times faster.
* First page load: 478 -> 226 KB.
* Not better: zoom and pan (already fast); the first open of a dataset does more work (3,000 candles: 44 -> 111 ms, in idle time) so that later
  seeks are cheap; memory at 5,000 candles is 18 MB instead of 9.

## Limits

* Forex Factory's public file covers the current week only and holds no published results. Past weeks are available from the
  first day the app was running with real-time data on. The explanation shows forecast and previous value only.
* A weekend break is taken over into the future space only when the loaded series contains one; holidays are not known.
* The single-file offline build has no news and does not keep imported files across a reload.
* A higher timeframe is offered only when the candles sit on their own clock grid; incomplete buckets are not shown.
* The S/R study shows no usable trading edge on the data tested. It is reported as measured.
* Not tested by a person on a real Mac, and the packaged desktop windows (WebView2 / WKWebView) are not covered by the browser suites.
  Installers are unsigned. Provider, soak, restore and iOS gaps in `RELEASE_STATUS_7_1.md` are unchanged.

## Kept on purpose, for the owner to decide

1. A click on a candle moves the replay cursor there.
2. "Go to Latest" in a replay returns to the cursor, not to the last candle of the file.
3. An imported dataset opens at its first candle.
4. The drawing toolbar is off until it is switched on (Layers or Settings).
