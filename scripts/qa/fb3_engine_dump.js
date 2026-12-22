#!/usr/bin/env node
/* Feedback 3 differential helper: reads one JSON object per stdin line
 * {candles, policy} and prints one JSON object per line with the per-candle
 * state of the streaming engine (public API only) plus the engine.js causal
 * accepted-swing log and Inside-Bar zones used as oracle input.
 *
 * Output line: {accepted, streamAccepted, insideByIndex, zones, states:[...]}
 * state[i] = {trend, phase, mh:{id,price}|null, ml:{id,price}|null,
 *             pending:{...}|null, splus:[...], pendingEvents:[...], cancelled:[...],
 *             majorEvents:[{kind, pullback}]}
 */
'use strict';
const path = require('path');
const E = require(path.join(__dirname, '../../static/engine.js'));
const A = require(path.join(__dirname, '../../static/advanced_engine.js'));

const piv = (p) => (p ? { id: p.id, price: p.price } : null);
const slim = (p) => ({ id: p.id, index: p.index, type: p.type, price: p.price,
  structConfirmedAt: p.structConfirmedAt, supersededAt: p.supersededAt });

function runOne(job) {
  const candles = job.candles;
  const policy = job.policy || {};
  const pol = {};
  if (policy.deltaMin !== undefined && policy.deltaMin !== null) pol.deltaMin = policy.deltaMin;
  if (policy.deltaMax !== undefined && policy.deltaMax !== null) pol.deltaMax = policy.deltaMax;
  const s = A.createStream(Object.keys(pol).length ? pol : undefined);
  const states = [];
  let head = null;
  for (let i = 0; i < candles.length; i++) {
    head = s.append(candles[i]);
    const adv = head.advanced;
    const ext = adv.external;
    const evs = (adv.events || []).filter((e) => e.at === i);
    states.push({
      trend: ext.trend,
      phase: ext.phase,
      mh: piv(ext.majorHigh),
      ml: piv(ext.majorLow),
      pending: adv.mss && adv.mss.pending ? JSON.parse(JSON.stringify(adv.mss.pending)) : null,
      splus: evs.filter((e) => e.kind === 'major_reversal').map((e) => JSON.parse(JSON.stringify(e.data))),
      pendingEvents: evs.filter((e) => e.kind === 'mss_pending').map((e) => JSON.parse(JSON.stringify(e.data || {}))),
      majorEvents: evs.filter((e) => e.kind === 'major_established' || e.kind === 'major_updated' || e.kind === 'major_continuation')
        .map((e) => ({ kind: e.kind, pullback: e.data && e.data.pullback ? JSON.parse(JSON.stringify(e.data.pullback)) : null })),
      cancelled: evs.filter((e) => e.kind === 'mss_cancelled').map((e) => JSON.parse(JSON.stringify(e.data || {}))),
    });
  }
  const full = E.analyzePrefix(candles);
  return {
    accepted: full.accepted.map(slim),
    streamAccepted: head ? head.accepted.map(slim) : [],
    insideByIndex: full.insideByIndex,
    zones: full.zones,
    states,
  };
}

const lines = require('fs').readFileSync(0, 'utf8').split('\n').filter((l) => l.trim());
const out = [];
for (const l of lines) {
  let r;
  try { r = runOne(JSON.parse(l)); } catch (e) { r = { error: String(e && e.stack || e) }; }
  out.push(JSON.stringify(r));
}
process.stdout.write(out.join('\n') + '\n');
