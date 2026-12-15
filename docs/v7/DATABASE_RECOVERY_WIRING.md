# V7.1 durable recovery wiring (lane G4 handoff)

Status: the database layer, the host acknowledgement hook and the tests are in the G4 branch. The
gateway (`market_gateway/manager.py`) is owned by another lane, so its wiring is delivered here as a
patch. It was applied to a scratch copy of the G4 tree and checked: `tests/test_v71_db_gateway_recovery.py`
(3 tests) went from 3 FAIL on the base commit to 3 PASS, and the whole suite stayed green. The tests skip
until `LiveManager.DERIVED_REPLAY = True` exists (the patch sets it); run them anyway with `MSAS_G4_FORCE=1`.

## What the patch does

1. `LiveManager.derived = Derived(db)` on the `sqlite` / `shadow` backends (None on `csv`: no change at all).
2. Candle events: `Series._emit` commits the event, and, when no engine is running, the processed offset in
   one transaction (`Derived.commit`). With the engine on, the offset moves when the engine acknowledged the
   revision (`EngineHost(on_ack=...)`, new in G4), never earlier.
3. Engine signal records (new / update / retract) are written to `event_log` as internal `derived.signal`
   events (`signal_event`, id = the record id) BEFORE listeners see them. No delivery happens there.
4. Restart (`Series._catch_up_derived`): the engine is opened with the state it had COMMITTED
   (`replay_plan()['base']`, revisions up to `processed_seq`), then rebased onto the stored candles, so a
   correction stored just before a crash is diffed against what was already published and its retraction is
   emitted (I11). Every pending revision, superseded ones included, is logged whether or not the event log has
   any row (I12). The old "missing event ids" repair stays as a second, anti-entropy pass.
5. First run of a series: `attach(key, 'baseline')`, history is context exactly as before.

## Patch (`git apply` on the G4 branch; line endings: LF in the index)

```diff
--- a/market_gateway/manager.py
+++ b/market_gateway/manager.py
@@ -147,6 +147,14 @@
         self.bootstrapped = False
         self.status, self.detail = 'connecting', reason or ''
 
+    @property
+    def skey(self):
+        """Storage key of the derived ledger (None when the backend is csv)."""
+        if self.mgr.derived is None:
+            return None
+        st = self.store
+        return getattr(st, 'series_key', None) or getattr(getattr(st, 'sql', None), 'series_key', None)
+
     def source(self) -> dict:
         return {'provider': self.provider.id, 'venue': self.provider.venue, 'feed': self.feed, 'symbol': self.symbol,
                 'timeframe': self.tf, 'price_basis': self.basis,
@@ -174,10 +182,16 @@
                 return ev
             if self.mgr.event_log is not None and typ in ('candle.closed', 'candle.corrected'):
                 try:   # durable cursor (DATA_CONTRACT 2/5); idempotent on event_id
-                    ev['cursor'] = self.mgr.event_log.append([{'event_id': ev['event_id'], 'series_key': self.series_key,
-                                                               'type': typ, 'payload': ev}])[0]
+                    entry = [{'event_id': ev['event_id'], 'series_key': self.series_key, 'type': typ, 'payload': ev}]
+                    d, key = self.mgr.derived, self.skey
+                    if d is not None and key:
+                        seq = d.seq_of(key, ev['candle']['open_ms'], ev['candle']['revision'])
+                        # with the engine on, the offset moves when the engine acknowledged this revision (on_ack)
+                        ev['cursor'] = d.commit(key, entry, [], [seq] if seq and self.mgr.engine is None else [])[0]
+                    else:
+                        ev['cursor'] = self.mgr.event_log.append(entry)[0]
                 except OSError:
-                    pass          # the candle itself is already durable; cursor stays null
+                    pass          # the candle is durable and still pending in the ledger: replayed at the next start
             if self.mgr.plugin_host is not None:
                 self.mgr.plugin_host.on_event(ev)   # non-blocking; each plugin receives its own copy
             if not live:
@@ -198,15 +212,19 @@
 
     def _feed_engine(self, typ: str, ev: dict) -> None:   # lock held; enqueue only, never blocks
         eng = self.mgr.engine
+        d, key = self.mgr.derived, self.skey
+        seq = d.seq_of(key, ev['candle']['open_ms'], ev['candle']['revision']) if d is not None and key else None
         if typ == 'candle.closed':
-            eng.submit_append(self.id, ev['candle'])
+            eng.submit_append(self.id, ev['candle'], seq=seq)
         else:
-            eng.submit_correct(self.id, ev['candle']['index'], ev['candle'])
+            eng.submit_correct(self.id, ev['candle']['index'], ev['candle'], seq=seq)
 
     def _catch_up(self, prior: list[dict]) -> None:   # lock held, after a bootstrap
         """Candles that closed or were revised while nothing was running are finals like any other: log them and
         let the engine report their signals (the notifier's age limit drops old alerts). `prior` is what the store
         held before this bootstrap; empty on a first run, where history is only seeded."""
+        if self.mgr.derived is not None and self.skey:
+            return self._catch_up_derived()
         # Older history fetched now (a larger history_limit) is context, not news: it is seeded too.
         seed = ([r for r in self.candles if r['open_ms'] < prior[0]['open_ms']] + prior[:-REPLAY_CANDLES]
                 if prior else self.candles)
@@ -230,14 +248,51 @@
                                    'corrected' if fixed else 'final_settled', live=False, batch=batch)
         self._flush(batch)
 
-    def _flush(self, batch: list[dict]) -> None:
+    def _catch_up_derived(self) -> None:   # lock held
+        """Recovery from the committed offset (G4): the engine is rebuilt in the state it had COMMITTED
+        (revisions up to processed_seq), then rebased onto the stored candles, so every difference since
+        (new, update, retract) is emitted, including a correction that was stored just before a crash. Every
+        pending revision, superseded ones included, is logged, whether or not the event log has any row."""
+        d, key, eng = self.mgr.derived, self.skey, self.mgr.engine
+        if not d.attached(key):                       # first run of this series: stored history is context
+            d.attach(key, 'baseline')
+            if eng is not None:
+                eng.submit_open(self.id, self.engine_meta(), list(self.candles))
+            return
+        plan = d.replay_plan(key)
+        head = d.head_seq(key)
+        if eng is not None:
+            eng.submit_open(self.id, self.engine_meta(), plan['base'])
+            eng.submit_rebase(self.id, self.engine_meta(), list(self.candles), seq=head)
+        at = {r['open_ms']: i for i, r in enumerate(self.candles)}
+        todo = [p for p in plan['pending'] if p['open_ms'] in at]
+        log, first = self.mgr.event_log, None
+        if log is not None:                                  # anti-entropy: a logged-then-lost event is re-logged too
+            first = log.first_open_ms(self.series_key)
+        if first is not None:
+            have = {self._event_id(p) for p in todo}
+            ids = {self._event_id(r): r for r in self.candles if r['open_ms'] >= first}
+            todo += [ids[x] for x in sorted(log.missing(ids) - have, key=lambda x: ids[x]['open_ms'])]
+        batch: list[dict] = []
+        for p in todo:
+            fixed = p.get('revision', 1) > 1
+            self._candle_event('candle.corrected' if fixed else 'candle.closed', p, at[p['open_ms']], True,
+                               'corrected' if fixed else 'final_settled', live=False, batch=batch)
+        self._flush(batch, handled=None if eng is not None else [p['seq'] for p in plan['pending']])
+
+    def _flush(self, batch: list[dict], handled=None) -> None:
         log = self.mgr.event_log
         for at in range(0, len(batch), 500):              # one transaction per 500, not one per candle
             part = batch[at:at + 500]
             if log is not None:
                 try:
-                    cursors = log.append([{'event_id': e['event_id'], 'series_key': self.series_key, 'type': e['type'],
-                                           'payload': e} for e in part])
+                    entries = [{'event_id': e['event_id'], 'series_key': self.series_key, 'type': e['type'],
+                                'payload': e} for e in part]
+                    if handled is not None and self.skey:
+                        last = at + 500 >= len(batch)
+                        cursors = self.mgr.derived.commit(self.skey, entries, [], handled if last else [])
+                    else:
+                        cursors = log.append(entries)
                     for e, c in zip(part, cursors):
                         e['cursor'] = c
                 except OSError:
@@ -928,6 +983,8 @@
 
 
 class LiveManager:
+    DERIVED_REPLAY = True      # G4: restart recovery from durable offsets (tests check this flag)
+
     def __init__(self, cfg: dict, fetch=None, start_threads: bool = True, hub_factory=None):
         self.cfg = cfg
         self.hub_factory = hub_factory   # tests inject a fake hub; None -> real StreamHub when threads run
@@ -941,11 +998,12 @@
         self.root = C.data_dir(cfg)
         ensure_layout(self.root)
         self.backend = str(self.st.get('backend', 'csv'))
-        self.db = self.event_log = None
+        self.db = self.event_log = self.derived = None
         if self.backend != 'csv':
-            from .db import EventLog, open_db
+            from .db import Derived, EventLog, open_db
             self.db = open_db(self.root / str(self.st.get('db_file', 'msas.sqlite3')))
             self.event_log = EventLog(self.db)
+            self.derived = Derived(self.db)
         self.fetch = fetch
         self.start_threads = start_threads
         self.series: dict[str, Series] = {}
@@ -1075,7 +1133,9 @@
                 if not find_node():
                     print('engine worker off: node not found', flush=True)
                     return
-                host = EngineHost(on_records=self._on_records, history=self._engine_history).start()
+                host = EngineHost(on_records=self._on_records, history=self._engine_history, on_ack=self._on_ack).start()
+            if getattr(host, 'on_ack', 1) is None:
+                host.on_ack = self._on_ack
             self.engine = host
         except Exception as exc:
             print('engine worker failed to start:', exc, flush=True)
@@ -1087,7 +1147,24 @@
         with s.lock:
             return s.engine_meta(), list(s.candles)
 
+    def _on_ack(self, key: str, msg: dict, reply: dict) -> None:
+        """The engine answered the request that covers ledger revisions up to msg['_seq']: they are done."""
+        s = self.series.get(key)
+        skey = s.skey if s is not None else None
+        if not skey or reply.get('op') == 'error':
+            return
+        done = [p['seq'] for p in self.derived.pending(skey) if p['seq'] <= msg['_seq']]
+        if done:
+            self.derived.commit(skey, [], [], done)
+
     def _on_records(self, key: str, records: list, reply: dict) -> None:
+        s = self.series.get(key)
+        if self.derived is not None and s is not None and s.skey and records:
+            from .db import signal_event
+            try:      # durable derived events (internal; no delivery here) BEFORE listeners or the offset move
+                self.derived.commit(s.skey, [signal_event(s.series_key, r) for r in records], [], [])
+            except OSError:
+                pass
         now = time.time_ns() // 1_000_000
         if reply.get('op') == 'rebased':
             # Catch-up after downtime or a gap fill: alerts are for recent candles. Corrections always pass.
```

## Checkpoints (I13): measured, not wired

`Checkpoints.save/restore/tail` are complete and tested with the real engine. Wiring them needs worker ops
(`engine_worker/worker.js`: `checkpoint` returning `stream.snapshot()` and `open` accepting `checkpoint`),
which this lane does not own. It is NOT recommended yet: on this host a cold replay of 50 000 candles takes
about 0.34 s in the worker while a validated resume takes about 2.1 s and stores an 88 MB state
(see `docs/v7/DATABASE_ERD.md` section 6). The recovery path therefore stays a bounded cold replay of the
stored window (`history_limit`) with the checkpoint API ready if the engine ever becomes slower.
