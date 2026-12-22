'use strict';
/* Feedback LOG-01: single active Major reversal slot (static/reversal_projection.js).
 * FEEDBACK 2 (owner, slide 4; policy fb2-major-slot-v1) SUPERSEDES the old contract in which a CISD B could take the slot or
 * replace an S+: only a confirmed S+ with proven strict-Close evidence is active; B, C and Internal events are audit-only and
 * appear in `rejected`. The assertions below that used to expect a B in the slot now expect the previous qualified S+; every
 * S+ anchor, supersession, de-duplication, scope, prefix, rewind and parity assertion is unchanged.
 * Acceptance mapping: T01 newest-only + audit kept, T02 internal never active,
 * T03 duplicate / redelivery / reconnect idempotence, T04 prefix, rewind and context
 * isolation, T09-style parity live-stream vs batch vs replay-step (+ checkpoint
 * reconnect) at EVERY prefix of the 4 approved datasets and synthetic series.
 * Deterministic, no network. `runAll(api)` is reused by test_fb_projection_mutants.js
 * to prove each assertion group fails on a mutated module.
 * Run: node tests/test_fb_projection.js
 */
const assert=require('node:assert/strict'),path=require('node:path');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const {load}=require('../scripts/live_causal_check.js');
const F=require('./test_fb_fixtures.js');
const ROOT=path.resolve(__dirname,'..');
const DATASETS=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv',
 'normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];
const SIGNAL=new Set(['major_reversal','mss_weak','cisd']);
const VIEW=40; // studio.js default visibleBars, used for the "before" count only

// Feedback 3: pins the V7.1 Major selection on the approved datasets and hand-built fixtures -> run with the pullback filter open
// (deltaMin 0, deltaMax 2 = V7.1); the Inside-Bar gate stays on. Expectations are unchanged.
const OPEN={deltaMin:0,deltaMax:2};
const adv=(rows,t)=>A.analyzeAdvancedPrefix(rows,t,E.analyzePrefix(rows,t),OPEN);
const view=p=>JSON.stringify({active:p.active?p.active.id:null,anchor:p.anchor,superseded:p.superseded,reason:p.reason,scopeKey:p.scopeKey,cursor:p.cursor});
const clone=v=>JSON.parse(JSON.stringify(v));

function runAll(P,{log=()=>{}}={}){
 const sel=P.selectActiveReversal,note=P.primaryNotification;
 const results={};
 const activeAt=(events,t,opts)=>{const p=sel(events,t+1,opts);return p.active?p.active.id:null;};

 // ---- T01: up then down reversals (and mirror) -> only the newest is active, all stay in audit
 {
  const rows=F.upDownUp,n=rows.length,full=adv(rows,n-1).events,before=clone(full);
  const want=t=>t<12?null:t<15?'major_reversal:12:1':'major_reversal:15:4'; // B at 14 / 17 never occupies or replaces (Feedback 2 R2/R4)
  for(let t=0;t<n;t++)assert.equal(activeAt(full,t),want(t),`T01 upDownUp active @${t}`);
  const last=sel(full,n);
  assert.deepEqual(last.superseded,['major_reversal:12:1'],'T01 superseded: only qualified S+ are ever superseded');
  assert.deepEqual(last.rejected.map(r=>[r.id,r.reason]),[['cisd:14:2','EARLY_DELIVERY_AUDIT_ONLY'],['cisd:17:5','EARLY_DELIVERY_AUDIT_ONLY']],'T01 B events are listed as audit-only, never silently dropped');
  assert.deepEqual(full,before,'T01 input events not mutated');
  assert.equal(full.filter(e=>SIGNAL.has(e.kind)).length,4,'T01 audit keeps every S+/B');
  // 14 and 17 are B bars: the anchor stays on the previous qualified S+ (same level/start/at as when it was created)
  const anchors={12:[98,6,'S+','down','brokenLevel',12],14:[98,6,'S+','down','brokenLevel',12],
                 15:[118,9,'S+','up','brokenLevel',15],17:[118,9,'S+','up','brokenLevel',15]};
  for(const [t,[lvl,start,label,dir,src,at]] of Object.entries(anchors)){
   const a=sel(full,Number(t)+1).anchor;
   assert.deepEqual([a.level,a.lineStartIndex,a.label,a.direction,a.levelSource,a.at,a.knownAt],
                    [lvl,start,label,dir,src,at,at],`T01 anchor @${t}`);
  }
  assert.equal(sel(full,13).anchor.majorPivotId,'SL-6','T01 S+ anchored to the broken Major Low pivot');
  // mirror: same bars, opposite directions
  const m=adv(F.upDownUpMirror,n-1).events;
  for(let t=0;t<n;t++){
   const a=sel(full,t+1),b=sel(m,t+1);
   assert.equal(b.active?.id??null,a.active?.id??null,`T01 mirror id @${t}`);
   if(a.anchor){
    assert.notEqual(b.anchor.direction,a.anchor.direction,`T01 mirror direction @${t}`);
    assert.equal(b.anchor.level,200-a.anchor.level,`T01 mirror level @${t}`);
   }
  }
  // single break both ways, C never occupies the slot, equality fires nothing
  assert.equal(sel(adv(F.breakDown,15).events,16).anchor.level,98,'T01 breakDown level');
  assert.equal(sel(adv(F.breakUp,15).events,16).anchor.direction,'up','T01 breakUp direction');
  for(const k of ['wickOnly','wickOnlyMirror']){
   const ev=adv(F[k],F[k].length-1).events;
   assert.ok(ev.some(e=>e.kind==='mss_weak'),`T01 ${k} audit has C`);
   assert.equal(sel(ev,F[k].length).active,null,`T01 ${k}: C does not occupy the slot`);
  }
  assert.equal(sel(adv(F.equality,F.equality.length-1).events,F.equality.length).active,null,'T01 equality: no slot');
  // same bar (synthetic event list, not engine output): S+ is active in any input order; B is rejected, not superseded
  const tieB={id:'cisd:20:7',at:20,kind:'cisd',layer:'delivery',data:{label:'B',direction:'up',referenceOpen:1,referenceStartIndex:18}};
  const tieS={id:'major_reversal:20:5',at:20,kind:'major_reversal',layer:'external',data:{label:'S+',direction:'down',close:1,brokenLevel:2,majorPivotId:'SL-17',confirmed:true,tolerance:0}};
  for(const list of [[tieB,tieS],[tieS,tieB]]){
   const p=sel(list,21);
   assert.equal(p.active.id,tieS.id,'T01 tie: S+ is active on the same bar as a B');
   assert.deepEqual(p.superseded,[],'T01 tie: nothing superseded');
   assert.deepEqual(p.rejected.map(r=>r.id),[tieB.id],'T01 tie: B audit-only');
  }
  assert.equal(sel([tieB],21).active,null,'T01 a lone B never occupies the slot');
  results.T01='PASS';
 }

 // ---- T02: internal-only break -> no active slot, no primary notification
 {
  const rows=F.internalOnly,n=rows.length,a=adv(rows,n-1);
  assert.ok(a.events.some(e=>e.kind==='internal_reversal'&&e.at===19),'T02 fixture has an internal_reversal @19');
  assert.equal(a.external.trend,'up','T02 Main unchanged');
  let key={};
  for(let t=0;t<n;t++){
   const p=sel(adv(rows,t).events,t+1);
   assert.equal(p.active,null,`T02 no slot @${t}`);
   const r=note(p,key);assert.equal(r.notify,false,`T02 no notification @${t}`);key=r.state;
  }
  // the internal-layer S+ below is otherwise fully valid: ONLY its layer may reject it
  const fake=[{id:'major_reversal:3:0',at:3,kind:'major_reversal',layer:'internal',data:{label:'S+',direction:'up',close:2,brokenLevel:1,majorPivotId:'SH-1',confirmed:true,tolerance:0}},
              {id:'internal_reversal:4:1',at:4,kind:'internal_reversal',layer:'internal',data:{direction:'down',brokenLevel:2}}];
  assert.equal(sel(fake,10).active,null,'T02 internal layer never eligible');
  results.T02='PASS';
 }

 // ---- T03: duplicate / redelivery / reconnect idempotence
 {
  const rows=F.upDownUp,n=rows.length,full=adv(rows,n-1).events;
  const dup=[...full,...clone(full),...clone(full).reverse()];
  for(let t=0;t<n;t++){
   const a=sel(full,t+1),b=sel(dup,t+1);
   assert.equal(view(b),view(a),`T03 duplicates do not change the slot @${t}`);
  }
  assert.equal(sel(dup,n).counts.duplicates,2*full.filter(e=>e.kind==='major_reversal'||e.kind==='cisd').length,'T03 duplicate count');
  // live stream with a checkpoint reconnect at bar 13 and re-delivery of every projection twice
  const notified=[];let key=null,s=A.createStream(OPEN),head;
  for(let i=0;i<n;i++){
   if(i===13){const snap=JSON.parse(JSON.stringify(s.snapshot()));s=A.restoreStream(snap,rows.slice(0,13),OPEN);}
   head=s.append(rows[i]);
   for(let k=0;k<2;k++){const r=note(sel(head.events,i+1),key);key=r.state;if(r.notify)notified.push(r.event.id);}
  }
  assert.deepEqual(notified,['major_reversal:12:1','major_reversal:15:4'],'T03 one notification per qualified S+; B never notifies');
  results.T03='PASS';
 }

 // ---- T04: prefix-causal, rewind, context isolation
 {
  const rows=F.upDownUp,n=rows.length,full=adv(rows,n-1).events;
  const fwd=[];for(let t=0;t<n;t++)fwd.push(view(sel(full,t+1)));
  for(let t=n-1;t>=0;t--)assert.equal(view(sel(full,t+1)),fwd[t],`T04 rewind @${t}`);
  assert.equal(sel(full,0).active,null,'T04 empty prefix');
  // rewind after notifying the newest event never re-announces an older one
  // the newest qualified S+ closes at 15 (the B at 17 can no longer be the newest announced event, Feedback 2): announce it, then rewind
  let key=note(sel(full,16)).state;
  for(let t=n-1;t>=0;t--){const r=note(sel(full,t+1),key);assert.equal(r.notify,false,`T04 no notify on rewind @${t}`);key=r.state;}
  // two contexts in one list: only the own scope counts
  const A1={symbol:'SYN',timeframe:'M15',dataset:'upDownUp'},B1={symbol:'SYN',timeframe:'M15',dataset:'breakDown'};
  const tagged=[...full.map(e=>({...e,scope:A1})),...adv(F.breakDown,15).events.map(e=>({...e,scope:B1}))];
  assert.equal(sel(tagged,n,{scope:A1}).active.id,'major_reversal:15:4','T04 scope A');
  assert.equal(sel(tagged,n,{scope:B1}).active.id,'major_reversal:12:1','T04 scope B');
  assert.equal(sel(tagged,n,{scope:B1}).counts.otherScope,4,'T04 scope A events excluded');
  // the notification state of context A neither suppresses nor leaks into B
  const pa=sel(tagged,13,{scope:A1}),ka=note(pa).state;
  const pb=sel(tagged,13,{scope:B1});
  assert.equal(pa.active.id,pb.active.id,'T04 same event id in both contexts');
  const kb=note(pb,ka);
  assert.equal(kb.notify,true,'T04 context B announced independently');
  assert.equal(note(pa,kb.state).notify,false,'T04 switching back to A does not re-announce');
  assert.equal(note(pa,ka).notify,false,'T04 same projection twice announces once');
  assert.equal(note(sel(tagged,16,{scope:B1}),ka).notify,false,'T04 switching to an old bar of B never announces');
  assert.throws(()=>sel(full,-1),{name:'RangeError'});assert.throws(()=>sel(null,1),{name:'TypeError'});
  results.T04='PASS';
 }

 // ---- T09-style parity at every prefix + before/after annotation counts
 const series=[...DATASETS.map(f=>[f,load(path.join(ROOT,'samples',f))]),
  ...['upDownUp','upDownUpMirror','whipsaw','rollThenBreak','internalOnly'].map(k=>['synthetic '+k,F[k]])];
 const counts=[];
 for(const [name,rows] of series){
  const n=rows.length,full=adv(rows,n-1).events,frozen=clone(full);
  let s=A.createStream(OPEN),restored=null,beforeMax=0,afterMax=0;
  const mid=Math.floor(n/2);
  for(let t=0;t<n;t++){
   const step=adv(rows,t).events,head=s.append(rows[t]);
   if(t===mid)restored=A.restoreStream(clone(s.snapshot()),rows.slice(0,t+1),OPEN);
   else if(restored)restored.append(rows[t]);
   const ref=view(sel(full,t+1));
   assert.equal(view(sel(step,t+1)),ref,`T09 ${name} replay-step @${t}`);
   assert.equal(view(sel(head.events,t+1)),ref,`T09 ${name} live stream @${t}`);
   if(restored)assert.equal(view(sel(restored.current().events,t+1)),ref,`T09 ${name} reconnected stream @${t}`);
   const first=Math.max(0,t-VIEW+1);
   beforeMax=Math.max(beforeMax,step.filter(e=>SIGNAL.has(e.kind)&&e.at<=t&&e.at>=first).length);
   afterMax=Math.max(afterMax,sel(step,t+1).active?1:0);
  }
  assert.deepEqual(full,frozen,`T09 ${name} events not mutated`);
  assert.ok(afterMax<=1,`T09 ${name} at most one active annotation`);
  counts.push({name,bars:n,before:beforeMax,after:afterMax});
 }
 results.T09='PASS';
 for(const c of counts)log(`  ${c.name}: ${c.bars} bars, max simultaneous reversal annotations before=${c.before} after=${c.after}`);
 return {results,counts};
}
module.exports={runAll};
if(require.main===module){
 const P=require('../static/reversal_projection.js');
 const {results,counts}=runAll(P,{log:console.log});
 const before=Math.max(...counts.map(c=>c.before)),after=Math.max(...counts.map(c=>c.after));
 console.log(Object.entries(results).map(([k,v])=>`${k} ${v}`).join(', '));
 console.log(`test_fb_projection PASS: ${counts.length} series, every prefix; max annotations before=${before} after=${after}`);
}
