'use strict';
/* Feedback 3 (engine v7.2) engine tests: docs/v7/FEEDBACK3_SPEC.md.
 *   A1-A8  Inside-Bar confirmation of MSS S+ (hand-computed OHLC, both directions, mirrors of each other)
 *   B1-B7  pullback filter delta = 2y/(x1+x2) (hand-computed swings, both directions, exact bounds, binary noise)
 *   real   owner screenshots on Bybit Spot BTCUSDT D1 (fixtures/feedback3/bybit_btcusdt_d1.json) and the new default values of the samples
 *   system prefix causality, stream == cold, checkpoint / restore mid-pending, policy mismatch / invalid policies refused
 *   mutants every mutant below re-introduces ONE failure mode of the new code and must be killed by its named case.
 * Frames: every scenario is written for Main UP (ML below price) and replayed as written ("up") and mirrored (price -> K - price,
 * high <-> low, SH <-> SL, "down"); the expected values are mirrored the same way, so the two directions are checked by one table.
 * Run: node tests/test_fb3_engine.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const ROOT=path.resolve(__dirname,'..');
const E=require('../static/engine.js'),A0=require('../static/advanced_engine.js');
const {load}=require('../scripts/live_causal_check.js');
const OPEN={deltaMin:0,deltaMax:2};
const GATE_KINDS=['major_reversal','mss_pending','mss_cancelled'];
const CASES=[];                    // [name, fn(A)] : run on the real engine and on every mutant
const add=(name,fn)=>CASES.push([name,fn]);
const mirrorBy=(K,v)=>K-v;

// ====================================================================================================================================
// A. Inside-Bar gate. Frame: Main UP, ML 110, MH 130. Mother candle M = O119 H120 L100 C112 (closes above ML: no cross).
// bar = [open,high,low,close]; want = {k: new gate events at that candle (default none), flip: Main reversed (sticky, default false),
// pend: confirm level of the pending MSS after the candle (null = none; omitted = not checked), swings: confirmed at that candle}
// ====================================================================================================================================
const ML=110,MH=130,K=400;
const M=[119,120,100,112];
const SCEN=[
 {id:'A1 direct S+ (not inside, no pending): level = ML',bars:[M,[112,125,99,105,{k:['major_reversal'],flip:true,pend:null,sp:{brokenLevel:110,majorLevel:110,confirmation:'direct_close',pendingSince:null,motherIndex:null}}]]},
 {id:'A1 first candle of the series cannot be inside',bars:[[112,125,99,105,{k:['major_reversal'],flip:true,sp:{brokenLevel:110,confirmation:'direct_close'}}]]},
 {id:'A2 inside candle closes below ML: pending, nothing changes (confirm = mother low)',bars:[M,[112,118,104,108,{k:['mss_pending'],pend:100,main:'up'}]]},
 {id:'A2 inside bar with bounds exactly equal to the mother is inside (inclusive)',bars:[M,[112,120,100,108,{k:['mss_pending'],pend:100}]]},
 {id:'A2 equality with ML on an inside bar is no cross',bars:[M,[112,118,104,110,{k:[],pend:null}]]},
 {id:'A2 children never replace the mother',bars:[M,[112,118,104,113,{k:[]}],[113,117,106,108,{k:['mss_pending'],pend:100}]]},
 {id:'A3 wick below the mother low, Close back inside the range: held (pending)',bars:[M,[112,115,105,112,{k:[]}],[112,116,97,104,{k:['mss_pending'],pend:100,main:'up'}]]},
 {id:'A3 Close exactly on the mother low is still held (equality never crosses)',bars:[M,[112,115,105,112,{k:[]}],[112,116,97,100,{k:['mss_pending'],pend:100}]]},
 {id:'A3 Close beyond the mother low on the exit candle is not held: S+ at ML (A8)',bars:[M,[112,115,105,112,{k:[]}],[112,116,97,99.5,{k:['major_reversal'],flip:true,sp:{brokenLevel:110,confirmation:'direct_close'}}]]},
 {id:'A4 pending, then a non-inside Close strictly below the confirm level: S+ at the confirm level',bars:[M,[112,118,104,108,{k:['mss_pending'],pend:100}],[108,110,95,96,{k:['major_reversal'],flip:true,pend:null,sp:{brokenLevel:100,majorLevel:110,confirmation:'inside_bar_breakout',pendingSince:1,motherIndex:0}}]]},
 {id:'A4 Close exactly on the confirm level stays pending; the next strict Close confirms',bars:[M,[112,118,104,108,{k:['mss_pending'],pend:100}],[108,110,95,100,{k:[],pend:100}],[100,111,94,99.5,{k:['major_reversal'],flip:true,sp:{brokenLevel:100,pendingSince:1}}]]},
 {id:'A5 a later range further from ML moves the confirm level (logged); union of the ranges keeps the opposite edge',bars:[M,
   [112,118,104,108,{k:['mss_pending'],pend:100}],
   [108,112,97,104,{k:[],pend:100}],
   [104,110,99,102,{k:['mss_pending'],pend:97,moved:100}],
   [102,118,101,111,{k:[],pend:97}],
   [111,112,95,96,{k:['major_reversal'],flip:true,sp:{brokenLevel:97,majorLevel:110,confirmation:'inside_bar_breakout',pendingSince:1,motherIndex:2}}]]},
 {id:'A6a opposite break with the Close back above ML cancels the pending MSS',bars:[M,[112,118,104,108,{k:['mss_pending'],pend:100}],[108,125,106,115,{k:['mss_cancelled'],pend:null,cancel:'range_broken_opposite'}]]},
 {id:'A6a / H2 high above the range but Close still below ML (above the confirm level): stays pending, no S+',bars:[M,[112,113,104,108,{k:['mss_pending'],pend:100}],[108,121,103,109,{k:[],pend:100,main:'up'}],[109,125,108,109,{k:[],pend:100,main:'up'}],[109,126,108,112,{k:['mss_cancelled'],pend:null,cancel:'range_broken_opposite'}]]},
 {id:'A6a / H3 candle leaves the range on BOTH sides and closes between the mother low and ML: pending, not S+',bars:[M,[112,113,111,112,{k:[]}],[112,121,99,105,{k:['mss_pending'],pend:100,main:'up'}]]},
 {id:'A6a an engulfing candle that closes below the confirm level is S+',bars:[M,[112,118,104,108,{k:['mss_pending'],pend:100}],[108,125,90,95,{k:['major_reversal'],flip:true,sp:{brokenLevel:100,confirmation:'inside_bar_breakout'}}]]},
 {id:'A6b a Major roll replaces ML: the pending MSS is cancelled (major_changed)',swings:{2:[['SL',1,104]],4:[['SH',3,135]]},bars:[M,[112,118,104,108,{k:['mss_pending'],pend:100}],[108,112,106,111,{k:[],pend:100}],[111,119,107,112,{k:[]}],[112,118,108,113,{k:['mss_cancelled'],pend:null,cancel:'major_changed'}]]},
 {id:'A7 Close back above ML inside the range does not end the pending MSS',bars:[M,[112,118,104,108,{k:['mss_pending'],pend:100}],[108,119,107,115,{k:[],pend:100}],[115,116,94,95,{k:['major_reversal'],flip:true,sp:{brokenLevel:100,confirmation:'inside_bar_breakout',pendingSince:1}}]]},
 {id:'A8 no Close below ML was ever held: closing below ML and the mother low is A1 (level = ML)',bars:[M,[112,118,104,113,{k:[]}],[112,119,95,98,{k:['major_reversal'],flip:true,sp:{brokenLevel:110,majorLevel:110,confirmation:'direct_close',pendingSince:null}}]]},
];
function runScenario(A,sc,dir,policy){
 const up=dir==='up',P=v=>up?v:mirrorBy(K,v),swingIndexType=t=>up?t:t==='SH'?'SL':'SH';
 const s=A.makeState(policy);
 s.external=up?{trend:'up',phase:'confirmed',majorHigh:{id:'SH-M',index:0,type:'SH',price:MH,confirmedAt:0},majorLow:{id:'SL-M',index:0,type:'SL',price:ML,confirmedAt:0},breakAt:null,breakLevel:null,pullback:null}
   :{trend:'down',phase:'confirmed',majorHigh:{id:'SH-M',index:0,type:'SH',price:P(ML),confirmedAt:0},majorLow:{id:'SL-M',index:0,type:'SL',price:P(MH),confirmedAt:0},breakAt:null,breakLevel:null,pullback:null};
 s.segmentStart=0;
 const log=[];let flip=false;
 sc.bars.forEach((raw,t)=>{
  const want=raw[4]||{},[o,h,l,c]=raw,bar=up?{open:o,high:h,low:l,close:c}:{open:P(o),high:P(l),low:P(h),close:P(c)};
  const before=s.events.length;
  const sw=(sc.swings&&sc.swings[t]||[]).map(([type,index,price])=>({id:`${swingIndexType(type)}-${index}`,index,type:swingIndexType(type),price:P(price),structConfirmedAt:t}));
  A.advance(s,t,bar,sw);
  const ev=s.events.slice(before).filter(e=>GATE_KINDS.includes(e.kind));
  const where=`${sc.id} [${dir}] candle ${t}`;
  assert.deepEqual(ev.map(e=>e.kind),want.k||[],`${where}: gate events`);
  if(want.flip!==undefined)flip=want.flip;
  assert.equal(s.external.trend,(flip?!up:up)?'up':'down',`${where}: Main`);
  if(want.main)assert.equal(s.external.trend,up?want.main:want.main==='up'?'down':'up',`${where}: Main unchanged`);
  if('pend' in want)assert.equal(s.mss.pending===null?null:(up?s.mss.pending.edge:mirrorBy(K,s.mss.pending.edge)),want.pend,`${where}: pending confirm level`);
  if(!flip&&!sc.swings){ // pending / held never changes MH or ML
   const m=up?s.external:s.external;assert.equal(up?m.majorLow.price:m.majorHigh.price,up?ML:P(ML),`${where}: ML`);assert.equal(up?m.majorHigh.price:m.majorLow.price,up?MH:P(MH),`${where}: MH`);
  }
  if(want.moved!==undefined){const e=ev.find(x=>x.kind==='mss_pending');const m=e.data.movedFrom;assert.equal(up?m:mirrorBy(K,m),want.moved,`${where}: movedFrom`);}
  if(want.cancel)assert.equal(ev.find(x=>x.kind==='mss_cancelled').data.reason,want.cancel,`${where}: cancel reason`);
  if(want.sp){const d=ev.find(x=>x.kind==='major_reversal').data,sp=want.sp;
   for(const [k,v] of Object.entries(sp))assert.equal(['brokenLevel','majorLevel'].includes(k)&&v!==null?(up?d[k]:mirrorBy(K,d[k])):d[k],v,`${where}: S+ ${k}`);
   assert.equal(d.label,'S+');assert.equal(d.direction,up?'down':'up');assert.equal(d.confirmed,true);assert.equal(d.tolerance,0);}
  log.push(ev.map(e=>e.kind));
 });
 return s;
}
for(const sc of SCEN)for(const dir of ['up','down'])for(const [pn,policy] of [['default',undefined],['open',OPEN]])
 add(`gate ${sc.id} [${dir},${pn}]`,A=>runScenario(A,sc,dir,policy));
// events read at the same candle as the S+ keep their Close-only / Major-pair contract
add('gate pending never changes MH/ML and never reaches the notification slot (kind != major_reversal)',A=>{
 const s=runScenario(A,SCEN[2],'up');assert.equal(s.external.majorLow.price,ML);assert.equal(s.external.majorHigh.price,MH);
 assert.ok(!s.events.some(e=>e.kind==='major_reversal'));assert.equal(s.events.find(e=>e.kind==='mss_pending').data.confirmed,false);
});
add('gate close-only fixtures (no high/low) have no Inside-Bar range: S+ is immediate',A=>{
 const s=A.makeState();s.external={trend:'up',phase:'confirmed',majorHigh:{id:'SH-M',index:0,type:'SH',price:130,confirmedAt:0},majorLow:{id:'SL-M',index:0,type:'SL',price:110,confirmedAt:0},breakAt:null,breakLevel:null,pullback:null};
 A.advance(s,0,{close:112});A.advance(s,1,{close:109});assert.equal(s.external.trend,'down');assert.equal(s.events.at(-1).data.confirmation,'direct_close');
});

// ====================================================================================================================================
// B. Pullback filter. Frame Main UP: level2 (SL) -> HH1 (SH) -> level1 (SL) -> HH2 (SH). pivots = [[type,price],...] alternating,
// index 2k, confirmed at 2k+1; close-only candles (the gate has nothing to hold).
// ====================================================================================================================================
function bRun(A,pivots,{dir='up',policy,Kb=1000,upto}={}){
 const up=dir==='up',P=v=>up?v:Kb-v,T=t=>up?t:t==='SH'?'SL':'SH';
 const acc=pivots.map(([t,p],k)=>({id:`${T(t)}-${2*k}`,index:2*k,type:T(t),price:P(p),structConfirmedAt:2*k+1}));
 const n=2*pivots.length+1,mid=(Math.max(...pivots.filter(x=>x[0]==='SL').map(x=>x[1]))+Math.max(...pivots.slice(0,4).filter(x=>x[0]==='SH').map(x=>x[1])))/2; // flat Close strictly between every ML and the first MH: no S+ / continuation noise
 const candles=Array.from({length:n},()=>({close:P(mid)}));
 const a=A.analysisFromAccepted(candles,acc,upto,policy);
 const un=v=>v===null||v===undefined?v:up?v:Kb-v;
 return {a,ML:un(a.external[up?'majorLow':'majorHigh']?.price),MH:un(a.external[up?'majorHigh':'majorLow']?.price),
         pulls:a.events.filter(e=>e.data&&e.data.pullback).map(e=>e.data.pullback),events:a.events};
}
const last=r=>r.pulls.at(-1);
// [name, [L2,H1,L1,H2], delta, verdict, expected ML]
const BCASES=[
 ['B1 accepted 30 %',[100,110,107,117],.3,'accepted',107],
 ['B1 accepted just above min (20.0002 %)',[100,110,107.99998,117.99998],.200002,'accepted',107.99998],
 ['B1 accepted just below max (39.9998 %)',[100,110,106.00002,116.00002],.399998,'accepted',106.00002],
 ['B2 too small 10 %',[100,110,109,119],.1,'pullback_too_small',100],
 ['B2 too small just below min (19.9998 %)',[100,110,108.00002,118.00002],.199998,'pullback_too_small',100],
 ['B2 too deep 50 %',[100,110,105,115],.5,'pullback_too_deep',100],
 ['B2 too deep just above max (40.0002 %)',[100,110,105.99998,115.99998],.400002,'pullback_too_deep',100],
 ['B6 exact lower bound 20 % is excluded',[100,110,108,118],.2,'pullback_too_small',100],
 ['B6 exact upper bound 40 % is excluded',[100,110,106,116],.4,'pullback_too_deep',100],
 // same mathematics in cents with binary noise: computed delta is 0.2/0.4 +- 1e-11, the bound still excludes (EPS 1e-9 absorbs rounding only)
 ['B6 noise: 40 % computed a hair ABOVE',[73845.8,73846.6,73846.28,73847.08],.4,'pullback_too_deep',73845.8],
 ['B6 noise: 40 % computed a hair BELOW',[73845.8,73846.9,73846.46,73847.56],.4,'pullback_too_deep',73845.8],
 ['B6 noise: 20 % computed a hair ABOVE',[73845.8,73846.6,73846.44,73847.24],.2,'pullback_too_small',73845.8],
 ['B6 noise: 20 % computed a hair BELOW',[73845.8,73846.7,73846.52,73847.42],.2,'pullback_too_small',73845.8],
];
for(const [name,[L2,H1,L1,H2],delta,verdict,ml] of BCASES)for(const dir of ['up','down'])add(`pullback ${name} [${dir}]`,A=>{
 const r=bRun(A,[['SL',L2],['SH',H1],['SL',L1],['SH',H2]],{dir,Kb:dir==='up'?1000:200000});
 const p=last(r);assert.equal(p.verdict,verdict,'verdict');assert.ok(Math.abs(p.delta-delta)<1e-8,`delta ${p.delta}`);
 assert.equal(p.selected,verdict==='accepted'?'level1':'level2');
 assert.ok(Math.abs(r.ML-ml)<1e-6,`ML ${r.ML} vs ${ml}`);assert.ok(Math.abs(r.MH-H2)<1e-6,'MH');assert.equal(r.a.external.trend,'up'===dir?'up':'down');
 assert.equal(p.min,.2);assert.equal(p.max,.4);
});
for(const dir of ['up','down']){
 add(`pullback B1 open policy {0,2} accepts a deep pullback [${dir}]`,A=>{const r=bRun(A,[['SL',100],['SH',110],['SL',105],['SH',115]],{dir,policy:OPEN});assert.equal(last(r).verdict,'accepted');assert.equal(r.ML,105);});
 add(`pullback B3 policy is adjustable: {0.4,0.6} accepts 50 % and rejects 30 % [${dir}]`,A=>{
  const pol={deltaMin:.4,deltaMax:.6};
  assert.equal(bRun(A,[['SL',100],['SH',110],['SL',105],['SH',115]],{dir,policy:pol}).ML,105);
  assert.equal(bRun(A,[['SL',100],['SH',110],['SL',107],['SH',117]],{dir,policy:pol}).ML,100);
 });
 add(`pullback B4 level1 below level2 (LL, no push wave) keeps level1 [${dir}]`,A=>{
  // a=100 b=120 c=110 d=130 -> Main UP, then LL e=96 and HH f=140: delta would be 2*(130-96)/((130-110)+(140-96))=1.06 blindly
  const r=bRun(A,[['SL',100],['SH',120],['SL',110],['SH',130],['SL',96],['SH',140]],{dir});
  assert.equal(last(r).verdict,'not_a_staircase');assert.equal(last(r).delta,null);assert.equal(r.ML,96);assert.equal(r.MH,140);
 });
 add(`pullback B4 HH1 not above level1 (no pullback between them) keeps level1 [${dir}]`,A=>{
  // SL a=100, SH b=105, SL c=108 (an Inside Bar hid the turn), SH d=115: y would be negative
  const r=bRun(A,[['SL',100],['SH',105],['SL',108],['SH',115]],{dir});
  assert.equal(last(r).verdict,'not_a_staircase');assert.equal(r.ML,108);
 });
 add(`pullback B4 HH2 not above HH1 keeps level1 [${dir}]`,A=>{
  const base=A.analysisFromAccepted([{close:1},{close:1},{close:1},{close:1},{close:1}],[],undefined);assert.ok(base);
  // assessPullback is pure: edge below the earlier top
  const h=[{id:'a',type:'SL',price:100},{id:'b',type:'SH',price:120},{id:'c',type:'SL',price:110},{id:'d',type:'SH',price:118}];
  assert.equal(A.assessPullback(h,h[3],A.normalizePolicy()).verdict,'not_a_staircase');
  assert.equal(A.assessPullback(h.map(p=>({...p,type:p.type==='SH'?'SL':'SH',price:400-p.price})),{...h[3],type:'SL',price:400-118},A.normalizePolicy()).verdict,'not_a_staircase');
 });
 add(`pullback B5 fewer than four swings: delta undefined, level1 [${dir}]`,A=>{
  const r=bRun(A,[['SH',120],['SL',100],['SH',130],['SL',105]],{dir});
  assert.equal(last(r).verdict,'not_enough_swings');assert.equal(last(r).delta,null);assert.equal(r.ML,100);assert.equal(r.MH,130);
 });
 add(`pullback B7 every later roll is evaluated again, one step back only [${dir}]`,A=>{
  // roll 1 (init) d=.3 accepted: ML 107; roll 2: e=112 f=127: x1=117-107=10, y=117-112=5, x2=127-112=15 -> .4 exactly -> level2 = 107
  const r=bRun(A,[['SL',100],['SH',110],['SL',107],['SH',117],['SL',112],['SH',127]],{dir});
  assert.deepEqual(r.pulls.map(p=>p.verdict),['accepted','pullback_too_deep']);
  assert.equal(dir==='up'?r.pulls[1].level2.price:1000-r.pulls[1].level2.price,107);assert.equal(r.ML,107);assert.equal(r.MH,127);
  // the earlier decision is never rewritten: the same series cut right after roll 1 shows ML 107 at that candle
  const first=bRun(A,[['SL',100],['SH',110],['SL',107],['SH',117],['SL',112],['SH',127]],{dir,upto:7});
  assert.equal(first.ML,107);assert.deepEqual(first.events,r.events.filter(e=>e.at<=7));
 });
 add(`pullback B7 changing min/max re-evaluates the whole series from candle 0 [${dir}]`,A=>{
  const piv=[['SL',100],['SH',110],['SL',107],['SH',117],['SL',112],['SH',127]];
  const strict=bRun(A,piv,{dir,policy:{deltaMin:.35,deltaMax:.9}}),def=bRun(A,piv,{dir});
  assert.equal(def.events[0].data.pullback.selected,'level1');assert.equal(strict.events[0].data.pullback.selected,'level2');
  assert.equal(def.events[0].at,strict.events[0].at);assert.notEqual(def.ML,strict.ML);
 });
}
add('pullback delta formula: 2y/(x1+x2) with the slide quantities',A=>{
 const r=bRun(A,[['SL',100],['SH',120],['SL',110],['SH',130]],{});const p=last(r);
 assert.deepEqual([p.x1,p.y,p.x2],[20,10,20]);assert.equal(p.delta,.5);assert.equal(p.level1.price,110);assert.equal(p.level2.price,100);assert.equal(p.top.price,120);
});
add('pullback default policy is 20 % / 40 % and frozen; analysis reports it',A=>{
 assert.deepEqual({...A.DEFAULT_POLICY},{deltaMin:.2,deltaMax:.4});assert.ok(Object.isFrozen(A.DEFAULT_POLICY));
 assert.deepEqual(A.normalizePolicy(),{deltaMin:.2,deltaMax:.4});assert.deepEqual(A.normalizePolicy(null),{deltaMin:.2,deltaMax:.4});
 assert.deepEqual(A.normalizePolicy({deltaMin:.3}),{deltaMin:.3,deltaMax:.4});assert.deepEqual(A.normalizePolicy({deltaMax:.9}),{deltaMin:.2,deltaMax:.9});
 const a=A.analysisFromAccepted([{close:1}],[]);assert.equal(a.policy.deltaMin,.2);assert.equal(a.policy.deltaMax,.4);
 const b=A.analysisFromAccepted([{close:1}],[],undefined,OPEN);assert.equal(b.policy.deltaMin,0);assert.equal(b.policy.deltaMax,2);
});
add('policy invalid values are refused by every entry point',A=>{
 const bad=[{deltaMin:-.01,deltaMax:.4},{deltaMin:.4,deltaMax:.4},{deltaMin:.5,deltaMax:.4},{deltaMin:0,deltaMax:2.0001},{deltaMin:0,deltaMax:3},{deltaMin:NaN,deltaMax:.4},
  {deltaMin:.2,deltaMax:Infinity},{deltaMin:'0.2',deltaMax:.4},{deltaMin:.2,deltaMax:'0.4'},{deltaMax:.1},{deltaMin:.9},[],'x',7,true,{deltaMin:null,deltaMax:null}];
 for(const p of bad){
  assert.throws(()=>A.normalizePolicy(p),Error,JSON.stringify(p));assert.throws(()=>A.makeState(p),Error,'makeState '+JSON.stringify(p));
  assert.throws(()=>A.createStream(p),Error,'createStream '+JSON.stringify(p));assert.throws(()=>A.analysisFromAccepted([{close:1}],[],undefined,p),Error,'analysisFromAccepted '+JSON.stringify(p));
 }
 for(const ok of [{deltaMin:0,deltaMax:2},{deltaMin:0,deltaMax:.0001},{deltaMin:1.999,deltaMax:2},{deltaMin:.2,deltaMax:.4},undefined,null,{}])A.normalizePolicy(ok);
});

// ---------------------------------------------------------------------------------------------------------------------------------
// real data: owner screenshots (Bybit Spot BTCUSDT D1) and recorded defaults of the approved samples
// ---------------------------------------------------------------------------------------------------------------------------------
const fx=JSON.parse(fs.readFileSync(path.join(ROOT,'fixtures/feedback3/bybit_btcusdt_d1.json'),'utf8'));
const BYB=fx.rows.map(([d,o,h,l,c])=>({time:d+'T00:00:00.000Z',open_ms:Date.parse(d+'T00:00:00Z'),close_ms:Date.parse(d+'T00:00:00Z')+864e5,open:o,high:h,low:l,close:c}));
const at=d=>{const i=BYB.findIndex(c=>c.time.startsWith(d));assert.ok(i>=0,d);return i;};
const advAt=(A,d,policy)=>{const t=at(d);return A.analyzeAdvancedPrefix(BYB,t,E.analyzePrefix(BYB,t),policy);};
add('real fixture: public Bybit data, 2025-06-01 .. 2026-11-05, 523 closed D1 candles',()=>{
 assert.match(fx.source,/Bybit Spot BTCUSDT D1/);assert.equal(fx.count,523);assert.equal(BYB.length,523);assert.equal(fx.first,'2025-06-01');assert.equal(fx.last,'2026-11-05');
 for(const c of BYB){assert.ok(c.high>=Math.max(c.open,c.close)&&c.low<=Math.min(c.open,c.close));}
 for(let i=1;i<BYB.length;i++)assert.equal(BYB[i].open_ms,BYB[i-1].close_ms,'contiguous days');
});
for(const [pn,policy] of [['default',undefined],['open',OPEN]]){
 add(`real example 1 slide 2 (2026-10-07): Main UP, MH unknown, ML 74961.2 [${pn}]`,A=>{
  const x=advAt(A,'2026-10-07',policy).external;assert.equal(x.trend,'up');assert.equal(x.majorHigh,null);assert.equal(x.majorLow.price,74961.2);assert.equal(x.phase,'awaiting_major_high');
 });
 add(`real example 1 slide 3 (2026-10-08): MH 87401.9, ML 80129.3 (delta 25.5 %, accepted) [${pn}]`,A=>{
  const a=advAt(A,'2026-10-08',policy),x=a.external;assert.equal(x.trend,'up');assert.equal(x.majorHigh.price,87401.9);assert.equal(x.majorLow.price,80129.3);
  const p=a.events.find(e=>e.kind==='major_updated'&&e.at===at('2026-10-08')).data.pullback;
  assert.deepEqual([p.level2.price,p.top.price,p.level1.price],[74961.2,81950,80129.3]);assert.equal(p.verdict,'accepted');assert.ok(Math.abs(p.delta-.2553)<5e-4);
 });
 add(`real example 1 slide 4 (2026-10-29, Close 77984.2 < ML 80129.3): S+ DOWN on that candle at 80129.3, direct [${pn}]`,A=>{
  const t=at('2026-10-29');assert.equal(BYB[t].close,77984.2);
  assert.equal(advAt(A,'2026-10-28',policy).external.trend,'up');
  const a=advAt(A,'2026-10-29',policy),s=a.events.find(e=>e.kind==='major_reversal'&&e.at===t);assert.ok(s,'S+ at 2026-10-29');
  assert.equal(a.external.trend,'down');assert.equal(s.data.direction,'down');assert.equal(s.data.brokenLevel,80129.3);assert.equal(s.data.majorLevel,80129.3);
  assert.equal(s.data.confirmation,'direct_close');assert.equal(s.data.pendingSince,null);assert.equal(s.data.close,77984.2);assert.equal(a.external.majorHigh.price,87401.9);
 });
 add(`real example 2 (slides 5-7): MH 126195.5 / ML 108611.9 on 2025-10-07, B4 keeps level1 although blind delta is 72.8 % [${pn}]`,A=>{
  const a=advAt(A,'2025-10-07',policy);assert.equal(a.external.majorHigh.price,126195.5);assert.equal(a.external.majorLow.price,108611.9);
  const p=a.events.find(e=>e.kind==='major_updated'&&e.at===at('2025-10-07')).data.pullback;
  assert.equal(p.verdict,'not_a_staircase');assert.deepEqual([p.level2.price,p.top.price,p.level1.price],[109958.2,117911.7,108611.9]);
  const blind=2*(117911.7-108611.9)/((117911.7-109958.2)+(126195.5-108611.9));assert.ok(Math.abs(blind-.728)<2e-3,'the blind figure the spec quotes');
 });
 add(`real example 2: pending on 2025-10-16 (Close 108182.3), still UP on 2025-11-03, S+ DOWN on 2025-11-04 (Close 101491.7) at 102329.5 [${pn}]`,A=>{
  const t16=at('2025-10-16'),t04=at('2025-11-04');assert.equal(BYB[t16].close,108182.3);assert.equal(BYB[t04].close,101491.7);
  assert.equal(advAt(A,'2025-10-15',policy).mss.pending,null);
  const a=advAt(A,'2025-10-16',policy),pe=a.events.find(e=>e.kind==='mss_pending');
  assert.equal(pe.at,t16);assert.equal(a.external.trend,'up');assert.equal(a.mss.pending.edge,102329.5);assert.equal(pe.data.confirmLevel,102329.5);assert.equal(pe.data.majorLevel,108611.9);
  assert.equal(a.external.majorLow.price,108611.9);assert.ok(!a.events.some(e=>e.kind==='major_reversal'&&e.at>=t16));
  const b=advAt(A,'2025-11-03',policy);assert.equal(b.external.trend,'up');assert.equal(b.mss.pending.edge,102329.5);assert.equal(BYB[at('2025-11-03')].close<108611.9,true,'Close below ML on 11-03 yet held');
  const c=advAt(A,'2025-11-04',policy),s=c.events.find(e=>e.kind==='major_reversal'&&e.at===t04);
  assert.equal(c.external.trend,'down');assert.equal(s.data.brokenLevel,102329.5);assert.equal(s.data.majorLevel,108611.9);assert.equal(s.data.confirmation,'inside_bar_breakout');
  assert.equal(s.data.pendingSince,t16);assert.equal(BYB[s.data.motherIndex].low,102329.5);assert.equal(BYB[s.data.motherIndex].time.slice(0,10),'2025-10-10');assert.equal(c.mss.pending,null);
 });
}
// recorded values (DEFAULT policy 20-40 %) of the four approved samples; [at, kind, label, MH, ML] of the Major timeline
const SAMPLES=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv','normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];
const timeline=(A,rows,policy)=>{const a=A.analyzeAdvancedPrefix(rows,rows.length-1,E.analyzePrefix(rows,rows.length-1),policy);
 return {final:[a.external.trend,a.external.majorHigh?.id??null,a.external.majorHigh?.price??null,a.external.majorLow?.id??null,a.external.majorLow?.price??null],
  tl:a.events.filter(e=>['major_established','major_updated','major_reversal','mss_pending','mss_cancelled'].includes(e.kind)).map(e=>[e.at,e.kind,e.data.label??null,e.data.majorHigh??null,e.data.majorLow??null,e.data.brokenLevel??null])};};
const RECORDED={ // generated from the engine and read against docs/v7/FEEDBACK3_SPEC.md; XAU48 is the spec's own number (delta 43.6 % at index 35)
 'BTCUSD_M15_sample.csv':{final:['up','SH-33',74085.4,'SL-25',73510.5],tl:[[18,'major_established',null,73795.4,73245,null],[23,'major_updated',null,73845.8,73245,null],[30,'major_updated',null,73950,73440.5,null],[34,'major_updated',null,74085.4,73510.5,null]]},
 'XAUUSD_M15_10Hours.csv':{final:['up','SH-38',4004.4,'SL-33',3976.1],tl:[[9,'major_established',null,4013.7,4006.1,null],[13,'major_updated',null,4013.7,3995.8,null],[18,'major_updated',null,4013.4,3991.1,null],[23,'major_updated',null,4001.5,3991,null],[25,'major_updated',null,3996.5,3990.7,null],[27,'major_updated',null,3996.5,3990.6,null],[34,'major_updated',null,3996.4,3976.1,null],[37,'major_reversal','S+',null,null,3996.4],[39,'major_updated',null,4004.4,3976.1,null]]},
 'normalized/BTCUSD_M15_12h_2025-06-18_UTC.json':{final:['up','SH-33',105348.75,'SL-30',103837.75],tl:[[22,'major_established',null,105336.17,104191.62,null],[31,'major_updated',null,105159.7,103837.75,null],[33,'major_reversal','S+',null,null,105159.7],[35,'major_updated',null,105348.75,103837.75,null]]},
 // XAU48 differs from the owner's earlier annotation (MH 3396.648 / ML 3373.545, Main DOWN) because delta = 43.6 % > 40 % at index 35: ML = SL-27 3378.745,
 // Close 3382.348 at index 37 is above it, no S+, Main stays UP. The earlier values are reproduced with the filter open (tests/test_major_selection.js).
 'normalized/XAUUSD_M15_12h_2025-06-18_UTC.json':{final:['up','SH-34',3396.648,'SL-27',3378.745],tl:[[27,'major_established',null,3388.205,3375.248,null],[30,'major_reversal','S+',null,null,3388.205],[31,'major_updated',null,3389.645,3375.248,null],[35,'major_updated',null,3396.648,3378.745,null]]},
};
for(const f of SAMPLES)add(`recorded default values: ${f}`,A=>{
 const rows=load(path.join(ROOT,'samples',f));assert.deepEqual(timeline(A,rows,undefined),RECORDED[f]);
});
add('XAU48 differs from the owner annotation only through delta = 43.6 %; open policy reproduces the annotation',A=>{
 const rows=load(path.join(ROOT,'samples/normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'));
 const def=A.analyzeAdvancedPrefix(rows,35,E.analyzePrefix(rows,35)),p=def.events.find(e=>e.kind==='major_updated'&&e.at===35).data.pullback;
 assert.ok(Math.abs(p.delta-.4364)<5e-4);assert.equal(p.verdict,'pullback_too_deep');assert.equal(def.external.majorLow.price,3378.745);
 const d37=A.analyzeAdvancedPrefix(rows,37,E.analyzePrefix(rows,37));assert.equal(d37.external.trend,'up');assert.ok(!d37.events.some(e=>e.at===37&&e.kind==='major_reversal'));
 const open=A.analyzeAdvancedPrefix(rows,47,E.analyzePrefix(rows,47),OPEN);assert.deepEqual([open.external.trend,open.external.majorHigh.price,open.external.majorLow.price],['down',3396.648,3373.545]);
});

// ---------------------------------------------------------------------------------------------------------------------------------
// system properties
// ---------------------------------------------------------------------------------------------------------------------------------
function rng(seed){let x=seed>>>0;return()=>{x^=x<<13;x^=x>>>17;x^=x<<5;return(x>>>0)/4294967296;};}
function synth(seed,n){ // deterministic random walk with inside bars and wide candles
 const r=rng(seed);let p=100;const out=[];
 for(let i=0;i<n;i++){
  const o=Math.round(p*100)/100,m=i%9===5||i%9===6;
  const mother=out[i-(i%9===6?1:i%9===5?0:0)];
  let c=Math.round((o+(r()-.5)*(m?.8:5)+(Math.floor(i/40)%2?-.15:.15))*100)/100,h=Math.round((Math.max(o,c)+r()*(m?.2:2.2))*100)/100,l=Math.round((Math.min(o,c)-r()*(m?.2:2.2))*100)/100;
  if(m&&out.length&&out[i-1]){const q=out[i-1];h=Math.min(h,q.high);l=Math.max(l,q.low);c=Math.min(Math.max(c,l),h);}
  out.push({time:new Date(Date.UTC(2026,0,1)+i*864e5).toISOString(),open_ms:Date.UTC(2026,0,1)+i*864e5,close_ms:Date.UTC(2026,0,1)+(i+1)*864e5,open:o,high:Math.max(h,o,c),low:Math.min(l,o,c),close:c});
  p=c;
 }
 return out;
}
const SERIES=[['bybit',BYB],...[11,23,37,41,59,71].map(s=>['synth'+s,synth(s,260)])];
const cold=(A,rows,t,policy)=>A.analyzeAdvancedPrefix(rows,t,E.analyzePrefix(rows,t),policy);
const view=a=>JSON.stringify({events:a.events,external:a.external,internal:a.internal,mss:a.mss,roleChanges:a.roleChanges,fvgs:a.fvgs});
for(const [pn,policy] of [['default',undefined],['open',OPEN]]){
 add(`prefix causality: every prefix equals the final run cut at that candle (events, Major, pending), no future pivot [${pn}]`,A=>{
  let pend=0;
  for(const [name,rows] of SERIES){
   const full=cold(A,rows,rows.length-1,policy);
   for(let t=30;t<rows.length;t+=(name==='bybit'?3:7)){
    const a=cold(A,rows,t,policy);
    assert.deepEqual(a.events,full.events.filter(e=>e.at<=t),`${name} events @${t}`);
    assert.deepEqual(a.roleChanges,full.roleChanges.filter(e=>e.at<=t),`${name} roles @${t}`);
    for(const p of [a.external.majorHigh,a.external.majorLow])if(p)assert.ok(p.confirmedAt<=t,`${name} future Major @${t}`);
    if(a.mss.pending)assert.ok(a.mss.pending.at<=t&&a.mss.pending.motherIndex<t),pend++;
    // pending knowledge equals what the events up to t say
    const ev=full.events.filter(e=>e.at<=t&&['mss_pending','mss_cancelled','major_reversal'].includes(e.kind));
    const lastGate=ev.at(-1);assert.equal(Boolean(a.mss.pending),Boolean(lastGate&&lastGate.kind==='mss_pending'),`${name} pending flag @${t}`);
   }
  }
  assert.ok(pend>0,'the series really contain pending MSS');
 });
 add(`stream == cold at every candle (events, Major, Internal, pending, ledgers) [${pn}]`,A=>{
  for(const [name,rows] of SERIES){
   const st=A.createStream(policy);let head;
   rows.forEach((c,t)=>{head=st.append(c);if(t%5===0||t===rows.length-1){assert.equal(view(head.advanced),view(cold(A,rows,t,policy)),`${name} stream != cold @${t}`);}});
   assert.equal(JSON.stringify(head.advanced.events),JSON.stringify(cold(A,rows,rows.length-1,policy).events));
  }
 });
 add(`checkpoint / restore in the middle of a pending MSS continues exactly like the uninterrupted stream [${pn}]`,A=>{
  const rows=BYB,mid=at('2025-10-20'),st=A.createStream(policy);
  rows.slice(0,mid+1).forEach(c=>st.append(c));
  assert.ok(st.current().advanced.mss.pending,'pending at the checkpoint');
  const snap=JSON.parse(JSON.stringify(st.snapshot()));
  const r=A.restoreStream(snap,rows.slice(0,mid+1),policy);
  assert.ok(r.current().advanced.mss.pending,'pending survives the checkpoint');assert.equal(r.current().advanced.mss.pending.edge,st.current().advanced.mss.pending.edge);
  const whole=A.createStream(policy);rows.forEach(c=>whole.append(c));
  let h;for(const c of rows.slice(mid+1))h=r.append(c);
  assert.equal(view(h.advanced),view(whole.current().advanced));
  assert.equal(h.advanced.events.find(e=>e.kind==='major_reversal'&&e.at===at('2025-11-04')).data.brokenLevel,102329.5);
  // restore without a policy argument takes the checkpoint's own policy
  const r2=A.restoreStream(snap,rows.slice(0,mid+1));let h2;for(const c of rows.slice(mid+1))h2=r2.append(c);assert.equal(view(h2.advanced),view(whole.current().advanced));
 });
}
add('checkpoint refused when the structure policy differs from the one it was computed with',A=>{
 const rows=BYB.slice(0,200),st=A.createStream();rows.forEach(c=>st.append(c));const snap=JSON.parse(JSON.stringify(st.snapshot()));
 assert.throws(()=>A.restoreStream(snap,rows,OPEN),/policy/i);assert.throws(()=>A.restoreStream(snap,rows,{deltaMin:.2,deltaMax:.5}),/policy/i);
 assert.throws(()=>A.restoreStream(snap,rows,{deltaMin:.5,deltaMax:.4}),Error);
 A.restoreStream(snap,rows,{deltaMin:.2,deltaMax:.4});A.restoreStream(snap,rows);
 const so=A.createStream(OPEN);rows.forEach(c=>so.append(c));const sn=JSON.parse(JSON.stringify(so.snapshot()));assert.throws(()=>A.restoreStream(sn,rows,{deltaMin:.2,deltaMax:.4}),/policy/i);
 assert.equal(A.restoreStream(sn,rows,OPEN).current().advanced.policy.deltaMin,0);assert.equal(A.restoreStream(sn,rows).current().advanced.policy.deltaMax,2,'no policy argument: the checkpoint keeps its own');
 assert.equal(A.ENGINE_VERSION,'v7.2');
});
add('gate: S+ events keep the Close-only contract (strict Close beyond the level that was broken, tolerance 0)',A=>{
 for(const [name,rows] of SERIES)for(const policy of [undefined,OPEN]){
  const a=cold(A,rows,rows.length-1,policy);
  for(const e of a.events.filter(e=>e.kind==='major_reversal')){
   const d=e.data;assert.equal(d.confirmed,true);assert.equal(d.tolerance,0);assert.ok(d.direction==='up'?d.close>d.brokenLevel:d.close<d.brokenLevel,`${name}@${e.at} strict`);
   assert.equal(rows[e.at].close,d.close);
   if(d.confirmation==='direct_close')assert.equal(d.brokenLevel,d.majorLevel);
   else{assert.ok(d.direction==='up'?d.brokenLevel>d.majorLevel:d.brokenLevel<d.majorLevel,'confirm level beyond ML');assert.ok(d.pendingSince<e.at&&d.motherIndex<e.at);
        assert.ok(a.events.some(x=>x.kind==='mss_pending'&&x.at===d.pendingSince),'pending announced');}
  }
 }
});

// ====================================================================================================================================
// run on the real engine
// ====================================================================================================================================
let failed=0;const results=new Map();
function runAll(A,only){const res=new Map();for(const [n,fn] of CASES){if(only&&!n.startsWith(only))continue;try{fn(A);res.set(n,null);}catch(e){res.set(n,e);}}return res;}
const real=runAll(A0);
for(const [n,e] of real)if(e){failed++;console.error('FAIL',n,'::',String(e.message).split('\n').slice(0,6).join(' | '));}
assert.equal(failed,0,`${failed} of ${CASES.length} cases failed on the real engine`);
console.log(`PASS ${CASES.length} engine cases (A1-A8 x 2 directions x 2 policies, B1-B7, real examples, system properties)`);

// ====================================================================================================================================
// mutants: in-memory copies of static/advanced_engine.js, each with ONE change
// ====================================================================================================================================
const SRC=fs.readFileSync(path.join(ROOT,'static/advanced_engine.js'),'utf8').replace(/\r\n/g,'\n');
function loadMutant(edits){
 let src=SRC;for(const [from,to] of edits){assert.ok(src.includes(from),`mutant pattern not found (engine changed?): ${from}`);src=src.replace(from,to);}
 const file=path.join(ROOT,'static','advanced_engine.mutant.js'),m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(path.dirname(file));m._compile(src,file);return m.exports;
}
const MUTANTS=[
 ['gate off: a Close beyond ML is always an immediate S+',[["if(crossed&&holder){","if(false&&holder){"]],'gate A2 inside candle closes below ML'],
 ['inside test exclusive instead of inclusive',[["bar.high<=r.high&&bar.low>=r.low","bar.high<r.high&&bar.low>r.low"]],'gate A2 inside bar with bounds exactly equal'],
 ['confirm level is ML instead of the mother edge',[["const edge=near(holder);","const edge=major.price;"]],'gate A4 pending, then a non-inside Close'],
 ['equality confirms (Close == confirm level is S+)',[["const beyond=(v,edge)=>down?v<edge-MSS_TOLERANCE:v>edge+MSS_TOLERANCE;","const beyond=(v,edge)=>down?v<=edge-MSS_TOLERANCE:v>=edge+MSS_TOLERANCE;"]],'gate A4 Close exactly on the confirm level'],
 ['an inside bar closing back above ML ends the pending MSS (A7)',[[" if(inside)return false;\n if(p&&"," if(inside){if(p&&!crossed)cancelPending(s,at,'range_broken_opposite');return false;}\n if(p&&"]],'gate A7'],
 ['old A6: opposite wick cancels even while the Close is still below ML',[["if(!crossed&&escaped({high:p.rangeHigh,low:p.rangeLow}))","if(escaped({high:p.rangeHigh,low:p.rangeLow}))"]],'gate A6a / H2'],
 ['old A3: a candle that left the range through the opposite wick is not held',[["const holder=inside?range:broken&&!beyond(close,near(broken))?broken:null;","const holder=inside?range:broken&&!escaped(broken)&&!beyond(close,near(broken))?broken:null;"]],'gate A6a / H3'],
 ['opposite break never cancels the pending MSS',[["cancelPending(s,at,'range_broken_opposite');\n  return false;","0;\n  return false;"]],'gate A6a opposite break with the Close back above ML'],
 ['confirm level never moves further from ML (A5)',[["const moved=p&&beyond(edge,p.edge)?p.edge:null;","const moved=null;"]],'gate A5'],
 ['pending range is the last range instead of the union (A5)',[["rangeHigh:Math.max(p.rangeHigh,holder.high)","rangeHigh:holder.high"]],'gate A5'],
 ['S+ level after a pending MSS is ML, not the confirm level',[["const brokenLevel=p?p.edge:major.price","const brokenLevel=major.price"]],'gate A4 pending, then a non-inside Close'],
 ['S+ audit fields: confirmation kind lost',[["confirmation:p?'inside_bar_breakout':'direct_close'","confirmation:'direct_close'"]],'gate A4 pending, then a non-inside Close'],
 ['children replace the mother (range follows the newest inside bar)',[["if(fits(s.range))return {inside:true,range:s.range,broken:null};","if(fits(s.range)){const q=s.closed[at-1];s.range={mother:at-1,high:q.high,low:q.low};return {inside:true,range:s.range,broken:null};}"]],'gate A2 children never replace the mother'],
 ['a Major roll no longer cancels the pending MSS (A6b)',[["if(wait&&(wait.direction","if(false&&(wait.direction"]],'gate A6b'],
 ['pullback: lower bound inclusive (20 % accepted)',[["delta-policy.deltaMin<=DELTA_EPS?","delta-policy.deltaMin<-DELTA_EPS?"]],'pullback B6 exact lower bound'],
 ['pullback: upper bound inclusive (40 % accepted)',[["policy.deltaMax-delta<=DELTA_EPS?","policy.deltaMax-delta<-DELTA_EPS?"]],'pullback B6 exact upper bound'],
 ['pullback: no rounding epsilon',[["DELTA_EPS=1e-9","DELTA_EPS=0"]],'pullback B6 noise'],
 ['pullback: rejected pullback still keeps level1',[["selected:verdict==='accepted'?'level1':'level2'","selected:'level1'"]],'pullback B2 too deep 50 %'],
 ['pullback: default band 20-50 %',[["deltaMin:.2,deltaMax:.4","deltaMin:.2,deltaMax:.5"]],'pullback default policy is 20 % / 40 %'],
 ['pullback: staircase check on level1 vs level2 dropped (B4)',[["sign*(l1.price-l2.price)>0&&","true&&"]],'pullback B4 level1 below level2'],
 ['pullback: pullback-exists check dropped (B4, HH1 vs level1)',[["&&sign*(top.price-l1.price)>0))","))"]],'pullback B4 HH1 not above level1'],
 ['pullback: HH2 above HH1 check dropped (B4)',[["&&sign*(edge.price-top.price)>0&&","&&"]],'pullback B4 HH2 not above HH1'],
 ['pullback: fewer than four swings computed anyway',[["if(!top||!l2)return {...base,verdict:'not_enough_swings',selected:'level1'};","if(!top)return {...base,verdict:'not_enough_swings',selected:'level1'};"]],'pullback B5'],
 ['pullback: mirrored direction uses the Main UP sign',[["sign=up?1:-1","sign=1"]],'pullback B1 accepted 30 % [down]'],
 ['pullback: x2 measured from level2',[["x2=sign*(edge.price-l1.price)","x2=sign*(edge.price-l2.price)"]],'pullback delta formula'],
 ['policy: max limit raised above 200 %',[["b<=DELTA_LIMIT","b<=9"]],'policy invalid values'],
 ['policy: min may be negative',[["a>=0&&a<b","a>-1&&a<b"]],'policy invalid values'],
 ['policy: min == max allowed',[["a>=0&&a<b","a>=0&&a<=b"]],'policy invalid values'],
 ['checkpoint: policy mismatch accepted',[["if(kept.deltaMin!==want.deltaMin||kept.deltaMax!==want.deltaMax)throw","if(false)throw"]],'checkpoint refused when the structure policy differs'],
 ['pullback evaluated only at initialization, never at a roll (B7)',[["const pullback=assessPullback(s.history,p,s.policy);\n const opposite=pullback?pick(s.history,pullback):null;\n const keep","const pullback=null;\n const opposite=latest(s.history,up?'SL':'SH');\n const keep"]],'pullback B7 every later roll'],
];
let killed=0;
for(const [name,edits,mustFail] of MUTANTS){
 const M=loadMutant(edits),res=runAll(M,mustFail);   // the named case(s) only: a mutant must be killed by what is written down for it
 const failedNames=[...res].filter(([,e])=>e).map(([n])=>n);
 assert.ok(res.size>0,`named case "${mustFail}" does not exist`);
 assert.ok(failedNames.length>0,`MUTANT SURVIVED the named case "${mustFail}": ${name}`);
 killed++;console.log(`  killed: ${name}  <- ${failedNames.find(n=>n.startsWith(mustFail)).slice(0,90)}`);
}
console.log(`test_fb3_engine PASS: ${CASES.length} cases, ${killed}/${MUTANTS.length} mutants killed by their named case`);
