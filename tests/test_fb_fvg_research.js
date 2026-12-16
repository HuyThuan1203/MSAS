'use strict';
/* LOG-03 research checks (T10-T15) for research/fvg/fvg_research.js.
 * Illustrative synthetic OHLC only (arbitrary units). Production FVG existence and
 * strength (advanced_engine.classifyFVG, FVG_MIN_BODY_RATIO 0.6) must be unchanged
 * and the experimental candidate must be OFF by default.
 * Run: node tests/test_fb_fvg_research.js
 */
const assert=require('node:assert/strict');
const A=require('../static/advanced_engine.js');
const before=JSON.stringify(A.classifyFVG.toString())+A.FVG_MIN_BODY_RATIO;
const R=require('../research/fvg/fvg_research.js');
const bar=(o,h,l,c,i)=>({time:new Date(Date.UTC(2026,0,5,0,15*i)).toISOString().slice(0,19)+'Z',open:o,high:h,low:l,close:c});
const tri=b=>b.map((x,i)=>bar(...x,i));
const base=(c)=>A.classifyFVG(c[0],c[1],c[2],2,Infinity);
const feat=c=>R.features(c[0],c[1],c[2]);
const cand=(c,p={})=>R.candidateStrength(feat(c),{enabled:true,...p})?.strength??null;
const mirror=(c,k=220)=>c.map(x=>({...x,open:k-x.open,close:k-x.close,high:k-x.low,low:k-x.high}));
const swapC1=c=>[{...c[0],open:c[0].close,close:c[0].open},c[1],c[2]];
const PARAMS=[{},{bodyMin:0.7},{bodyMin:0.5},{longer:'range'},{longerRatio:1.2},{wickCapEach:0.2},{bodyMin:0.85,longer:'range',longerRatio:1.5}];

// Section E bull candidate (borderline): gap 3, B2/B3 1.8, R2/R3 1.375, b3 0.625, w3 0.375
const bull=tri([[100,102,99,101],[101,111,100,110],[107,113,105,112]]);
{
 const f=feat(bull);
 assert.equal(f.direction,'up');assert.equal(f.gap,3);
 assert.equal(f.qBody,1.8);assert.equal(f.qRange,11/8);assert.equal(f.k3.b,0.625);assert.equal(f.k3.w,0.375);
 assert.equal(f.k3.b+f.k3.w,1,'b + w = 1 (not independent evidence)');
 assert.equal(cand(bull,{bodyMin:0.7}),'weak','T13 borderline fails at bodyMin 0.70');
 assert.equal(cand(bull,{bodyMin:0.6}),'strong','T13 passes at 0.60');
 assert.equal(base(bull).strength,'strong','production (0.6, provisional) strong');
}
// High-body candidate: b3 0.875, B2/B3 9/7
const hi=tri([[100,102,99,101],[101,111,100,110],[105.5,113,105,112.5]]);
assert.equal(feat(hi).k3.b,0.875);assert.ok(Math.abs(feat(hi).qBody-9/7)<1e-12);
assert.equal(cand(hi,{bodyMin:0.85}),'strong');assert.equal(cand(hi,{bodyMin:0.85,longerRatio:1.35}),'weak');

// T11 C1 invariance and mirror, for the baseline and every experimental parameter set
for(const c of [bull,hi]){
 const s=swapC1(c);
 assert.deepEqual([base(s).strength,base(s).top,base(s).bottom],[base(c).strength,base(c).top,base(c).bottom],'T11 C1 swap: baseline');
 for(const p of PARAMS)assert.equal(cand(s,p),cand(c,p),`T11 C1 swap ${JSON.stringify(p)}`);
 const m=mirror(c);
 assert.equal(base(m).direction,'down');assert.equal(base(m).strength,base(c).strength,'T11 mirror baseline');
 assert.equal(feat(m).gap,feat(c).gap,'T11 mirror gap');
 for(const p of PARAMS)assert.equal(cand(m,p),cand(c,p),`T11 mirror ${JSON.stringify(p)}`);
}
// T12 C3 inverted (same H/L): gap still valid, directional gate fails; doji c2 fails
const inv=[bull[0],bull[1],{...bull[2],open:112,close:107}];
assert.equal(base(inv).direction,'up');assert.equal(base(inv).strength,'weak');
for(const p of PARAMS)assert.equal(cand(inv,p),'weak','T12 inverted c3');
const doji=[bull[0],{...bull[1],open:105,close:105},bull[2]];
assert.equal(feat(doji).k2.dir,'flat');for(const p of PARAMS)assert.equal(cand(doji,p),'weak','T12 doji c2');
assert.equal(base(doji).strength,'weak');
// T13 zero range / B3 = 0 / non-finite / tick precision: finite or explicitly undefined
const zero=[bull[0],bull[1],{...bull[2],open:106,high:106,low:106,close:106}];
const fz=feat(zero);
assert.equal(fz.direction,'up');assert.equal(fz.k3.b,null);assert.equal(fz.qBody,null);assert.equal(fz.qRange,null);
for(const p of PARAMS)assert.equal(cand(zero,p),'weak','T13 zero range is never strong');
const walk=v=>v&&typeof v==='object'?Object.values(v).every(walk):(v===null||typeof v!=='number'||Number.isFinite(v));
assert.ok(walk(fz),'T13 no NaN/Infinity');
assert.equal(R.features(bull[0],bull[1],{...bull[2],close:NaN}),null,'T13 non-finite -> null');
assert.equal(R.candidateStrength(null,{enabled:true}),null);
const tick=[bar(0.1,0.3,0.05,0.2,0),bar(0.2,0.5,0.18,0.45,1),bar(0.45,0.6,0.1+0.2,0.55,2)];
const ft=R.features(...tick,{tick:0.01});
assert.equal(ft.direction,'up','floating-point gap exists under the strict baseline');assert.equal(ft.belowTick,true,'T13 flagged below one tick');
assert.equal(base(tick).direction,'up','baseline existence unchanged (research only flags it)');
// T14 B2 > B3 but R2 <= R3, the reverse, and exact equality (literal "longer")
const bodyOnly=tri([[100,102,99,101],[101,110,100,109],[107,114,104,112]]); // B2 8 > B3 5, R2 10 = R3 10
assert.equal(cand(bodyOnly,{bodyMin:0.5}),'strong');assert.equal(cand(bodyOnly,{bodyMin:0.5,longer:'range'}),'weak');
const rangeOnly=tri([[100,102,99,101],[101,114,100,104],[104.5,110,104,109.5]]); // B2 3 < B3 5, R2 14 > R3 6
assert.equal(cand(rangeOnly,{bodyMin:0.5}),'weak');assert.equal(cand(rangeOnly,{bodyMin:0.5,longer:'range'}),'strong');
const equal=tri([[100,102,99,101],[101,107,100,106],[107,113,106,112]]); // B2 = B3 = 5
assert.equal(feat(equal).qBody,1);assert.equal(cand(equal,{bodyMin:0.5}),'weak','T14 equality is not longer');
assert.equal(base(equal).checks.c2LongerThanC3,false,'baseline literal > agrees');
// T15 default OFF, production untouched, causal features
assert.equal(R.candidateStrength(feat(bull)),null,'experimental candidate OFF by default');
assert.equal(R.DEFAULTS.enabled,false);
assert.equal(JSON.stringify(A.classifyFVG.toString())+A.FVG_MIN_BODY_RATIO,before,'production FVG code/policy unchanged');
let n=0,agree=0;
for(const d of R.loadApproved()){
 const full=R.scan(d.rows);
 for(const x of full){
  const pre=R.scan(d.rows.slice(0,x.at+1)).find(y=>y.at===x.at);
  assert.deepEqual(pre.f,x.f,`T15 ${d.name} features at ${x.at} use only candles up to c3`);
  if(R.candidateStrength(x.f,{enabled:true}).strength===x.base.strength)agree++;
  n++;
 }
}
assert.equal(agree,n,'candidate at production-equivalent parameters reproduces the baseline exactly');
console.log(`test_fb_fvg_research PASS: synthetic E/T11-T14 cases, ${n} baseline FVGs on 4 datasets causal, candidate off by default, production unchanged`);
