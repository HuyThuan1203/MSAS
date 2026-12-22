// Qualitative slide examples represented by hand-selected synthetic OHLC.
// Expected landmarks are explicit, independent of the replay implementation.
'use strict';
const assert = require('node:assert/strict');
const basic = require('../static/engine.js');
const advanced = require('../static/advanced_engine.js');
// Feedback 3: these hand-selected slide examples pin the V7.1 Major selection -> run with the pullback filter open (deltaMin 0, deltaMax 2
// = V7.1); the Inside-Bar gate stays on. Expectations unchanged.
const OPEN = {deltaMin:0, deltaMax:2};

function bars(rows, mirror) {
  return rows.map(([o, h, l, c], index) => ({
    index, time: new Date(index * 60000).toISOString(),
    ...(mirror ? {open:300-o, high:300-l, low:300-h, close:300-c}
               : {open:o, high:h, low:l, close:c})
  }));
}

for (const mirror of [false, true]) {
  const [rise, fall] = mirror ? ['down','up'] : ['up','down'];
  const [peak, trough] = mirror ? ['SL','SH'] : ['SH','SL'];
  const pair = (high, low) => mirror ? [low, high] : [high, low];

  // BASIC 4,6–9 and V5.5. A local extreme is still inside its original
  // mother. A touch of the lower boundary leaves the mother unbroken.
  const ib = bars([[8,10,6,9],[10,16,7,13],[11,13,8,12],[12,15,9,14],
                   [12,14,7,11],[12,14,6,10]], mirror);
  assert.deepEqual(basic.analyzePrefix(ib,4).accepted, []);
  const result = basic.analyzePrefix(ib);
  assert.equal(result.zones[0].brokenAt,5);
  assert.equal(result.swings.find(p=>p.id===peak+'-3').status,'inside_rejected');
  assert.deepEqual(result.accepted.map(p=>[p.id,p.structConfirmedAt]),[[peak+'-1',5]]);

  // ADV 5–14. Points 1–11 coincide with bar indices 1–11. Point 12 is
  // bar 13, point 13 is bar 14, and point 14 is bar 16. Inserted bars
  // separate breaking point 10 from breaking 8, and accepting 13 from
  // breaking 4. Bar 18 closes exactly on point 13.
  const prices = [105,90,120,100,160,135,152,128,145,112,135,120,140,154,131,155,175,145,130,125];
  const candles = bars(prices.map(p=>[p-0.5,p+1,p-1,p]), mirror);
  const events = new Map([[5,'major_established'],[9,'internal_established'],
    [13,'internal_reversal'],[15,'internal_confirmed'],[16,'major_continuation'],
    [17,'major_updated'],[19,'major_reversal']]);
  const centers = [1,2,3,4,5,6,7,8,9,10,11,13,14,16];
  for (let t=0; t<candles.length; t++) {
    const b = basic.analyzePrefix(candles,t);
    assert.deepEqual(b.accepted.map(p=>[p.index,p.structConfirmedAt]),
      centers.filter(i=>i<t).map(i=>[i,i+1]));
    const s = advanced.analyzeAdvancedPrefix(candles,t,b,OPEN);
    const e = s.external, n = s.internal;
    const at = s.events.filter(x=>x.at===t);
    assert.deepEqual(at.map(x=>x.kind),events.has(t)?[events.get(t)]:[], 'events at '+t);
    assert.equal(e.trend,t<5?'unknown':t<19?rise:fall);
    const majors = t<5 ? [null,null] : t<17 ? pair(4,3) : pair(16,t===19?null:14);
    assert.deepEqual([e.majorHigh?.index??null,e.majorLow?.index??null],majors);
    if(t===7 || t===10) {
      assert.deepEqual([n.internalHigh.index,n.internalLow.index],t===7?pair(6,5):pair(8,9));
    }
    if(t>=9 && t<13) assert.equal(n.trend,fall);
    if(t===12) {
      assert.equal((mirror?n.internalLow:n.internalHigh).index,10);
      assert.equal((mirror?n.protectedLow:n.protectedHigh).index,8);
    }
    if(t===13) assert.deepEqual(at[0].refs,[peak+'-8']);
    if(t>=13 && t<=15) assert.deepEqual([n.trend,n.confirmed],[rise,t===15]);
    if(t===16) {
      // The role ledger must also retire the two internal marks cleared
      // from the view on continuation, before the next Major promotion.
      const retired = s.roleChanges.filter(r=>r.at===16 && r.to==='historical_swing');
      assert.deepEqual(retired.map(r=>r.pivot_id).sort(),[peak+'-13',trough+'-14'].sort());
      assert.equal(n.internalHigh,null);
      assert.equal(n.internalLow,null);
    }
    if(t===19) assert.equal(at[0].data.label,'S+');
  }

  // REV1 4–8, REV2 3–5. The old cluster starts at 115. The first
  // counter candle closes at 118, the second at 104 through 115. Only
  // the wick pierces 99. C and B coexist, both with the same strong gap.
  const s = advanced.makeState(OPEN);
  Object.assign(s.external,{trend:rise,phase:'confirmed',
    majorHigh:{id:'H',price:mirror?201:161},majorLow:{id:'L',price:mirror?139:99}});
  const cluster = bars([[115,139,114,138],[138,146,137,145],
                        [142,143,117,118],[118,119,98,104]],mirror);
  cluster.forEach((bar,t)=>advanced.advance(s,t,bar));
  assert.equal(s.external.trend,rise);
  assert.deepEqual(s.events.map(e=>[e.at,e.data.label,e.data.fvg?.at,
    e.data.fvg?.direction,e.data.fvg?.strength]),
    [[3,'C',3,fall,'strong'],[3,'B',3,fall,'strong']]);
  assert.equal(s.events[1].data.referenceOpen,mirror?185:115);
}
console.log('PASS V6 independent synthetic oracle: IB, ADV 1–14 (40 prefixes), C+B with FVG, both directions');
