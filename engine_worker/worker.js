#!/usr/bin/env node
'use strict';
/* MSAS V7 canonical engine worker (G3). One persistent process, many series.
 *
 * Hosts the SAME static/advanced_engine.js stream the browser runs and builds
 * notification records with the SAME scripts/notify/extract_signals.js
 * functions (one signal logic, not two). JSON lines on stdin/stdout:
 *
 *   {"op":"open","key","provider","symbol","tf","lineage","policy"?,"candles":[...]}  -> {"op":"opened",...}
 *        policy = {deltaMin,deltaMax} MSS pullback filter of the server (config realtime.mss_delta_*_pct); absent = engine default.
 *        It is part of every open / rebase, so a restarted worker is re-opened under the same policy, and a rebase under a DIFFERENT
 *        policy is rebuilt from candle 0 (never appended onto a stream computed under the old one).
 *        history is analysed causally; its signals seed the dedupe map but are
 *        NOT emitted (no bootstrap spam)
 *   {"op":"append","key","seq","candle"}     exact next CLOSED candle -> {"op":"appended","records":[new]}
 *   {"op":"correct","key","seq","index","candle"}  revised closed candle -> records with status
 *        update / retract / new for that candle onwards (extract_signals --corrections semantics)
 *   {"op":"rebase","key",...open fields,"candles":[...]}  the whole history changed (late gap fill, candles
 *        closed or revised while the gateway was down) -> records: every difference between the signals
 *        already known and those of the new history (new / update / retract). Nothing is seeded silently.
 *   {"op":"close","key"} | {"op":"ping"}
 *
 * Only closed candles enter. A candle that is not the exact next one is refused
 * (the host reopens the series); nothing is skipped or reordered here.
 */
const readline = require('node:readline');
const A = require('../static/advanced_engine.js');
const X = require('../scripts/notify/extract_signals.js');

const CAT = X.loadCatalog();
const series = new Map();

function out(msg) { process.stdout.write(JSON.stringify(msg) + '\n'); }

const policyOf = (m) => A.normalizePolicy(m.policy);
const samePolicy = (a, b) => a.deltaMin === b.deltaMin && a.deltaMax === b.deltaMax;

function context(m) {
  const rows = []; rows.meta = {dataset_id: m.lineage}; rows.file = m.lineage;
  const ctx = X.analyse(rows, {provider: m.provider, symbol: m.symbol, tf: m.tf}, CAT);
  if (m.lineage_override) ctx.lineage = m.lineage_override;
  ctx.engineVersion = A.ENGINE_VERSION;
  ctx.policy = policyOf(m);
  ctx.candles = [];
  return ctx;
}

// One causal step; mirrors extract_signals.runEngine for candle i exactly.
function step(st, raw) {
  const ctx = st.ctx, i = ctx.candles.length;
  const c = X.prepare([raw], ctx)[0]; c.index = i;
  ctx.candles.push(c);
  const before = st.stream.current() ? st.stream.current().events.length : 0;
  const t0 = process.hrtime.bigint();
  const h = st.stream.append(structuredClone(c));
  const engineMs = Number(process.hrtime.bigint() - t0) / 1e6;
  const adv = h.advanced, ext = adv.external, int = adv.internal;
  const fresh = adv.events.slice(st.seen); st.seen = adv.events.length;
  const freshSet = new Set(fresh);
  const basic = h.events.slice(before).filter((e) => !freshSet.has(e));
  const lev = {MH: X.lv(ext.majorHigh), ML: X.lv(ext.majorLow), internal_high: X.lv(int.internalHigh), internal_low: X.lv(int.internalLow)};
  const trend = {main: ext.trend, internal: int.trend};
  const found = [];
  for (const ev of fresh) if (X.KINDS[ev.kind]) found.push({i, ev, lev, trend, flip: false});
  if ((st.prevMain === 'up' || st.prevMain === 'down') && (ext.trend === 'up' || ext.trend === 'down') &&
      ext.trend !== st.prevMain && !fresh.some((e) => e.kind === 'major_reversal')) {
    const t = basic.filter((e) => e.kind === 'trend' && e.at === i).pop();
    found.push({i, ev: {id: `flip:${i}`, at: i, kind: 'main_trend_flip', title: t ? t.title : null, detail: t ? t.detail : null,
      data: {direction: ext.trend}}, lev, trend, flip: true});
  }
  st.prevMain = ext.trend;
  return {found, engineMs, state: {main: ext.trend, internal: int.trend, ...lev}};
}

function build(m) {
  const st = {ctx: context(m), stream: A.createStream(policyOf(m)), seen: 0, prevMain: 'unknown', active: new Map(), meta: m};
  let last = null;
  for (const raw of m.candles || []) {
    last = step(st, raw);
    for (const f of last.found) { const r = X.buildRecord(f, st.ctx, 'new'); st.active.set(r.dedupe_key, {rec: r, mat: X.material(r), f}); }
  }
  st.state = last ? last.state : null;
  return st;
}

function append(st, c) {
  const r = step(st, c), records = [];
  for (const f of r.found) {
    const rec = X.buildRecord(f, st.ctx, 'new');
    if (st.active.has(rec.dedupe_key)) continue;                   // replayed candle: already sent
    st.active.set(rec.dedupe_key, {rec, mat: X.material(rec), f}); records.push(rec);
  }
  st.state = r.state;
  return {r, records};
}

// Replace the series state by `next` and return the signal differences from candle open_ms `fromMs` on.
// Candles are matched by open_ms: a late gap fill shifts every index after it.
function diff(st, next, fromMs) {
  const at = new Map(next.ctx.candles.map((c, i) => [c.open_ms, i]));
  const openOf = (v, ctx) => ctx.candles[v.f.i].open_ms;
  const cur = new Map();
  for (const [k, v] of next.active) if (openOf(v, next.ctx) >= fromMs) cur.set(k, v);
  const records = [];
  for (const [k, old] of [...st.active]) {
    const open = openOf(old, st.ctx);
    const n = open < fromMs ? next.active.get(k) : cur.get(k);
    if (open < fromMs) { if (n) old.f = {...old.f, i: n.f.i}; continue; }
    if (!n) {
      st.active.delete(k);
      if (!at.has(open)) continue;                                  // candle left the window (retention): not a retraction
      records.push(X.buildRecord({...old.f, i: at.get(open)}, next.ctx, 'retract', {supersedes: old.rec.id, oldCandle: old.rec}));
    } else if (n.mat !== old.mat) {
      const u = X.buildRecord(n.f, next.ctx, 'update', {supersedes: old.rec.id});
      records.push(u); st.active.set(k, {rec: u, mat: n.mat, f: n.f});
    } else old.f = n.f;
  }
  for (const [k, n] of cur) if (!st.active.has(k)) { records.push(n.rec); st.active.set(k, n); }
  st.ctx = next.ctx; st.stream = next.stream; st.seen = next.seen; st.prevMain = next.prevMain; st.state = next.state;
  return records;
}

function handle(m) {
  if (m.op === 'ping') return out({op: 'pong', series: series.size});
  if (m.op === 'close') { series.delete(m.key); return out({op: 'closed', key: m.key}); }
  if (m.op === 'open') {
    const t0 = process.hrtime.bigint(), st = build(m);
    series.set(m.key, st);
    return out({op: 'opened', key: m.key, count: st.ctx.candles.length, seeded: st.active.size, state: st.state,
      engine_version: A.ENGINE_VERSION, policy: policyOf(m), ms: Number(process.hrtime.bigint() - t0) / 1e6});
  }
  const st = series.get(m.key);
  if (!st) return out({op: 'error', key: m.key, seq: m.seq, code: 'NOT_OPEN'});
  if (m.op === 'rebase') {
    const t0 = process.hrtime.bigint(), known = st.ctx.candles, same = ['open_ms', 'open', 'high', 'low', 'close', 'volume', 'revision'];
    let records = [];
    // Usual restart: the known candles are a prefix of the new history. Then only the rest has to be analysed.
    if (samePolicy(policyOf(st.meta), policyOf(m)) && known.length <= m.candles.length && known.every((c, i) => same.every((f) => c[f] === m.candles[i][f]))) {
      for (const c of m.candles.slice(known.length)) records = records.concat(append(st, c).records);
    } else records = diff(st, build(m), -Infinity);
    st.meta = m;
    return out({op: 'rebased', key: m.key, seq: m.seq, count: st.ctx.candles.length, records, state: st.state, ms: Number(process.hrtime.bigint() - t0) / 1e6});
  }
  if (m.op === 'append') {
    const c = m.candle, prev = st.ctx.candles.at(-1);
    if (!c || (prev && !(c.open_ms > prev.open_ms)) || (Number.isInteger(c.index) && c.index !== st.ctx.candles.length))
      return out({op: 'error', key: m.key, seq: m.seq, code: 'NOT_NEXT', expected: st.ctx.candles.length});
    const {r, records} = append(st, c);
    return out({op: 'appended', key: m.key, seq: m.seq, index: st.ctx.candles.length - 1, records, state: r.state, engine_ms: r.engineMs});
  }
  if (m.op === 'correct') {
    // By open_ms, not by index: the index may have moved since the correction was queued.
    const idx = m.candle && Number.isFinite(m.candle.open_ms) ? st.ctx.candles.findIndex((c) => c.open_ms === m.candle.open_ms) : m.index;
    if (!(idx >= 0 && idx < st.ctx.candles.length)) return out({op: 'error', key: m.key, seq: m.seq, code: 'BAD_INDEX'});
    if ((m.candle.revision || 1) < (st.ctx.candles[idx].revision || 1))        // a rebase already brought a newer revision
      return out({op: 'corrected', key: m.key, seq: m.seq, index: idx, records: [], state: st.state, ms: 0, stale: true});
    const rows = st.ctx.candles.map((c) => ({open_ms: c.open_ms, open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume, revision: c.revision}));
    rows[idx] = {...rows[idx], ...m.candle};
    const t0 = process.hrtime.bigint();
    const records = diff(st, build({...st.meta, candles: rows}), rows[idx].open_ms);
    return out({op: 'corrected', key: m.key, seq: m.seq, index: idx, records, state: st.state, ms: Number(process.hrtime.bigint() - t0) / 1e6});
  }
  return out({op: 'error', key: m.key, seq: m.seq, code: 'UNKNOWN_OP'});
}

const rl = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
rl.on('line', (line) => {
  if (!line.trim()) return;
  let m;
  try { m = JSON.parse(line); } catch (e) { return out({op: 'error', code: 'BAD_JSON'}); }
  try { handle(m); } catch (e) {
    const msg = String(e && e.message || e).slice(0, 300);
    out({op: 'error', key: m.key, seq: m.seq, code: /^Structure policy/.test(msg) ? 'BAD_POLICY' : 'EXCEPTION', message: msg});
  }
});
rl.on('close', () => process.exit(0));
out({op: 'ready', engine_version: A.ENGINE_VERSION, pid: process.pid});
