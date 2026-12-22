'use strict';
const assert=require('node:assert/strict');const fs=require('node:fs');const path=require('node:path');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
// Feedback 3: the user-annotated XAU48 values are the V7.1 Major selection -> run with the pullback filter open (deltaMin 0, deltaMax 2).
// Under the new default (20-40 %) delta = 43.6 % at index 35, ML is SL-27 3378.745 and Main stays UP (pinned in tests/test_fb3_engine.js).
const OPEN={deltaMin:0,deltaMax:2};
const dir=path.resolve(__dirname,'..');
const c=JSON.parse(fs.readFileSync(path.join(dir,'samples/normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'),'utf8')).candles;
const run=t=>A.analyzeAdvancedPrefix(c,t,E.analyzePrefix(c,t),OPEN);
const final=run(47),hi=final.external.majorHigh,low=final.external.majorLow;
// Close 3382.348 @15:15 < active ML SL-31 3384.648 (strict, tol 0) -> S+ DOWN; MH/ML values unchanged.
assert.equal(final.external.trend,'down');
assert.deepEqual([hi?.id,hi?.index,hi?.price],['SH-34',34,3396.648]);
assert.deepEqual([low?.id,low?.index,low?.price],['SL-37',37,3373.545]);
assert.equal(c[hi.index].time,'2025-06-18T14:30:00Z');
assert.equal(c[low.index].time,'2025-06-18T15:15:00Z');
assert(hi.confirmedAt<=47&&low.confirmedAt<=47);
for(let t=0;t<c.length;t++){
 const a=run(t);
 for(const pp of [a.external.majorHigh,a.external.majorLow].filter(Boolean))assert(pp.confirmedAt<=t,'Future Major on chart');
 assert.deepEqual(a.events,final.events.filter(e=>e.at<=t),`Event lookahead ${t}`);
 if(t<hi.confirmedAt)assert.notEqual(a.external.majorHigh?.id,hi.id,'SH-34 promoted too early');
 if(t<low.confirmedAt)assert.notEqual(a.external.majorLow?.id,low.id,'SL-37 promoted too early');
}
assert.equal(final.policy.tolerance,0);
console.log('PASS user-confirmed XAU MH SH-34 3396.648 / ML SL-37 3373.545; causal pivot labels');
