'use strict';
/* MSAS desktop native engine session (G5, I16). One persistent process, many sessions.
 *
 * Runs the SAME static/engine.js + static/advanced_engine.js (incremental stream API,
 * no rule change, no port). The desktop build compiles this file together with the two
 * engines to QuickJS-NG bytecode (msas_engine.exe); tests and benchmarks run the same file
 * under Node. The page never runs the engine and never sends a full prefix per analysis.
 *
 * Framing: one request per stdin line (JSON). Every request gets exactly TWO stdout lines:
 *   header  {"id","ok","op","session","revision","count","code"?,"ms","ser_ms"}
 *   payload JSON value or null (the supervisor forwards it without re-parsing)
 *
 * Ops (session state: closed candles + up to two stream cursors: lead and scrub)
 *   ping                                          -> protocol, engine version
 *   open    {session,lineage,revision,candles,policy?}  reset the session (new dataset / source / replay). `policy` {deltaMin,deltaMax}
 *           is the MSS pullback filter (Feedback 3); it is validated (BAD_POLICY) and fixed for the life of the session revision chain:
 *           append / rebase keep it, a different policy needs a new `open`. Absent = the engine default.
 *   append  {session,revision,base,candles}       closed candles at index `base` == count (exact next)
 *   rebase  {session,revision,from,candles}       history from index `from` replaced (correction, gap fill)
 *   analyze {session,revision,index,count?,view?,base?,policy?}  results for prefixes index..index+count-1; a `policy` that differs from
 *           the session policy is refused (STALE): a result computed under another policy is never returned
 *           view "full": exactly the cold analysis (parity); view "ui" (default): without
 *           advanced._state, candles and path (the page re-attaches candles and path=confirmed) and,
 *           given base {index,lens}, the append-only arrays as tails from the base lengths.
 *   cold    {candles,end,policy?}                 the original full-prefix calculate() (reference)
 *   close   {session} | stats
 * A request whose revision is not the session revision is refused (STALE): late work is never applied.
 * Only closed candles enter; the forming candle never reaches this process.
 */
const PROTOCOL = 'msas-native-session/1';
const MAX_CANDLES = 25000;
const MAX_SESSIONS = 16;
const MAX_COUNT = 16;
// Append-only arrays of an analysis (events are pushed once and never mutated; parity tests
// check the reconstruction against cold analysis at every prefix).
const DELTA = [['events'], ['advanced', 'events'], ['advanced', 'roleChanges'], ['advanced', 'fvgs']];
const NODE = typeof require === 'function' && typeof module === 'object';
const E = NODE ? require('../static/engine.js') : globalThis.MarketStructureEngine;
const A = NODE ? require('../static/advanced_engine.js') : globalThis.AdvancedStructureEngine;
const sessions = new Map();
const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

function cold(candles, end, policy) {
  const result = E.analyzePrefix(candles, end);
  const advanced = A.analyzeAdvancedPrefix(candles, end, result, policy);
  result.advanced = advanced;
  result.events = [...result.events, ...advanced.events].sort((a, b) => a.at - b.at);
  return result;
}

function fail(code, message) { const e = Error(message || code); e.code = code; return e; }

function checkCandles(list) {
  if (!Array.isArray(list)) throw fail('BAD_REQUEST', 'candles must be an array');
  for (const c of list)
    if (!c || typeof c !== 'object' || !['open', 'high', 'low', 'close'].every((k) => typeof c[k] === 'number' && Number.isFinite(c[k])))
      throw fail('BAD_CANDLE', 'closed candle with finite OHLC required');
  return list;
}

function cursor(policy) { return {stream: A.createStream(policy), pos: -1, head: null}; }

// The engine's own validation (0 <= deltaMin < deltaMax <= 2, numbers only); a bad policy is a refused request, never a crash.
function policyOf(p) {
  try { return A.normalizePolicy(p); } catch (e) { throw fail('BAD_POLICY', String(e && e.message || e)); }
}
const samePolicy = (a, b) => a.deltaMin === b.deltaMin && a.deltaMax === b.deltaMax;

function session(m) {
  const s = sessions.get(m.session);
  if (!s) throw fail('NOT_OPEN');
  return s;
}

function bump(s, m) {
  if (!Number.isInteger(m.revision) || m.revision <= s.revision) throw fail('STALE', 'revision must increase');
  s.revision = m.revision;
}

// Prefix analysis at `i` from the incremental stream. The lead cursor only moves forward (live
// head, forward replay); a seek before both cursors restarts the scrub cursor from candle 0.
function seek(s, i) {
  let c = s.lead.pos <= i ? s.lead : s.scrub.pos <= i ? s.scrub : null;
  if (!c) { s.scrub = cursor(s.policy); c = s.scrub; s.rewinds++; }
  while (c.pos < i) { c.pos++; c.head = c.stream.append(s.candles[c.pos]); s.appended++; }
  return c.head;
}

function at(obj, path) { let v = obj; for (const k of path) v = v && v[k]; return v; }

// UI view, serialized straight to JSON text. Shallow copies only: the head is a borrowed view
// of the stream state and is never modified here.
function uiJSON(head, base) {
  const view = {...head}, delta = {};
  view.advanced = {...head.advanced};
  delete view.candles; delete view.path; delete view.advanced._state;
  if (base && base.lens) for (const path of DELTA) {
    const key = path.join('.'), n = base.lens[key], arr = at(head, path);
    if (Number.isInteger(n) && n >= 0 && Array.isArray(arr) && n <= arr.length) {
      (path.length === 1 ? view : view.advanced)[path[path.length - 1]] = arr.slice(n);
      delta[key] = n;
    }
  }
  return [JSON.stringify(view), delta];
}

function lens(head) {
  const out = {};
  for (const path of DELTA) { const a = at(head, path); out[path.join('.')] = Array.isArray(a) ? a.length : 0; }
  return out;
}

function handle(m) {
  const t0 = now();
  const hdr = {id: m.id, ok: true, op: m.op, session: m.session};
  let payload = 'null';
  if (m.op === 'ping') {
    hdr.protocol = PROTOCOL; hdr.engine_version = A.ENGINE_VERSION; hdr.sessions = sessions.size;
  } else if (m.op === 'stats') {
    let candles = 0; const list = [];
    for (const [id, s] of sessions) { candles += s.candles.length; list.push({session: id, count: s.candles.length, revision: s.revision, rewinds: s.rewinds, appended: s.appended}); }
    hdr.sessions = sessions.size; hdr.candles = candles; payload = JSON.stringify(list);
  } else if (m.op === 'open') {
    if (typeof m.session !== 'string' || !m.session) throw fail('BAD_REQUEST', 'session required');
    if (!Number.isInteger(m.revision)) throw fail('BAD_REQUEST', 'revision required');
    const candles = checkCandles(m.candles), policy = policyOf(m.policy);
    if (candles.length > MAX_CANDLES) throw fail('TOO_LARGE');
    sessions.delete(m.session);
    while (sessions.size >= MAX_SESSIONS) sessions.delete(sessions.keys().next().value);   // oldest first
    sessions.set(m.session, {lineage: m.lineage || '', revision: m.revision, candles: candles.slice(), policy,
      lead: cursor(policy), scrub: cursor(policy), rewinds: 0, appended: 0});
  } else if (m.op === 'append') {
    const s = session(m), add = checkCandles(m.candles);
    if (m.base !== s.candles.length) throw fail('NOT_NEXT', 'expected base ' + s.candles.length);
    if (s.candles.length + add.length > MAX_CANDLES) throw fail('TOO_LARGE');
    bump(s, m);
    for (const c of add) s.candles.push(c);
  } else if (m.op === 'rebase') {
    const s = session(m), add = checkCandles(m.candles);
    if (!Number.isInteger(m.from) || m.from < 0 || m.from > s.candles.length) throw fail('BAD_INDEX');
    if (m.from + add.length > MAX_CANDLES) throw fail('TOO_LARGE');
    bump(s, m);
    s.candles.length = m.from;
    for (const c of add) s.candles.push(c);
    if (s.lead.pos >= m.from) s.lead = cursor(s.policy);     // derived state at or after `from` is invalid
    if (s.scrub.pos >= m.from) s.scrub = cursor(s.policy);
  } else if (m.op === 'analyze') {
    const s = session(m);
    if (m.revision !== s.revision) throw fail('STALE');
    if (m.policy !== undefined && !samePolicy(policyOf(m.policy), s.policy)) throw fail('STALE', 'structure policy changed');
    const count = Math.max(1, Math.min(MAX_COUNT, Number.isInteger(m.count) ? m.count : 1));
    if (!Number.isInteger(m.index) || m.index < 0 || m.index >= s.candles.length) throw fail('BAD_INDEX');
    const full = m.view === 'full', parts = [];
    let base = m.base && Number.isInteger(m.base.index) && m.base.index < m.index ? m.base : null, ser = 0;
    for (let i = m.index; i < Math.min(s.candles.length, m.index + count); i++) {
      const head = seek(s, i), t1 = now();
      if (full) parts.push('{"index":' + i + ',"result":' + JSON.stringify(head) + '}');
      else {
        const [text, delta] = uiJSON(head, base);
        parts.push('{"index":' + i + ',"base":' + (base ? base.index : -1) + ',"delta":' + JSON.stringify(delta) +
          ',"lens":' + JSON.stringify(lens(head)) + ',"result":' + text + '}');
        base = {index: i, lens: lens(head)};
      }
      ser += now() - t1;
    }
    payload = '[' + parts.join(',') + ']';
    hdr.revision = s.revision; hdr.ser_ms = +ser.toFixed(3);
  } else if (m.op === 'cold') {
    const candles = checkCandles(m.candles);
    if (!Number.isInteger(m.end) || m.end !== candles.length - 1 || m.end < 0 || candles.length > MAX_CANDLES) throw fail('BAD_INDEX');
    payload = JSON.stringify(cold(candles, m.end, policyOf(m.policy)));
  } else if (m.op === 'close') {
    sessions.delete(m.session);
  } else throw fail('UNKNOWN_OP');
  const s = sessions.get(m.session);
  if (s) { hdr.revision = s.revision; hdr.count = s.candles.length; hdr.policy = s.policy; }
  hdr.ms = +(now() - t0).toFixed(3);
  return [JSON.stringify(hdr), payload];
}

function processLine(line) {
  let m = null;
  try {
    m = JSON.parse(line);
    if (!m || typeof m !== 'object') throw fail('BAD_JSON');
    return handle(m);
  } catch (e) {
    const id = m && typeof m === 'object' ? m.id : null;
    return [JSON.stringify({id, ok: false, op: m && m.op, session: m && m.session, code: e.code || 'EXCEPTION',
      error: String(e && e.message || e).slice(0, 300)}), 'null'];
  }
}
globalThis.MSASNativeSession = {processLine, PROTOCOL, DELTA, cold};

// Node runtime (tests, benchmarks, reference). The QuickJS build appends its own std I/O tail.
if (NODE) module.exports = globalThis.MSASNativeSession;
if (NODE && require.main === module) {
  const rl = require('node:readline').createInterface({input: process.stdin, crlfDelay: Infinity});
  rl.on('line', (line) => {
    if (!line.trim()) return;
    const [h, p] = processLine(line);
    process.stdout.write(h + '\n' + p + '\n');
  });
  rl.on('close', () => process.exit(0));
}
