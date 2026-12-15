'use strict';
/* V7.1 G3 (I07/I08): live_controller keeps a correct, explicitly labelled view.
 * Runs the real static/live_controller.js against a DOM/fetch/EventSource stub (no browser, no network):
 *  - a cached snapshot (provider unreachable) is drawn, not left blank, with a "cached" notice;
 *  - during a source switch the previous chart stays with a "previous source, not updating" notice;
 *  - a history that keeps a hole carries the "structure uncertain" notice next to the existing missing-candle text. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'static', 'live_controller.js'), 'utf8');
const KEY = 'binance:BTCUSDT:M1';

function harness(histories) {
  const el = (id) => ({id, textContent: '', hidden: false, dataset: {}, disabled: false, value: '',
    classList: {toggle() {}, add() {}, remove() {}}, addEventListener() {}, appendChild() {}, replaceChildren() {}});
  const els = {liveNotice: el('liveNotice'), exportAudit: el('exportAudit'), languageSelect: Object.assign(el('l'), {value: 'en'})};
  const state = {dataset: null, loads: [], notices: [], sources: []};
  const timers = [];
  const calls = {n: 0};
  const win = {
    MSASI18N: {text: (k, l, p = {}) => ({noticeLoading: 'Loading', noticeFailed: 'Failed', noticeRepair: 'Repair',
      noticeMissing: `${p.gaps} gap(s) missing.`, live_connecting: 'CONNECTING'}[k] ?? k)},
    MSASStudio: {datasetId: () => state.dataset, load(p) { state.dataset = p.dataset.id; state.loads.push(p); },
      isLive: () => false, popupNotice() {}, appendClosed() {}, setPartial() {}, correct() {}, setError() {}},
  };
  const ctx = {
    window: win, document: {getElementById: (id) => els[id] || null, body: {classList: {toggle() {}}},
      createElement: () => el('x')},
    performance: {now: () => 0}, console,
    setTimeout: (fn, ms) => { if (ms <= 1000) Promise.resolve().then(fn); else timers.push([fn, ms]); return timers.length; },
    fetch: async (url) => {
      let body;
      if (url === '/api/live/config') body = {enabled: true, providers: [{id: 'binance', name: 'Binance', timeframes: ['M1']}],
        timeframes: [{id: 'M1', label: '1m'}], autostart: [], default_provider: 'binance', series: []};
      else if (url === '/api/live/subscriptions') body = {subscription_id: KEY, status: 'connecting', detail: ''};
      else if (url.startsWith('/api/live/history')) {
        const h = histories[Math.min(calls.n++, histories.length - 1)];
        if (h.probe) state.notices.push(els.liveNotice.hidden ? '' : els.liveNotice.textContent);
        body = h.body;
      } else throw new Error('unexpected ' + url);
      return {ok: true, json: async () => body};
    },
    EventSource: class { constructor(u) { state.sources.push(u); state.es = this; this.listeners = {}; }
      addEventListener(t, f) { this.listeners[t] = f; } close() {} },
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  return {win, els, state};
}

const snap = (live, candles = 3, lineage = 'L1') => ({
  candles: Array.from({length: candles}, (_, i) => ({open_ms: i, index: i, lineage_id: lineage})),
  dataset: {id: 'live:' + KEY}, meta: {},
  live: Object.assign({bootstrapped: true, cached: false, status: 'live', detail: '', gaps: 0, gaps_pending: 0,
    lineage_id: lineage, boot: 'b1', last_event_id: 7, structure: {continuity: 'continuous'}}, live),
});

(async () => {
  // 1. provider unreachable at start: cached history is drawn with an explicit notice
  {
    const h = harness([{body: snap({bootstrapped: false, cached: true, status: 'error', detail: 'down'})}]);
    await h.win.MSASLive.ready;
    await h.win.MSASLive.open(KEY);
    assert.equal(h.state.loads.length, 1, 'cached history must be drawn, not left blank');
    assert.match(h.els.liveNotice.textContent, /cached, not live/);
    assert.equal(h.els.liveNotice.dataset.kind, 'repair');
    assert.equal(h.win.MSASLive.status().status, 'error');
    assert.match(h.state.sources[0], /after=7/, 'stream opens from the snapshot cursor');
  }
  // 2. source switch: old chart stays, labelled, until the new lineage has history
  {
    const pending = {bootstrapped: false, status: 'connecting'};
    const h = harness([
      {body: snap({}, 3, 'L1')},
      {probe: true, body: snap(pending, 0, 'L2')},
      {probe: true, body: snap(pending, 0, 'L2')},
      {probe: true, body: snap(pending, 0, 'L2')},
      {probe: true, body: snap({}, 3, 'L2')},
    ]);
    await h.win.MSASLive.ready;
    await h.win.MSASLive.open(KEY);
    assert.equal(h.els.liveNotice.hidden, true);
    const ev = {type: 'source.changed', id: 8, boot: 'b1', subscription_id: KEY, lineage_id: 'L2', reason: 'region block'};
    h.state.es.listeners['source.changed']({data: JSON.stringify(ev)});
    for (let i = 0; i < 30; i++) await new Promise((r) => setImmediate(r));
    assert.equal(h.state.notices.length, 4);
    assert.match(h.state.notices[1], /previous source and is not updating/);
    assert.match(h.state.notices[2], /previous source and is not updating/);
    assert.equal(h.state.notices[3], h.state.notices[2], 'still labelled until the new history is drawn');
    assert.equal(h.els.liveNotice.hidden, true, 'label gone once the new lineage is drawn');
    assert.equal(h.win.MSASLive.status().lineage, 'L2');
    assert.equal(h.state.loads.length, 2, 'old chart is never blanked in between');
  }
  // 3. a hole that stays: missing-candle text plus the structural caution
  {
    const h = harness([{body: snap({gaps: 2, gaps_pending: 0, structure: {continuity: 'uncertain'}})}]);
    await h.win.MSASLive.ready;
    await h.win.MSASLive.open(KEY);
    assert.match(h.els.liveNotice.textContent, /^2 gap\(s\) missing\. Structure next to the gap is uncertain/);
    assert.equal(h.els.liveNotice.dataset.kind, 'missing');
  }
  console.log('PASS test_v71_stream_ui');
})().catch((e) => { console.error(e); process.exit(1); });
