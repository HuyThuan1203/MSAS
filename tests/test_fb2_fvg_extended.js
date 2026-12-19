'use strict';
/* Feedback 2 FVG-20..30 for static/fvg_projection.js (policy feedback2_candidate_v1, PROPOSED / not owner-approved).
 * Seeded contexts reuse the owner's FVG-01 triple (fixtures/feedback2/fvg_cases.json); real-data checks run the REAL engines at every
 * prefix and compare cold prefix == incremental stream == checkpoint-restored stream. `runAll(FP)` is reused by tests/test_fb2_mutants.js.
 * Run: node tests/test_fb2_fvg_extended.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const {load}=require('../scripts/live_causal_check.js');
const ROOT=path.resolve(__dirname,'..');
const FX=JSON.parse(fs.readFileSync(path.join(ROOT,'fixtures/feedback2/fvg_cases.json'),'utf8'));
const DATASETS=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv','normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];
const THRESHOLDS=[0,0.025,0.05,0.1,0.15,0.2,0.25,0.3];
const clone=v=>JSON.parse(JSON.stringify(v));
const adv=(rows,t)=>A.analyzeAdvancedPrefix(rows,t,E.analyzePrefix(rows,t));
const byId=id=>FX.cases.find(c=>c.id===id);
// FVG-01 context: UP leg ML(2)->MH(11), known at 3 / 12; the triple is [2..4] at=4
function ctxOf(id,over={}){
 const c=byId(id),f=A.classifyFVG(...c.bars,c.at,900000),candles=Array(40).fill(null);
 c.bars.forEach((b,i)=>{candles[c.at-2+i]=b;});
 return {c,f,candles,external:clone(c.external),...over};
}
const run=(FP,x,cursor,extra={})=>FP.projectVisibleFvgs({fvgs:[x.f],candles:x.candles,external:x.external,cursor,policy:FX.policy,...extra});

function runAll(FP,{log=()=>{}}={}){
 const results={};
 // ---- FVG-20 role roll / retirement: the same raw FVG is hidden once the leg it belonged to is retired; the raw ledger is untouched
 {
  const x=ctxOf('FVG-01'),raw=clone(x.f);
  assert.equal(run(FP,x,15).visible.length,1,'FVG-20 visible while its leg is active');
  const rolled=clone(x.external);rolled.majorLow={id:'SL-13',index:13,price:84,confirmedAt:14};   // ML rolled to a later low; the old leg is retired
  rolled.majorHigh={id:'SH-11',index:11,price:145,confirmedAt:12};
  assert.equal(FP.projectVisibleFvgs({fvgs:[x.f],candles:x.candles,external:rolled,cursor:15,policy:FX.policy}).decisions[0].reason,'NO_CONFIRMED_PAIR','FVG-20 UP leg needs ML before MH: wrong order -> no pair');
  const rolled2=clone(x.external);rolled2.majorLow={id:'SL-6',index:6,price:80,confirmedAt:7};rolled2.majorHigh={id:'SH-11',index:11,price:145,confirmedAt:12};
  const d=FP.projectVisibleFvgs({fvgs:[x.f],candles:x.candles,external:rolled2,cursor:15,policy:FX.policy}).decisions[0];
  assert.equal(d.reason,'OUTSIDE_MAJOR_LEG','FVG-20 new leg starts after the triple: retired-leg zone hidden');
  assert.deepEqual(x.f,raw,'FVG-20 raw FVG never mutated');
  results['FVG-20']='PASS';
 }
 // ---- FVG-21 no backdated alert: eligible only when the Major endpoint is KNOWN; announced once, at that close
 {
  const x=ctxOf('FVG-01');                                   // MH SH-11 confirmedAt 12; triple closes at 4
  for(const cur of [4,8,11])assert.equal(run(FP,x,cur).decisions[0].reason,'NO_CONFIRMED_PAIR',`FVG-21 @${cur}`);
  const p12=run(FP,x,12);assert.equal(p12.decisions[0].reason,'ELIGIBLE');assert.equal(p12.visible[0].eligibleAt,12,'FVG-21 known at the MH close, not at the c3 close (4)');
  assert.equal(p12.decisions[0].c3KnownAt,4,'FVG-21 c3 close time kept separately');
  let st={};const log=[];
  for(let cur=0;cur<=15;cur++){const r=FP.newlyEligible(run(FP,x,cur),st);st=r.state;if(r.fresh.length)log.push(cur);}
  assert.deepEqual(log,[12],'FVG-21 announced once, at the close where it became eligible');
  assert.equal(FP.newlyEligible(run(FP,x,15),{}).fresh.length,0,'FVG-21 opening / seeking to a later bar announces nothing (eligible since 12)');
  const r2=FP.newlyEligible(run(FP,x,12),{});assert.equal(r2.fresh.length,1);assert.equal(FP.newlyEligible(run(FP,x,12),r2.state).fresh.length,0,'FVG-21 re-evaluation is silent');
  // rewind then forward again: remembered, not re-announced
  let s2=FP.newlyEligible(run(FP,x,12),{}).state;s2=FP.newlyEligible(run(FP,x,8),s2).state;assert.equal(FP.newlyEligible(run(FP,x,12),s2).fresh.length,0,'FVG-21 rewind + replay silent');
  results['FVG-21']='PASS';
 }
 // ---- FVG-24 scope: another symbol / venue / timeframe never inherits ids or announcements
 {
  const x=ctxOf('FVG-01'),a=run(FP,x,15,{scopeKey:'XAU|M15|d|binance'}),b=run(FP,x,15,{scopeKey:'XAU|M15|d|kraken'});
  assert.notEqual(a.visible[0].id,b.visible[0].id,'FVG-24 ids are scope-qualified');
  const sa=FP.newlyEligible(run(FP,x,12,{scopeKey:'A'}),{}).state;
  assert.equal(FP.newlyEligible(run(FP,x,12,{scopeKey:'B'}),sa).fresh.length,1,'FVG-24 another scope is announced independently');
  results['FVG-24']='PASS';
 }
 // ---- FVG-26 same direction required: a strong DOWN gap inside an UP leg (an internal correction) stays hidden, and vice versa
 {
  const up=ctxOf('FVG-08'),d=run(FP,up,15).decisions[0];
  assert.equal(d.reason,'WRONG_LEG_DIRECTION');assert.equal(d.eligible,false);
  const down=ctxOf('FVG-07');assert.equal(run(FP,down,15).decisions[0].reason,'ELIGIBLE','FVG-26 mirror leg accepts its own direction');
  results['FVG-26']='PASS';
 }
 // ---- FVG-27 presentation never changes eligibility: viewport / zoom / pan / layer flags are not inputs and extra keys are ignored
 {
  const x=ctxOf('FVG-01'),base=JSON.stringify(run(FP,x,15));
  for(const extra of [{viewport:{first:0,count:5},zoom:3,pan:100,layers:{fvg:false,fvgZones:false},pixelHeight:2},{width:10,height:10}])
   assert.equal(JSON.stringify(run(FP,x,15,extra)),base,'FVG-27 identical decisions whatever the presentation state');
  assert.equal(JSON.stringify(run(FP,x,15)),base,'FVG-27 deterministic');
  results['FVG-27']='PASS';
 }
 // ---- FVG-28 numeric edges: zero denominators, threshold equality, exact numbers, never NaN / Infinity
 {
  const x=ctxOf('FVG-01');
  const flat=clone(x.candles);flat[3]={...flat[3],high:120,low:120,open:120,close:120};   // range(c2)=0
  let d=FP.projectVisibleFvgs({fvgs:[x.f],candles:flat,external:x.external,cursor:15,policy:FX.policy}).decisions[0];
  assert.equal(d.reason,'INVALID_METRICS','FVG-28 range(c2)=0 -> explicit INVALID_METRICS');assert.equal(d.metrics.gapRange2,null);
  assert.equal(d.eligible,false);
  const m=run(FP,x,15).decisions[0].metrics;
  assert.deepEqual([m.gap,m.range2,m.body2,m.body3,m.range3],[19,23,21,10,12],'FVG-28 FVG-01 raw numbers');
  assert.ok(Math.abs(m.gapRange2-19/23)<1e-15&&Math.abs(m.body3Ratio-10/12)<1e-15&&Math.abs(m.upperWick3Ratio-1/12)<1e-15&&Math.abs(m.lowerWick3Ratio-1/12)<1e-15,'FVG-28 ratios');
  for(const v of Object.values(m))assert.ok(v===null||typeof v==='string'||Number.isFinite(v),'FVG-28 metrics are finite or null');
  const t=ctxOf('FVG-11');assert.equal(run(FP,t,15).decisions[0].reason,'ELIGIBLE','FVG-28 gap/range2 == 10% exactly is eligible (>=)');
  assert.equal(FP.projectVisibleFvgs({fvgs:[t.f],candles:t.candles,external:t.external,cursor:15,policy:{...FX.policy,minGapRange2:0.1000001}}).decisions[0].reason,'GAP_TOO_SMALL','FVG-28 just above the threshold is hidden');
  const zeroBody=ctxOf('FVG-17');assert.equal(run(FP,zeroBody,15).decisions[0].metrics.gapBody2,null,'FVG-28 body2=0 -> gap/body2 null, not Infinity');
  results['FVG-28']='PASS';
 }
 // ---- FVG-29 real data, every prefix: cold prefix == incremental stream == restored checkpoint; counts for the owner report
 {
  const report=[];
  for(const f of DATASETS){
   const rows=load(path.join(ROOT,'samples',f)),n=rows.length;
   let s=A.createStream(),restored=null,maxVisible=0;const everVisible=new Set();let raw=0;
   for(let t=0;t<n;t++){
    const cold=adv(rows,t),head=s.append(rows[t]);
    if(t===Math.floor(n/2))restored=A.restoreStream(clone(s.snapshot()),rows.slice(0,t+1));else if(restored)restored.append(rows[t]);
    const P=h=>FP.projectVisibleFvgs({fvgs:h.fvgs,candles:rows,external:h.external,cursor:t,roleChanges:h.roleChanges});
    const pc=P(cold),ps=P(head.advanced),pr=restored?P(restored.current().advanced):null;
    assert.equal(JSON.stringify(ps),JSON.stringify(pc),`${f} @${t}: stream == cold`);
    if(pr)assert.equal(JSON.stringify(pr),JSON.stringify(pc),`${f} @${t}: restored == cold`);
    assert.ok(pc.visible.every(v=>v.strength==='strong'&&v.direction===pc.leg.direction&&v.at-2>=pc.leg.startIndex&&v.at<=pc.leg.endIndex),`${f} @${t}: only strong, aligned, in-leg zones`);
    assert.ok(pc.visible.every(v=>v.at<=t&&v.eligibleAt<=t),`${f} @${t}: nothing from the future`);
    pc.visible.forEach(v=>everVisible.add(v.id));maxVisible=Math.max(maxVisible,pc.visible.length);
    if(t===n-1)raw=pc.counts.raw;
   }
   const last=adv(rows,n-1),strong=last.fvgs.filter(g=>g.strength==='strong').length;
   report.push({dataset:f,candles:n,raw,strong,everEligible:everVisible.size,maxSimultaneous:maxVisible});
  }
  const tot=report.reduce((a,r)=>({candles:a.candles+r.candles,raw:a.raw+r.raw,strong:a.strong+r.strong}),{candles:0,raw:0,strong:0});
  assert.deepEqual(tot,{candles:176,raw:65,strong:8},'FVG-29 the four samples hold 176 candles / 65 raw / 8 strong FVGs (kit audit)');
  results['FVG-29']='PASS';log('  FVG real data: '+JSON.stringify(report));
 }
 // ---- FVG-30 threshold sweep on the 4 samples is monotone (reporting; no calibration claim)
 {
  const rows=THRESHOLDS.map(th=>{let kept=0;for(const f of DATASETS){const d=load(path.join(ROOT,'samples',f));
   for(const g of adv(d,d.length-1).fvgs){if(g.strength!=='strong')continue;const c2=d[g.at-1],r2=c2.high-c2.low;if(r2>0&&(g.top-g.bottom)/r2>=th)kept++;}}return kept;});
  for(let i=1;i<rows.length;i++)assert.ok(rows[i]<=rows[i-1],'FVG-30 retained strong FVGs never grow with the threshold');
  assert.equal(rows[0],8,'FVG-30 all 8 strong FVGs pass a 0% gate');assert.equal(rows[3],8,'FVG-30 the 10% candidate keeps all 8 on these samples (too few to calibrate)');
  results['FVG-30']='PASS';log('  threshold sweep (range2): '+THRESHOLDS.map((t,i)=>t+':'+rows[i]).join(' '));
 }
 // ---- FVG-31 float-noise epsilon (owner 2026-12-19: flexible epsilon for decimal prices, never a market-sized band)
 {
  const mk=(c3low,legLow)=>{   // UP triple at 4: gap = c3low-100.0, range2 = 3.0 (decimal prices), leg ML/MH from FVG-01 with ML price overridden
   const bars=[{open:99.5,high:100.0,low:99.4,close:99.9},{open:98.6,high:101.5,low:98.5,close:101.4},{open:c3low,high:101.05,low:c3low,close:101.0}];
   const x=ctxOf('FVG-01');x.f=A.classifyFVG(...bars,4,900000);bars.forEach((b,i)=>{x.candles[2+i]=b;});
   if(legLow!==undefined)x.external.majorLow.price=legLow;
   return x;
  };
  const dec=x=>FP.projectVisibleFvgs({fvgs:[x.f],candles:x.candles,external:x.external,cursor:15,policy:FX.policy}).decisions[0];
  const exact=mk(100.3);assert.ok(exact.f.strength==='strong'&&exact.f.top-exact.f.bottom<0.3+1e-9,'FVG-31 fixture is a strong decimal gap');
  assert.ok((exact.f.top-exact.f.bottom)/3<0.1,'FVG-31 precondition: the plain float ratio is 0.0999.. (would flip without epsilon)');
  assert.equal(dec(exact).reason,'ELIGIBLE','FVG-31 an exact-10% decimal gap is eligible');
  assert.equal(dec(mk(100.2997)).reason,'GAP_TOO_SMALL','FVG-31 9.99% stays rejected: epsilon is float noise, not a market band');
  assert.equal(dec(mk(100.3,100.0+1e-13)).reason,'ELIGIBLE','FVG-31 a gap bottom touching ML within float noise is inside the leg');
  assert.equal(dec(mk(100.3,100.01)).reason,'OUTSIDE_MAJOR_PRICE','FVG-31 a band 0.01 below ML stays outside');
  const wide=FP.projectVisibleFvgs({fvgs:[exact.f],candles:exact.candles,external:exact.external,cursor:15,policy:{...FX.policy,epsilonAbs:0.01,epsilonRel:0}}).decisions[0];
  assert.equal(wide.thresholds.epsilonAbs,0.01,'FVG-31 per-instrument override is recorded in the decision');
  const tick=FP.projectVisibleFvgs({fvgs:[mk(100.2997).f],candles:mk(100.2997).candles,external:mk(100.2997).external,cursor:15,policy:{...FX.policy,tickSize:0.0001}}).decisions[0];
  assert.equal(tick.reason,'GAP_TOO_SMALL','FVG-31 tickSize 0.0001 gives 1e-7, far below a 0.0003 shortfall');
  results['FVG-31']='PASS';
 }
 // ---- FVG-32: high notional / narrow candle range must not turn price-relative epsilon into a market band
 {
  const mk=(c3low,legLow=99999.7)=>{
   const bars=[{open:99999.90,high:100000,low:99999.80,close:99999.95},
    {open:99999.95,high:100000.04,low:99999.94,close:100000.03},
    {open:100000.010,high:100000.03,low:c3low,close:100000.029}];
   const x=ctxOf('FVG-01');x.f=A.classifyFVG(...bars,4,900000);
   bars.forEach((b,i)=>{x.candles[2+i]=b;});
   x.external.majorLow.price=legLow;x.external.majorHigh.price=100000.10;
   assert.equal(x.f.strength,'strong','FVG-32 valid raw-strong triple');
   return x;
  };
  const reject=mk(100000.00999),exact=mk(100000.01);
  assert.ok(Math.abs((reject.f.top-reject.f.bottom)/0.1-0.0999)<1e-8,'FVG-32 9.99% precondition');
  assert.equal(run(FP,reject,15).decisions[0].reason,'GAP_TOO_SMALL','FVG-32 9.99% rejected at 100k price / 0.1 range');
  assert.equal(run(FP,exact,15).decisions[0].reason,'ELIGIBLE','FVG-32 exact decimal 10% accepted at 100k price');
  assert.equal(run(FP,mk(100000.01,100000.00005),15).decisions[0].reason,'OUTSIDE_MAJOR_PRICE','FVG-32 materially outside ML rejected');
  const override={...FX.policy,epsilonAbs:0.5,tickSize:1,epsilonRel:1e-4};
  assert.equal(run(FP,reject,15,{policy:override}).decisions[0].reason,'GAP_TOO_SMALL','FVG-32 override cannot turn 9.99% into eligibility');
  assert.equal(run(FP,mk(100000.01,100000.00005),15,{policy:override}).decisions[0].reason,'OUTSIDE_MAJOR_PRICE','FVG-32 override cannot widen Major price band');
  results['FVG-32']='PASS';
 }
 return results;
}
module.exports={runAll,THRESHOLDS};
if(require.main===module){
 const FP=require('../static/fvg_projection.js');
 const r=runAll(FP,{log:console.log});
 console.log(Object.entries(r).map(([k,v])=>k+' '+v).join(', '));
 console.log('test_fb2_fvg_extended PASS');
}
