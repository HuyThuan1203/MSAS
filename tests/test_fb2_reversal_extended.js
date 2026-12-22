'use strict';
/* Feedback 2 REV-11..20 + preservation oracles for static/reversal_projection.js (policy fb2-major-slot-v1).
 * Expectations are hand-specified here or derived from an oracle that does NOT use the module under test (Main-trend flips of the
 * cold engine prefixes). `runAll(P)` is reused by tests/test_fb2_mutants.js, which proves each rule is really tested.
 * Run: node tests/test_fb2_reversal_extended.js
 */
const assert=require('node:assert/strict'),path=require('node:path');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const {load}=require('../scripts/live_causal_check.js');
const F=require('./test_fb_fixtures.js');
const ROOT=path.resolve(__dirname,'..');
const DATASETS=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv','normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];
// Feedback 3: pins the V7.1 Major selection on hand-built fixtures -> run with the pullback filter open (deltaMin 0, deltaMax 2 = V7.1);
// the Inside-Bar gate stays on. Expectations are unchanged.
const OPEN={deltaMin:0,deltaMax:2};
const adv=(rows,t)=>A.analyzeAdvancedPrefix(rows,t,E.analyzePrefix(rows,t),OPEN);
const clone=v=>JSON.parse(JSON.stringify(v));
const deepFreeze=v=>{if(v&&typeof v==='object'){Object.freeze(v);Object.values(v).forEach(deepFreeze);}return v;};
// valid S+ payload template (Main UP -> DOWN: Close 97 < broken Major Low 98 of pivot SL-6)
const SPLUS={id:'major_reversal:12:1',at:12,kind:'major_reversal',layer:'external',
 data:{label:'S+',direction:'down',close:97,brokenLevel:98,retainedLevel:118,majorPivotId:'SL-6',confirmed:true,tolerance:0}};
const SPLUS_UP={id:'major_reversal:15:4',at:15,kind:'major_reversal',layer:'external',
 data:{label:'S+',direction:'up',close:119,brokenLevel:118,retainedLevel:98,majorPivotId:'SH-9',confirmed:true,tolerance:0}};
const variant=(base,patch,id)=>{const e=clone(base);if(id)e.id=id;for(const [k,v] of Object.entries(patch)){
 if(k.startsWith('data.')){if(v===undefined)delete e.data[k.slice(5)];else e.data[k.slice(5)]=v;}else if(v===undefined)delete e[k];else e[k]=v;}return e;};

function runAll(P,{log=()=>{}}={}){
 const sel=P.selectActiveReversal,note=P.primaryNotification,results={};

 // ---- REV-11 continuation (Main keeps its direction, Close beyond MH / ML but NO reversal): nothing may occupy the slot
 {
  const up=[...F.breakDown.slice(0,11),F.bar(11,109,120,108,119.5),F.bar(12,119.5,121,118,120.5)];
  for(const [name,rows] of [['up',up],['down',F.mirror(up)]]){
   const ev=adv(rows,rows.length-1).events;
   assert.ok(ev.some(e=>e.kind==='major_continuation'),`REV-11 ${name}: fixture really continues`);
   assert.ok(!ev.some(e=>e.kind==='major_reversal'),`REV-11 ${name}: and does not reverse`);
   for(let t=0;t<rows.length;t++)assert.equal(sel(adv(rows,t).events,t+1).active,null,`REV-11 ${name} slot empty @${t}`);
  }
  results['REV-11']='PASS';
 }
 // ---- REV-12 unknown / null Major: no slot while Main is UNKNOWN or a Major level is null (pending after S+)
 {
  const rows=F.upDownUp;
  for(let t=0;t<10;t++){const a=adv(rows,t);assert.equal(a.external.trend,'unknown',`REV-12 trend unknown @${t}`);assert.equal(sel(a.events,t+1).active,null,`REV-12 @${t}`);}
  const w=F.whipsaw,a13=adv(w,13);
  assert.equal(a13.external.majorHigh,null);assert.equal(a13.external.majorLow,null);
  assert.equal(sel(a13.events,14).active.id,'major_reversal:13:2','REV-12 null MH/ML: the last qualified S+ is retained, nothing new is invented');
  results['REV-12']='PASS';
 }
 // ---- REV-13 malformed / unproven S+ payloads are rejected with an explicit reason; a valid one is accepted (control)
 {
  const cases=[
   ['control down',SPLUS,{},null],['control up',SPLUS_UP,{},null],
   ['internal layer',SPLUS,{layer:'internal'},'INTERNAL_LAYER'],['delivery layer',SPLUS,{layer:'delivery'},'NOT_EXTERNAL'],['no layer',SPLUS,{layer:undefined},'NOT_EXTERNAL'],
   ['label C',SPLUS,{'data.label':'C'},'NOT_S_PLUS'],['label B',SPLUS,{'data.label':'B'},'NOT_S_PLUS'],['no label',SPLUS,{'data.label':undefined},'NOT_S_PLUS'],
   ['not confirmed',SPLUS,{'data.confirmed':false},'NOT_CONFIRMED'],['confirmed missing',SPLUS,{'data.confirmed':undefined},'NOT_CONFIRMED'],
   ['tolerance 0.5',SPLUS,{'data.tolerance':0.5},'NONZERO_TOLERANCE'],['tolerance missing',SPLUS,{'data.tolerance':undefined},'NONZERO_TOLERANCE'],
   ['close missing',SPLUS,{'data.close':undefined},'MISSING_EVIDENCE'],['level missing',SPLUS,{'data.brokenLevel':undefined},'MISSING_EVIDENCE'],
   ['pivot id missing',SPLUS,{'data.majorPivotId':undefined},'MISSING_EVIDENCE'],['pivot id garbage',SPLUS,{'data.majorPivotId':'X-1'},'MISSING_EVIDENCE'],
   ['down but SH pivot',SPLUS,{'data.majorPivotId':'SH-9'},'WRONG_DIRECTION'],['up but SL pivot',SPLUS_UP,{'data.majorPivotId':'SL-6'},'WRONG_DIRECTION'],
   ['down, close above level',SPLUS,{'data.close':99},'NOT_STRICT_CLOSE_BREAK'],['up, close below level',SPLUS_UP,{'data.close':117},'NOT_STRICT_CLOSE_BREAK'],
   ['down, close == level (equality)',SPLUS,{'data.close':98},'NOT_STRICT_CLOSE_BREAK'],['up, close == level (equality)',SPLUS_UP,{'data.close':118},'NOT_STRICT_CLOSE_BREAK'],
   ['a B posing as S+ payload',SPLUS,{kind:'cisd',layer:'delivery'},'EARLY_DELIVERY_AUDIT_ONLY'],
  ];
  for(const [name,base,patch,why] of cases){
   const ev=variant(base,patch),p=sel([ev],ev.at+1);
   if(why===null){assert.equal(p.active?.id,ev.id,`REV-13 ${name}: accepted`);assert.deepEqual(p.rejected,[],`REV-13 ${name}: nothing rejected`);}
   else{assert.equal(p.active,null,`REV-13 ${name}: must not occupy the slot`);assert.deepEqual(p.rejected.map(r=>r.reason),[why],`REV-13 ${name}: reason`);
        assert.equal(note(p,{}).notify,false,`REV-13 ${name}: no notification`);}
  }
  // structurally broken entries never throw and never occupy the slot
  for(const bad of [null,undefined,42,'x',{},{kind:'major_reversal'},{kind:'major_reversal',id:'a',at:1.5,data:{direction:'up'}},
                    {kind:'major_reversal',id:'a',at:1,data:{direction:'sideways'}},{kind:'major_reversal',id:'a',at:1}]){
   assert.equal(sel([bad],10).active,null,'REV-13 malformed entry ignored');
  }
  results['REV-13']='PASS';
 }
 // ---- REV-14 S+ and B on one bar, any input order: S+ active, B audit-only, never announced
 {
  const B=variant(SPLUS,{kind:'cisd',layer:'delivery',id:'cisd:12:2','data.label':'B','data.referenceOpen':105,'data.referenceStartIndex':10,'data.brokenLevel':undefined,'data.majorPivotId':undefined});
  for(const list of [[B,SPLUS],[SPLUS,B]]){const p=sel(list,13);assert.equal(p.active.id,SPLUS.id,'REV-14');assert.deepEqual(p.rejected.map(r=>r.id),[B.id]);assert.equal(note(p,{}).event.id,SPLUS.id);}
  // an older S+ is retained when a LATER B arrives (a B never supersedes)
  const later=variant(B,{at:14,id:'cisd:14:3'});
  const p=sel([SPLUS,later],15);assert.equal(p.active.id,SPLUS.id,'REV-14 later B does not replace');assert.deepEqual(p.superseded,[]);
  assert.equal(note(p,{}).notify,false,'REV-14 a later B is not announced as the active event');
  results['REV-14']='PASS';
 }
 // ---- REV-15 coincident weak C + B (real engine, same closed bar): both stay in the audit, nothing is drawn or announced
 {
  const CB=[...[105,90,120,100,160].map((p,i)=>F.bar(i,p-.5,p+1,p-1,p)),F.bar(5,115,139,114,138),F.bar(6,138,146,137,145),F.bar(7,142,143,117,118),F.bar(8,118,119,98,104)];
  const a=adv(CB,8),kinds=a.events.filter(e=>e.at===8).map(e=>e.kind).sort();
  assert.deepEqual(kinds,['cisd','mss_weak'],'REV-15 fixture has coincident C and B');
  const p=sel(a.events,9);
  assert.equal(p.active,null,'REV-15 no slot');
  assert.deepEqual(p.rejected.map(r=>r.reason).sort(),['EARLY_DELIVERY_AUDIT_ONLY','WICK_ATTEMPT_AUDIT_ONLY'],'REV-15 both kept as audit-only');
  assert.equal(note(p,{}).notify,false);
  results['REV-15']='PASS';
 }
 // ---- REV-16 exact equality: Close == level fires neither S+ nor a slot (engine and payload)
 {
  const rows=F.equality;
  for(let t=0;t<rows.length;t++)assert.equal(sel(adv(rows,t).events,t+1).active,null,`REV-16 equality @${t}`);
  results['REV-16']='PASS';
 }
 // ---- REV-17 forming tick / REV-18 future frame: only closed bars strictly before visibleLen count
 {
  assert.equal(sel([SPLUS],12).active,null,'REV-17 an event on the forming (not yet closed) bar is not visible');
  assert.equal(sel([SPLUS],12).counts.future,1);
  assert.equal(sel([SPLUS],13).active.id,SPLUS.id,'REV-17 visible once its bar is closed');
  const rows=F.upDownUp,full=adv(rows,rows.length-1).events;
  for(let t=0;t<rows.length;t++){const a=sel(full,t+1).active;assert.ok(!a||a.at<=t,`REV-18 no future event @${t}`);}
  results['REV-17/18']='PASS';
 }
 // ---- REV-19 duplicate / out-of-order / re-delivery never change the result
 {
  const rows=F.upDownUp,n=rows.length,full=adv(rows,n-1).events;
  const view=p=>JSON.stringify({a:p.active?.id??null,s:p.superseded,r:p.rejected.map(x=>x.id).sort(),anchor:p.anchor});
  const rotated=[...full.slice(3),...full.slice(0,3)];
  for(let t=0;t<n;t++){
   const ref=view(sel(full,t+1));
   for(const alt of [full.slice().reverse(),rotated,[...full,...clone(full)],deepFreeze(clone(full))])assert.equal(view(sel(alt,t+1)),ref,`REV-19 @${t}`);
  }
  results['REV-19']='PASS';
 }
 // ---- REV-20 the payload Close is cross-checked against the closed candle when candles are supplied
 {
  const rows=F.breakDown,full=adv(rows,rows.length-1).events,s=full.find(e=>e.kind==='major_reversal');
  assert.equal(sel(full,rows.length,{candles:rows}).active.id,s.id,'REV-20 matching candles accepted');
  const tampered=rows.map((c,i)=>i===s.at?{...c,close:c.close+0.5}:c);
  const p=sel(full,rows.length,{candles:tampered});
  assert.equal(p.active,null,'REV-20 a payload Close that differs from the candle is rejected');
  assert.deepEqual(p.rejected.map(r=>r.reason),['CLOSE_MISMATCH']);
  assert.equal(sel(full,rows.length,{candles:rows.map(()=>null)}).active.id,s.id,'REV-20 unknown candles do not block a valid S+');
  results['REV-20']='PASS';
 }
 // ---- scope: venue / lineage extend the key only when known; another scope never leaks
 {
  assert.equal(P.scopeKey({symbol:'S',timeframe:'M15',dataset:'d'}),'S|M15|d','legacy key unchanged');
  assert.notEqual(P.scopeKey({symbol:'S',timeframe:'M15',dataset:'d',venue:'binance'}),P.scopeKey({symbol:'S',timeframe:'M15',dataset:'d',venue:'kraken'}));
  assert.notEqual(P.scopeKey({symbol:'S',timeframe:'M15',dataset:'d',lineage:'L1'}),P.scopeKey({symbol:'S',timeframe:'M15',dataset:'d',lineage:'L2'}));
  const A1={symbol:'S',timeframe:'M15',dataset:'d',venue:'binance'},B1={...A1,venue:'kraken'};
  const tagged=[{...SPLUS,scope:A1},{...SPLUS_UP,scope:B1}];
  assert.equal(sel(tagged,20,{scope:A1}).active.id,SPLUS.id);assert.equal(sel(tagged,20,{scope:B1}).active.id,SPLUS_UP.id);
  assert.equal(sel(tagged,20,{scope:{...A1,venue:'okx'}}).active,null,'REV-scope: a third venue sees neither');
  results['REV-scope']='PASS';
 }
 // ---- independent oracle on every prefix of 4 samples + synthetics: the active slot is exactly the latest Main-trend FLIP
 {
  const series=[...DATASETS.map(f=>[f,load(path.join(ROOT,'samples',f))]),...['upDownUp','upDownUpMirror','whipsaw','rollThenBreak','internalOnly','breakDown','breakUp','wickOnly','equality'].map(k=>['synthetic '+k,F[k]])];
  let prefixes=0,flips=0;
  for(const [name,rows] of series){
   const trend=[],analyses=[];
   for(let t=0;t<rows.length;t++){const a=adv(rows,t);analyses.push(a);trend.push(a.external.trend);}
   const full=analyses.at(-1).events;
   for(let t=0;t<rows.length;t++){
    let flipAt=-1;for(let k=1;k<=t;k++)if((trend[k-1]==='up'||trend[k-1]==='down')&&(trend[k]==='up'||trend[k]==='down')&&trend[k]!==trend[k-1])flipAt=k;
    const p=sel(analyses[t].events,t+1,{candles:rows});
    assert.equal(p.active?p.active.at:-1,flipAt,`${name} @${t}: active slot must be the latest Main flip`);
    if(flipAt>=0){assert.equal(p.active.kind,'major_reversal');assert.equal(p.active.data.direction,trend[flipAt]);assert.equal(p.anchor.direction,trend[flipAt]);}
    assert.deepEqual(sel(full,t+1,{candles:rows}).active?.id??null,p.active?.id??null,`${name} @${t}: full list == prefix list`);
    prefixes++;if(flipAt===t)flips++;
   }
  }
  log(`  oracle: ${prefixes} prefixes, ${flips} Main flips`);
  results['oracle']='PASS';
 }
 return results;
}
module.exports={runAll};
if(require.main===module){
 const P=require('../static/reversal_projection.js');
 const r=runAll(P,{log:console.log});
 console.log(Object.entries(r).map(([k,v])=>k+' '+v).join(', '));
 console.log('test_fb2_reversal_extended PASS');
}
