'use strict';
/* Raw-chronology digest of the market-structure engines (Feedback 2 gate G3: "no raw pivot / Major / S+ / C / B / FVG chronology shift").
 * For every prefix of the four approved samples and the synthetic fixtures it hashes the COMPLETE cold analysis of
 * static/engine.js + static/advanced_engine.js (swings, events, external/internal state, role ledger, FVG ledger; the private `_state` is excluded).
 * Run against ANY checkout:  node scripts/qa/feedback2_chronology.js <repo root>   -> JSON on stdout.
 * fixtures/feedback2/engine_chronology.json was generated from the UNCHANGED baseline commit e5bd6e1; tests/test_fb2_engine_chronology.js
 * compares the working tree with it. An intended engine change must regenerate the file consciously (owner decision), never silently.
 */
const path=require('node:path'),crypto=require('node:crypto');
function digest(root){
 const E=require(path.join(root,'static/engine.js')),A=require(path.join(root,'static/advanced_engine.js'));
 const {load}=require(path.join(root,'scripts/live_causal_check.js'));
 const F=require(path.join(root,'tests/test_fb_fixtures.js'));
 const canon=v=>Array.isArray(v)?v.map(canon):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().filter(k=>k!=='_state').map(k=>[k,canon(v[k])])):v;
 const DATA=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv','normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];
 const series=[...DATA.map(f=>[f,load(path.join(root,'samples',f))]),...Object.entries(F).filter(([k,v])=>Array.isArray(v)&&v.length>0&&v[0].time).map(([k,v])=>['synthetic:'+k,v])];
 const out={};
 for(const [name,rows] of series){
  const h=crypto.createHash('sha256');let events=0,fvgs=0,swings=0;
  for(let t=0;t<rows.length;t++){
   const b=E.analyzePrefix(rows,t),a=A.analyzeAdvancedPrefix(rows,t,b);
   h.update(JSON.stringify(canon({basic:b,advanced:a}))+'\n');
   if(t===rows.length-1){events=a.events.length;fvgs=a.fvgs.length;swings=b.swings.length;}
  }
  out[name]={prefixes:rows.length,advancedEvents:events,rawFvgs:fvgs,swings,sha256:h.digest('hex')};
 }
 return out;
}
module.exports={digest};
if(require.main===module)console.log(JSON.stringify(digest(path.resolve(process.argv[2]||path.join(__dirname,'../..'))),null,1));
