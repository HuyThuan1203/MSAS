'use strict';
// REV2 S3–5 synthetic examples with provisional body-length, 0.6 and association policy.
const assert=require('node:assert/strict');
const A=require('../static/advanced_engine.js');
const bar=(i,open,high,low,close)=>({open,high,low,close,open_ms:i*60000,close_ms:(i+1)*60000,lineage_id:'A'});
const a=bar(0,95,99,94,96),b=bar(1,96,101,96,100),c=bar(2,101,105,100,104);
const mirror=x=>({...x,open:200-x.open,high:200-x.low,low:200-x.high,close:200-x.close});
for(const flip of [x=>x,mirror]){
 const classify=(x,y,z)=>A.classifyFVG(...[x,y,z].map(flip),2);
 assert.equal(classify(a,b,c).strength,'strong'); // exactly 3/5
 assert.equal(classify({...a,open:96,close:95},b,c).strength,'strong');
 assert.equal(classify(a,{...b,open:97},c).strength,'weak'); // equal bodies
 assert.equal(classify(a,b,{...c,close:103.99}).strength,'weak');
 assert.equal(classify(a,b,{...c,close:c.open}).strength,'weak');
 assert.equal(classify(a,b,bar(2,101,101,101,101)).strength,'weak');
 assert.equal(classify(a,b,{...c,low:99}),null);
 assert.equal(classify(a,b,{...c,lineage_id:'B'}),null);
 assert.equal(classify(a,{...b,open_ms:61000},c),null);
 assert.equal(classify(a,b,bar(3,101,105,100,104)),null);
 // Seed Main DOWN (mirror UP), force S+ at t. No later candle may alter it.
 for(const t of [2,3,4,5]){
  const s=A.makeState(),down=flip(c).close>100;
  Object.assign(s.external,{trend:down?'down':'up',phase:'confirmed',
   majorHigh:{id:'h',price:down&&t===2?103:110},majorLow:{id:'l',price:!down&&t===2?97:90}});
  const rows=[a,b,c];
  for(let i=3;i<t;i++)rows.push(bar(i,101,105,98,102));
  if(t!==2)rows.push(bar(t,101,112,98,111));
  rows.forEach((row,i)=>A.advance(s,i,flip(row)));
  const reversal=s.events.find(e=>e.kind==='major_reversal');
  assert.equal(reversal.at,t);
  assert.equal(reversal.data.fvg?.at,t<=4?2:undefined);
  const saved=structuredClone(reversal);
  A.advance(s,t+1,flip(bar(t+1,119,125,119,124)));
  assert.deepEqual(reversal,saved);
 }
}
// No association across a source change or interval hole following a valid gap.
for(const last of [bar(4,101,112,98,111),{...bar(3,101,112,98,111),lineage_id:'B'}]){
 const s=A.makeState();
 Object.assign(s.external,{trend:'down',phase:'confirmed',majorHigh:{id:'h',price:110},majorLow:{id:'l',price:90}});
 [a,b,c,last].forEach((x,i)=>A.advance(s,i,x));
 assert.equal(s.fvgs.length,1);
 assert.equal(s.events.find(e=>e.kind==='major_reversal').data.fvg,null);
}
// Legacy UTC observations without explicit interval ends.
const legacy=[a,b,bar(3,101,105,100,104)].map(({open_ms,close_ms,...x})=>({...x,time:new Date(open_ms).toISOString()}));
assert.equal(A.classifyFVG(...legacy,2),null);
console.log('PASS V6 FVG continuity, mirrored strength boundaries and causal S+ association');
// Imported M15 file (time only, no open_ms) with 00:30 and 01:00 missing: the
// two equal 30-min steps must not form an FVG across the holes (audit 2026-12-15).
{
 const bar=(time,o,h,l,c)=>({time,open:o,high:h,low:l,close:c});
 const rows=[bar('2025-06-18 00:00:00',100,100.5,99.8,100.1),bar('2025-06-18 00:15:00',100.2,101,100,100.5),
   bar('2025-06-18 00:45:00',100.3,103,100.2,102.8),bar('2025-06-18 01:15:00',102.6,104,102.6,103.9),
   bar('2025-06-18 01:30:00',103.9,104.2,103.5,104)];
 assert.deepEqual(A.analyzeAdvancedPrefix(rows).fvgs,[],'FVG bridged missing intervals');
 // Control: the same OHLC on a regular 15-min grid does form the FVG.
 const grid=rows.map((r,i)=>({...r,time:new Date(Date.parse('2025-06-18T00:00:00Z')+i*9e5).toISOString()}));
 assert.equal(A.analyzeAdvancedPrefix(grid).fvgs.length>=1,true,'control FVG missing');
}
console.log('PASS imported-gap FVG guard');
