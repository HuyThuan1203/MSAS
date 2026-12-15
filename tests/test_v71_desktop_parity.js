'use strict';
/* V7.1 G5 (I16): persistent desktop engine session == Node cold analysis at every prefix.
 *
 *   node tests/test_v71_desktop_parity.js                      session = node engine_worker/desktop_session.js
 *   node tests/test_v71_desktop_parity.js --engine msas_engine.exe --report out.json   the QuickJS-NG bytecode build
 *   --quick: the 4 approved datasets (+ revisions) and 2 synthetic sets only (unit-test budget)
 *
 * The session runs as a child process over the real line protocol. For the 4 approved datasets, their
 * revisions and 16 deterministic synthetic sets (+ one 600-candle set) it checks, as canonical JSON:
 *   full view (exact cold result, _state included) at every prefix, forward replay;
 *   ui view rebuilt with the page bridge's own nbRebuild (scripts/build_desktop_windows.py BRIDGE),
 *     forward with append-only deltas, chained batches (count 8) and backward seeks without a base;
 *   live path (open 1 candle, append one at a time) and corrections (rebase from k) against cold of the
 *     revised history, the unchanged prefix before k included; STALE / NOT_NEXT refusals; op cold.
 */
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const {spawn} = require('node:child_process');
const ROOT = path.resolve(__dirname, '..');
const E = require('../static/engine.js'), A = require('../static/advanced_engine.js');
const {load} = require('../scripts/live_causal_check.js');

const arg = (k) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : null; };
const ENGINE = arg('--engine'), REPORT = arg('--report');
const builder = fs.readFileSync(path.join(ROOT, 'scripts/build_desktop_windows.py'), 'utf8');
const nbRebuild = new Function(builder.match(/\/\*nbRebuild\*\/([\s\S]*?)\/\*end nbRebuild\*\//)[1] + '\nreturn nbRebuild;')();

function cold(rows, i) {
  const r = E.analyzePrefix(rows, i), a = A.analyzeAdvancedPrefix(rows, i, r);
  r.advanced = a; r.events = [...r.events, ...a.events].sort((x, y) => x.at - y.at);
  return r;
}
function canon(v) {
  if (Array.isArray(v)) return v.map(canon);
  if (v && typeof v === 'object') { const o = {}; for (const k of Object.keys(v).sort()) o[k] = canon(v[k]); return o; }
  return v;
}
const J = (v) => JSON.stringify(canon(v));
const ui = (r) => { const c = JSON.parse(JSON.stringify(r)); delete c.advanced._state; return J(c); };
const lensOf = (r) => ({'events': r.events.length, 'advanced.events': r.advanced.events.length,
  'advanced.roleChanges': r.advanced.roleChanges.length, 'advanced.fvgs': r.advanced.fvgs.length});

class Session {
  constructor() {
    const cmd = ENGINE ? [ENGINE] : [process.execPath, path.join(ROOT, 'engine_worker/desktop_session.js')];
    this.p = spawn(cmd[0], cmd.slice(1), {stdio: ['pipe', 'pipe', 'inherit']});
    this.buf = ''; this.lines = []; this.waiters = []; this.id = 0; this.bytes = 0;
    this.p.stdout.setEncoding('utf8');
    this.p.stdout.on('data', (d) => {
      this.buf += d; let k;
      while ((k = this.buf.indexOf('\n')) >= 0) { this.lines.push(this.buf.slice(0, k).replace(/\r$/, '')); this.buf = this.buf.slice(k + 1); }
      while (this.lines.length >= 2 && this.waiters.length) { const w = this.waiters.shift(); w([this.lines.shift(), this.lines.shift()]); }
    });
  }
  call(msg) {
    msg = {...msg, id: ++this.id};
    return new Promise((res) => { this.waiters.push(res); this.p.stdin.write(JSON.stringify(msg) + '\n'); })
      .then(([h, p]) => { this.bytes += p.length; const hdr = JSON.parse(h); assert.equal(hdr.id, msg.id, 'reply order'); return [hdr, JSON.parse(p)]; });
  }
  async ok(msg) { const [h, p] = await this.call(msg); assert(h.ok, JSON.stringify(h)); return [h, p]; }
  close() { this.p.stdin.end(); return new Promise((r) => this.p.on('close', r)); }
}

const counts = {datasets: 0, full: 0, ui: 0, seeks: 0, batches: 0, live: 0, corrected: 0, refusals: 0, cold_op: 0};
let sid = 0;

async function replay(S, rows, label) {
  const session = 's' + (++sid), expect = rows.map((_, i) => cold(rows, i));
  await S.ok({op: 'open', session, lineage: label, revision: 1, candles: rows});
  let base = null;
  for (let i = 0; i < rows.length; i++) {
    if (rows.length <= 200 || i % 25 === 0 || i === rows.length - 1) {    // full view: every prefix of the small sets
      const [, full] = await S.ok({op: 'analyze', session, revision: 1, index: i, view: 'full'});
      assert.equal(J(full[0].result), J(expect[i]), `${label} full @${i}`); counts.full++;
    }
    const [, e] = await S.ok({op: 'analyze', session, revision: 1, index: i, base: base && {index: i - 1, lens: lensOf(base)}});
    const r = nbRebuild(e[0], base, rows);
    assert.equal(ui(r), ui(expect[i]), `${label} ui-delta @${i}`); counts.ui++;
    base = r;
  }
  // backward seeks with no base (scrub cursor restarts), deterministic order
  const order = [...Array(rows.length).keys()].sort((a, b) => ((a * 7919) % 101) - ((b * 7919) % 101)).slice(0, 12);
  for (const i of order) {
    const [, e] = await S.ok({op: 'analyze', session, revision: 1, index: i});
    assert.equal(ui(nbRebuild(e[0], null, rows)), ui(expect[i]), `${label} seek @${i}`); counts.seeks++;
  }
  // chained batch of 8 from a mid point
  const m = Math.max(0, Math.floor(rows.length / 3)), [, batch] = await S.ok({op: 'analyze', session, revision: 1, index: m, count: 8});
  let prev = null;
  for (const e of batch) { prev = nbRebuild(e, prev, rows); assert.equal(ui(prev), ui(expect[e.index]), `${label} batch @${e.index}`); counts.batches++; }
  const [hc, pc] = await S.ok({op: 'cold', candles: rows.slice(0, m + 1), end: m});
  assert.equal(J(pc), J(expect[m]), `${label} op cold`); counts.cold_op++;
  await S.ok({op: 'close', session});
  return expect;
}

function revise(rows, k) {
  const r = rows.map((c) => ({...c})), c = r[k], span = Math.max(c.high - c.low, 1e-6);
  if (k % 2) c.high = +(c.high + span).toFixed(6); else { c.low = +(c.low - span).toFixed(6); c.close = c.low + span * 0.1; }
  c.close = Math.min(c.high, Math.max(c.low, c.close)); c.revision = 2;
  return r;
}

async function livePath(S, rows, label, expect) {
  const session = 'L' + (++sid);
  let rev = 1;
  await S.ok({op: 'open', session, lineage: label, revision: rev, candles: rows.slice(0, 1)});
  let base = null;
  for (let i = 0; i < rows.length; i++) {
    if (i > 0) await S.ok({op: 'append', session, revision: ++rev, base: i, candles: [rows[i]]});
    const [, e] = await S.ok({op: 'analyze', session, revision: rev, index: i, base: base && {index: i - 1, lens: lensOf(base)}});
    base = nbRebuild(e[0], base, rows);
    assert.equal(ui(base), ui(expect[i]), `${label} live @${i}`); counts.live++;
  }
  // refusals: late (old revision) work and a non-next append are never applied
  let [h] = await S.call({op: 'analyze', session, revision: rev - 1, index: 0});
  assert.equal(h.code, 'STALE'); counts.refusals++;
  [h] = await S.call({op: 'append', session, revision: rev + 1, base: rows.length + 3, candles: [rows[0]]});
  assert.equal(h.code, 'NOT_NEXT'); counts.refusals++;
  // corrections on the live session: rebase from k (the original history again before each one)
  let current = rows;
  for (let k = 1; k < rows.length; k += 4) {
    const next = revise(rows, k);
    // restore the original first (rebase from the first differing candle of current vs rows)
    let from = 0; while (from < rows.length && current[from] === rows[from]) from++;
    if (from < rows.length) await S.ok({op: 'rebase', session, revision: ++rev, from, candles: rows.slice(from)});
    await S.ok({op: 'rebase', session, revision: ++rev, from: k, candles: next.slice(k)});
    current = next;
    const want = (i) => cold(next, i);
    for (const i of [k - 1, k, Math.min(rows.length - 1, k + 2), rows.length - 1]) {
      const [, e] = await S.ok({op: 'analyze', session, revision: rev, index: i});
      assert.equal(ui(nbRebuild(e[0], null, next)), ui(want(i)), `${label} correction@${k} prefix ${i}`);
      counts.corrected++;
    }
  }
  await S.ok({op: 'close', session});
}

function synth(n, seed) {
  let s = seed >>> 0; const r = () => ((s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 4294967296);
  const out = []; let p = 100;
  for (let j = 0; j < n; j++) {
    const o = p, c = Math.round((o + (r() - 0.5) * 8) * 100) / 100;
    out.push({index: j, time: new Date(Date.UTC(2026, 10, 25) + j * 900000).toISOString().replace('.000Z', 'Z'),
      open: o, close: c, high: Math.round((Math.max(o, c) + r() * 2) * 100) / 100, low: Math.round((Math.min(o, c) - r() * 2) * 100) / 100, volume: null});
    p = c;
  }
  return out;
}

(async () => {
  const t0 = Date.now(), S = new Session();
  const [ping] = await S.ok({op: 'ping'});
  assert.equal(ping.protocol, 'msas-native-session/1');
  const sets = ['BTCUSD_M15_sample.csv', 'XAUUSD_M15_10Hours.csv', 'normalized/BTCUSD_M15_12h_2025-06-18_UTC.json',
    'normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'].map((n) => [n, load(path.join(ROOT, 'samples', n))]);
  const QUICK = process.argv.includes('--quick');      // unit-test budget: approved sets + 2 synthetic
  for (let i = 0; i < (QUICK ? 2 : 16); i++) sets.push(['synthetic-' + i, synth(64, 20261125 + i)]);
  if (!QUICK) sets.push(['synthetic-600', synth(600, 7)]);
  for (const [label, rows] of sets) {
    const expect = await replay(S, rows, label);
    if (!label.startsWith('synthetic-') || label === 'synthetic-0') await livePath(S, rows, label, expect);
    counts.datasets++;
  }
  await S.close();
  const report = {status: 'PASS', engine: ENGINE ? path.basename(ENGINE) : 'node engine_worker/desktop_session.js',
    protocol: ping.protocol, engine_version: ping.engine_version, ...counts, payload_mb: +(S.bytes / 1e6).toFixed(1),
    seconds: +((Date.now() - t0) / 1000).toFixed(1), scope: 'exact canonical JSON parity with Node cold analysis; not trading ground truth'};
  if (REPORT) fs.writeFileSync(REPORT, JSON.stringify(report, null, 2));
  console.log('PASS V7.1 desktop session parity', JSON.stringify(report));
})().catch((e) => { console.error('FAIL', e && e.stack || e); process.exit(1); });
