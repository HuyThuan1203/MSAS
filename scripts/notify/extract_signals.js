#!/usr/bin/env node
'use strict';
/* Reference notification generator (no sender, no network, no new deps).
 *
 *   node scripts/notify/extract_signals.js <candles.json|a.csv[,b.csv]> \
 *        --provider binance --symbol BTCUSDT --tf M15 --out outbox.jsonl \
 *        [--corrections corrections.json] [--window 80] [--engine-only]
 *
 * Runs advanced_engine.createStream causally, one CLOSED candle at a time, and
 * writes one JSON record per line (docs/notify/notification.schema.json; image=null).
 * A sidecar <out>.timeline.json (candles + per-candle levels + FVGs) feeds render_snapshot.py.
 * Corrections: JSON array [{index|time, candle:{open,high,low,close,volume,revision}}]. The series
 * is replayed with the corrected candle; per dedupe_key the diff vs. the previous run is emitted
 * as status update / retract / new. Deterministic: no clock, no randomness.
 */
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto');
const A = require('../../static/advanced_engine.js'), I = require('../../static/i18n.js');
const ROOT = path.join(__dirname, '..', '..');

function parseArgs(argv) {
  const a = {_: []};
  for (let i = 0; i < argv.length; i++) {
    if (argv[i].startsWith('--')) { const k = argv[i].slice(2); a[k] = (argv[i + 1] && !argv[i + 1].startsWith('--')) ? argv[++i] : true; } else a._.push(argv[i]);
  }
  return a;
}
const sha = (s) => crypto.createHash('sha256').update(s).digest('hex');
const iso = (ms) => new Date(ms).toISOString().replace('.000Z', 'Z');
const num = (v) => (v === '' || v === undefined || v === null) ? null : Number(v);

// ---------- input ----------
function parseCsv(file) {
  const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/).filter(Boolean), head = lines[0].split(',');
  const col = (n) => head.indexOf(n);
  return lines.slice(1).map((l) => {
    const f = l.split(',');
    const t = f[col('open_time_utc') >= 0 ? col('open_time_utc') : col('time')];
    const ms = col('open_ms') >= 0 ? Number(f[col('open_ms')]) : Date.parse(t.replace(' ', 'T'));
    return {open_ms: ms, open: +f[col('open')], high: +f[col('high')], low: +f[col('low')], close: +f[col('close')],
      volume: num(f[col('volume')]), revision: col('revision') >= 0 ? Number(f[col('revision')]) || 1 : 1};
  });
}
function loadCandles(spec) {
  let rows;
  if (/\.json$/i.test(spec)) {
    const j = JSON.parse(fs.readFileSync(spec, 'utf8')), arr = Array.isArray(j) ? j : j.candles;
    rows = arr.map((c) => ({open_ms: c.open_ms ?? Date.parse(String(c.time).replace(' ', 'T')), open: +c.open, high: +c.high, low: +c.low,
      close: +c.close, volume: c.volume ?? null, revision: c.revision ?? 1}));
    rows.meta = Array.isArray(j) ? {} : {symbol: j.symbol, timeframe: j.timeframe, dataset_id: j.dataset_id};
  } else {
    rows = spec.split(',').flatMap(parseCsv);
    rows.meta = {};
  }
  const by = new Map();
  for (const r of rows) { if (!Number.isFinite(r.open_ms)) throw Error('bad candle time'); by.set(r.open_ms, r); }
  const out = [...by.values()].sort((a, b) => a.open_ms - b.open_ms);
  out.meta = rows.meta; out.file = spec;
  return out;
}

// ---------- catalog / naming ----------
function loadCatalog() { return JSON.parse(fs.readFileSync(path.join(ROOT, 'docs', 'notify', 'catalog.json'), 'utf8')); }
function splitSymbol(cat, s) {
  for (const q of cat.quote_suffixes) if (s.endsWith(q) && s.length > q.length) return {id: s, base: s.slice(0, -q.length), quote: q, display: s.slice(0, -q.length) + '/' + q};
  return {id: s, base: s, quote: null, display: s};
}
function closeMs(tf, open) {
  if (tf.id === 'MN1') { const d = new Date(open); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1); }
  return open + tf.minutes * 60000;
}

// ---------- engine run ----------
const KINDS = {major_reversal: ['mss_reversal', 'S+', 'high', 'source'], mss_weak: ['cisd_wick', 'C', 'medium', 'interpretation'],
  cisd: ['cisd_delivery', 'B', 'low', 'source'], major_updated: ['major_levels', 'MH/ML', 'medium', 'n/a']};
const lv = (p) => p ? p.price : null;
// '' for the default policy (keys stay byte-identical to v7.2 defaults), else '+d<minPct>-<maxPct>'.
function policyTag(policy) {
  const p = A.normalizePolicy(policy), d = A.DEFAULT_POLICY;
  if (p.deltaMin === d.deltaMin && p.deltaMax === d.deltaMax) return '';
  const pct = (v) => Number((v * 100).toPrecision(12));
  return `+d${pct(p.deltaMin)}-${pct(p.deltaMax)}`;
}

function prepare(rows, ctx) {
  // Gateway-like fields (contiguity check in the engine) only for CSV/live-style input.
  return rows.map((r, i) => {
    const c = {time: iso(r.open_ms), open_ms: r.open_ms, open: r.open, high: r.high, low: r.low, close: r.close, volume: r.volume, revision: r.revision, index: i};
    if (ctx.live) { c.close_ms = closeMs(ctx.tf, r.open_ms); c.lineage_id = ctx.lineage; c.series_key = ctx.lineage; }
    return c;
  });
}
function runEngine(candles, policy) {
  const s = A.createStream(policy), timeline = [], found = [];
  let seen = 0, seenBasic = 0, prevMain = 'unknown';
  candles.forEach((c, i) => {
    const h = s.append(structuredClone(c)), adv = h.advanced, ext = adv.external, int = adv.internal;
    const fresh = adv.events.slice(seen); seen = adv.events.length;
    const basic = h.events.filter((e) => !adv.events.includes(e)); // kept for the trend title lookup
    const lev = {MH: lv(ext.majorHigh), ML: lv(ext.majorLow), internal_high: lv(int.internalHigh), internal_low: lv(int.internalLow)};
    const trend = {main: ext.trend, internal: int.trend};
    timeline.push({...lev, main: trend.main, internal: trend.internal});
    for (const ev of fresh) if (KINDS[ev.kind]) found.push({i, ev, lev, trend, flip: false});
    if ((prevMain === 'up' || prevMain === 'down') && (ext.trend === 'up' || ext.trend === 'down') && ext.trend !== prevMain && !fresh.some((e) => e.kind === 'major_reversal')) {
      const t = basic.filter((e) => e.kind === 'trend' && e.at === i).pop();
      found.push({i, ev: {id: `flip:${i}`, at: i, kind: 'main_trend_flip', title: t ? t.title : null, detail: t ? t.detail : null, data: {direction: ext.trend}}, lev, trend, flip: true});
    }
    prevMain = ext.trend; seenBasic = h.events.length;
  });
  const last = s.current();
  return {found, timeline, fvgs: last ? last.advanced.fvgs : [], engineVersion: A.ENGINE_VERSION};
}

// ---------- New York time ----------
// US rule since 2007: DST from the 2nd Sunday of March 02:00 EST (07:00 UTC) to the 1st Sunday of November 02:00 EDT (06:00 UTC).
// No Intl / tz database: the text must be the same on every machine. Presentation only: every *_utc field stays UTC.
function nySunday(year, month, nth) { return 1 + (7 - new Date(Date.UTC(year, month, 1)).getUTCDay()) % 7 + (nth - 1) * 7; }
function nyTime(ms) {
  const y = new Date(ms).getUTCFullYear();
  const dst = ms >= Date.UTC(y, 2, nySunday(y, 2, 2), 7) && ms < Date.UTC(y, 10, nySunday(y, 10, 1), 6);
  return `${stamp(ms - (dst ? 4 : 5) * 3600000)} ${dst ? 'EDT' : 'EST'}`;
}
const stamp = (ms) => new Date(ms).toISOString().slice(0, 16).replace('T', ' ');
/** The candle's open in New York time and UTC. Daily and longer candles keep the source trading date and state when they closed. */
function candleTime(tf, open, lang) {
  const vi = lang === 'vi', ny = vi ? 'Giờ New York' : 'New York';
  if (!(tf.minutes >= 1440 || tf.id === 'MN1')) return `${ny} ${nyTime(open)} · UTC ${stamp(open)}`;
  const end = closeMs(tf, open);
  return `${vi ? 'Ngày giao dịch' : 'Trading date'} ${stamp(open).slice(0, 10)} · ${vi ? 'đóng nến' : 'closed'}: ${ny} ${nyTime(end)} · UTC ${stamp(end)}`;
}

// ---------- records ----------
const fmt = (v) => v == null ? '-' : I.fmt ? I.fmt(v) : String(v);
const f6 = (v) => v == null ? null : Number(v.toLocaleString('en-US', {maximumFractionDigits: 6, useGrouping: false}));
const px = (v) => v == null ? 'n/a' : Number(v).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 6});

function describe(f, lang, ctx) {
  const {ev} = f, d = ev.data || {};
  let title, detail;
  if (f.flip) {
    const dirw = d.direction === 'up' ? 'UP' : 'DOWN';
    title = lang === 'en' ? `Main trend flipped to ${dirw}` : (ev.title || `Cấu trúc chính đổi sang ${d.direction === 'up' ? 'TĂNG' : 'GIẢM'}`);
    detail = lang === 'en' ? 'Latest accepted pivots confirm the new Main structure (no S+ on this candle).' : (ev.detail || '');
  } else {
    // Candle references inside the engine text ('pending since') as New York times; a corrected history may have moved every index.
    const timeOf = (k) => { const c = ctx.candles[k + f.i - ev.at]; return c ? nyTime(c.open_ms) : '-'; };
    const t = I.eventText(ev, lang, {timeOf}); title = t.title; detail = t.detail; }
  return {title, detail};
}

function buildRecord(f, ctx, status, extra = {}) {
  const {i, ev, lev, trend} = f, c = ctx.candles[i], d = ev.data || {};
  const [kind, label, priority, rule] = f.flip ? ['main_trend_flip', 'FLIP', 'high', 'n/a'] : KINDS[ev.kind];
  const openIso = iso(c.open_ms), closeIso = iso(closeMs(ctx.tf, c.open_ms));
  const fvg = d.fvg ? {strength: d.fvg.strength, direction: d.fvg.direction, top: d.fvg.top, bottom: d.fvg.bottom, at_index: d.fvg.at} : null;
  const direction = d.direction === 'up' || d.direction === 'down' ? d.direction : (trend.main === 'up' ? 'up' : 'down');
  const signal = {label, direction, fvg,
    price: label === 'C' ? d.wick ?? null : (label === 'MH/ML' ? null : (d.close ?? c.close)),
    level_broken: label === 'S+' || label === 'C' ? d.brokenLevel ?? null : (label === 'B' ? d.referenceOpen ?? null : null)};
  // A non-default MSS pullback policy is part of the signal's identity: alerts computed under another policy are never mistaken for the same alert.
  const dedupe = [ctx.venue.id, ctx.symbol.id, ctx.tf.id, kind, openIso, ctx.engineVersion + policyTag(ctx.policy)].join('|');
  const reasons = ['Major/Internal selection is provisional (MAJOR_PIVOT_SELECTION.md).'];
  if (rule === 'interpretation') reasons.push(label === 'C' ? 'C body check (Open on the inner side) is an operational interpretation (REV4).' : 'CISD reference wave boundary is provisional.');
  if (label === 'B') reasons.push('B reference wave segmentation is an interpretation (REV7).');
  if (fvg) reasons.push('FVG strength uses a provisional body-ratio 0.6 and event window.');
  if (kind === 'major_levels') reasons.push('Major level roll follows a user rule of 2026-11-21, not a PPT slide.');
  const settle = ctx.settle, finalMs = c.open_ms ? Date.parse(closeIso) + settle : null;
  const rev = c.revision || 1;
  const en = describe(f, 'en', ctx), vi = describe(f, 'vi', ctx);
  const text = {en: compose(en, 'en', f, ctx, status, c, label), vi: compose(vi, 'vi', f, ctx, status, c, label)};
  const id = 'n_' + sha([dedupe, status, c.open, c.high, c.low, c.close, c.volume, rev, extra.supersedes || ''].join('|')).slice(0, 20);
  return {schema_version: 1, id, dedupe_key: dedupe, supersedes: extra.supersedes || null, kind, priority, status,
    venue: ctx.venue, symbol: ctx.symbol, timeframe: {id: ctx.tf.id, label: ctx.tf.label, minutes: ctx.tf.minutes},
    candle: {index: i, open_utc: openIso, close_utc: closeIso, ohlcv: {open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume ?? null}},
    levels: lev, trend, signal,
    provisional: {signal_rule: rule, levels: true, fvg: !!fvg, reasons},
    source: {lineage_id: ctx.lineage, revision: rev, engine_version: ctx.engineVersion, event_id: ev.id},
    timestamps: {candle_close: closeIso, finalized: iso(finalMs), detected: iso(finalMs), emitted: null},
    text, image: null};
}

const STATUS_WORD = {
  en: {update: 'UPDATED', retract: 'RETRACTED'}, vi: {update: 'CẬP NHẬT', retract: 'THU HỒI'}};
const NOTE = {
  en: {update: 'The venue revised this candle; the signal details changed.', retract: 'The venue revised this candle and the signal no longer exists. Disregard the earlier message.'},
  vi: {update: 'Sàn đã hiệu chỉnh nến này; chi tiết tín hiệu thay đổi.', retract: 'Sàn đã hiệu chỉnh nến này và tín hiệu không còn. Bỏ qua tin trước.'}};
function compose(t, lang, f, ctx, status, c, label) {
  const arrow = {up: '↑', down: '↓'}[(f.ev.data || {}).direction] || '';
  const pre = status === 'new' ? '' : `${STATUS_WORD[lang][status]} · `;
  const tagKind = I.eventLabel(f.flip ? 'trend' : f.ev.kind, lang);
  const short = `${pre}${ctx.venue.badge} ${ctx.symbol.display} ${ctx.tf.label} ${arrow} ${t.title}`.replace(/\s+/g, ' ').slice(0, 240);
  const lv = f.lev;
  const L = (k) => I.text(k, lang);
  const lines = [short, '', t.detail,
    status === 'new' ? null : NOTE[lang][status],
    '', candleTime(ctx.tf, c.open_ms, lang), `O ${px(c.open)} H ${px(c.high)} L ${px(c.low)} C ${px(c.close)}`,
    `${L('metaMain')} ${(f.trend.main).toUpperCase()} · ${L('metaInternal')} ${(f.trend.internal).toUpperCase()} · ${tagKind}`,
    `${L('majorHighLabel')} ${lv.MH == null ? L('notConfirmed') : px(lv.MH)} · ${L('majorLowLabel')} ${lv.ML == null ? L('notConfirmed') : px(lv.ML)}`,
    `iSH ${lv.internal_high == null ? '-' : px(lv.internal_high)} · iSL ${lv.internal_low == null ? '-' : px(lv.internal_low)}`,
    L('helpRule')].filter((x) => x !== null);
  let long = lines.join('\n');
  if (long.length > 1000) long = long.slice(0, 999) + '…';
  return {short, long};
}

function analyse(rows, args, cat) {
  const provId = args.provider || 'replay', prov = cat.providers.find((p) => p.id === provId);
  const symId = String(args.symbol || rows.meta.symbol || 'UNKNOWN').toUpperCase();
  const tfId = args.tf || rows.meta.timeframe || 'M15';
  const tfEntry = (prov ? prov.timeframes : []).find((t) => t.id === tfId) || {id: tfId, label: tfId, minutes: ({M1: 1, M3: 3, M5: 5, M15: 15, M30: 30, H1: 60, H2: 120, H4: 240, H6: 360, H12: 720, D1: 1440, W1: 10080}[tfId] ?? null)};
  const venue = prov ? {id: prov.id, name: prov.name, feed: prov.feed, badge: prov.badge} : {id: 'replay', name: 'Replay dataset', feed: 'replay', badge: '[REPLAY]'};
  const live = !!prov;
  const lineage = `${venue.id}|${symId}|${tfId}|${rows.meta.dataset_id || path.basename(String(rows.file))}`;
  return {venue, symbol: splitSymbol(cat, symId), tf: tfEntry, live, lineage, settle: prov ? prov.finality_settle_ms : 0};
}

function runSeries(rows, ctx) {
  const candles = prepare(rows, ctx);
  const r = runEngine(candles, ctx.policy);
  ctx.candles = candles; ctx.engineVersion = r.engineVersion;
  return {...r, candles};
}
const material = (rec) => sha(JSON.stringify([rec.signal, rec.levels, rec.trend, rec.kind]));

function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args._[0] || !args.out) { console.error('Usage: extract_signals.js <candles.json|csv[,csv]> --out outbox.jsonl [--provider id] [--symbol S] [--tf M15] [--corrections file] [--window N]'); process.exit(2); }
  const cat = loadCatalog(), rows = loadCandles(args._[0]), ctx = analyse(rows, args, cat);
  const base = runSeries(rows, ctx);
  const out = [], active = new Map(); // dedupe_key -> {rec, mat, f}
  for (const f of base.found) { const rec = buildRecord(f, ctx, 'new'); out.push(rec); active.set(rec.dedupe_key, {rec, mat: material(rec), f}); }

  let timelineSrc = base, corrected = 0;
  if (args.corrections) {
    const list = JSON.parse(fs.readFileSync(args.corrections, 'utf8')).map((x) => ({idx: x.index ?? rows.findIndex((r) => r.open_ms === Date.parse(String(x.time).replace(' ', 'T'))), candle: x.candle}));
    list.sort((a, b) => a.idx - b.idx);
    for (const {idx, candle} of list) {
      if (!(idx >= 0 && idx < rows.length)) throw Error('correction index outside series');
      rows[idx] = {...rows[idx], ...candle, revision: (rows[idx].revision || 1) + 1};
      const next = runSeries(rows, ctx); corrected++;
      const cur = new Map();
      for (const f of next.found) { if (f.i < idx) continue; const rec = buildRecord(f, ctx, 'new'); cur.set(rec.dedupe_key, {rec, f}); }
      for (const [k, old] of [...active]) {
        if (old.rec.candle.index < idx) continue;
        const n = cur.get(k);
        if (!n) { out.push(buildRecord(old.f, ctx, 'retract', {supersedes: old.rec.id, oldCandle: old.rec})); active.delete(k); }
        else if (material(n.rec) !== old.mat) { const u = buildRecord(n.f, ctx, 'update', {supersedes: old.rec.id}); out.push(u); active.set(k, {rec: u, mat: material(n.rec), f: n.f}); }
      }
      for (const [k, n] of cur) if (!active.has(k)) { out.push(n.rec); active.set(k, {rec: n.rec, mat: material(n.rec), f: n.f}); }
      timelineSrc = next;
    }
  }
  fs.writeFileSync(args.out, out.map((r) => JSON.stringify(r)).join('\n') + (out.length ? '\n' : ''));
  const tl = {format: 'msas-notify-timeline', version: 1, venue: ctx.venue, symbol: ctx.symbol, timeframe: ctx.tf,
    candles: timelineSrc.candles.map((c) => ({t: c.open_ms, o: c.open, h: c.high, l: c.low, c: c.close, v: c.volume})), levels: timelineSrc.timeline, fvgs: timelineSrc.fvgs.map((g) => ({at: g.at, direction: g.direction, strength: g.strength, top: g.top, bottom: g.bottom}))};
  fs.writeFileSync(args.out.replace(/\.jsonl?$/, '') + '.timeline.json', JSON.stringify(tl));
  const counts = {}; for (const r of out) { const k = `${r.kind}/${r.status}`; counts[k] = (counts[k] || 0) + 1; }
  console.log(`candles=${rows.length} records=${out.length} corrections=${corrected} ${JSON.stringify(counts)}`);
}
// A retract needs the original event for text; rebuild from stored record fields.
function findF(base, rec) { return base.found.find((f) => f.ev.id === rec.source.event_id) ; }
// V7: engine_worker/worker.js reuses these exact functions (one signal logic, not two).
module.exports = {KINDS, lv, policyTag, prepare, buildRecord, analyse, loadCatalog, material, closeMs, nyTime, candleTime};
if (require.main === module) main();
