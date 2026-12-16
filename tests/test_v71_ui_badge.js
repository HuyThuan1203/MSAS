'use strict';
/* G6 I22: the live badge classification (static/settings.js MSASPrefsCore.classifyLive) and its locale tables.
 * Exhaustive: LIVE is returned for exactly one combination. The real-browser, real-gateway check is tests/test_v71_ui_live.py. */
const assert=require('node:assert/strict');
const Core=require('../static/settings.js');
const I=require('../static/i18n.js');
const classify=Core.classifyLive;

assert.equal(Core.DELAYED_MS,5000);assert.equal(Core.STALE_MS,60000);
const statuses=['live','delayed','stale','gap','reconnecting','backfilling','syncing','connecting','source_changed','error','offline','market_closed','replay','weird',undefined,null,''];
const ages=[undefined,null,'x',-1,0,100,4999,5000,5001,59999,60000,3600000];
const flags=[undefined,false,true];
const conts=[undefined,'continuous','uncertain'];
let liveCount=0,total=0;
for(const status of statuses)for(const freshness_ms of ages)for(const cached of flags)for(const continuity of conts){
 const view={status,freshness_ms,cached,continuity};
 const s=classify(view);total++;
 const age=freshness_ms!=null&&Number.isFinite(Number(freshness_ms))&&Number(freshness_ms)>=0&&freshness_ms!=='x'?Number(freshness_ms):null;
 const mayBeLive=status==='live'&&age!==null&&age<=5000&&!cached&&continuity!=='uncertain';
 assert.equal(s==='live',mayBeLive,'LIVE iff status live, age known and <= 5 s, not cached, continuity not uncertain: '+JSON.stringify(view)+' -> '+s);
 if(mayBeLive)liveCount++;
 if(cached)assert.equal(s,'cached',JSON.stringify(view));
 if(status!=='live'&&!cached)assert.equal(s,String(status||'offline'),'a non-live status is shown as reported: '+JSON.stringify(view));
 if(status==='live'&&!cached){
  if(age===null)assert.equal(s,'unverified');
  else if(age>=60000)assert.equal(s,'stale');
  else if(age>5000)assert.equal(s,'delayed');
  else if(continuity==='uncertain')assert.equal(s,'uncertain');
 }
}
assert(liveCount>0);
console.log('classified '+total+' combinations, LIVE allowed in '+liveCount);
// edge values of the documented thresholds
assert.equal(classify({status:'live',freshness_ms:5000}),'live');
assert.equal(classify({status:'live',freshness_ms:5001}),'delayed');
assert.equal(classify({status:'live',freshness_ms:59999}),'delayed');
assert.equal(classify({status:'live',freshness_ms:60000}),'stale');
assert.equal(classify({status:'live',freshness_ms:0,continuity:'uncertain'}),'uncertain');
assert.equal(classify({status:'live',freshness_ms:200,cached:true}),'cached');
assert.equal(classify({status:'error',freshness_ms:200,cached:true}),'cached','the gateway reports status error while it serves the cache (provider unreachable): the badge says CACHED, the detail keeps the error');
assert.equal(classify({status:'error',freshness_ms:200}),'error');
// MARKET CLOSED only when the gateway says so; never derived from age or time
assert.equal(classify({status:'live',freshness_ms:3600000}),'stale');
assert.equal(classify({status:'market_closed',freshness_ms:3600000}),'market_closed');

// every state the classifier can output has a label in EN and VI, and VI is a real translation
const states=new Set();for(const s of statuses)for(const a of ages)for(const c of flags)for(const k of conts)states.add(classify({status:s,freshness_ms:a,cached:c,continuity:k}));
const matrix=[];
for(const s of [...states].sort()){
 const key='live_'+s;
 if(!(key in I.UI.en)&&['weird','replay'].includes(s))continue;          // unknown / handled elsewhere: the badge falls back to UPPERCASE(status)
 assert(key in I.UI.en,'EN label missing: '+key);assert(key in I.UI.vi,'VI label missing: '+key);
 assert(!/[À-ỹ]/.test(I.UI.en[key]),'Vietnamese in EN '+key);
 matrix.push(s+': '+I.UI.en[key]+' | '+I.UI.vi[key]);
}
for(const k of ['contGaps','contUncertain','contUncertainLong','contContinuous','tipFeed','tipStructure','tipCached','srcContinuity','aboutApp','aboutUnknown','aboutSchema','aboutCommit','aboutStandalone','aboutDesktop','aboutServer','freshAge','freshUnknown','transportWs','transportRest','transportReplay']){
 assert(typeof I.UI.en[k]==='string','EN '+k);assert(typeof I.UI.vi[k]==='string','VI '+k);
 assert(!/[À-ỹ]/.test(I.UI.en[k]),'Vietnamese in EN '+k);
}
for(const k of ['live_cached','live_uncertain','live_unverified','live_delayed','live_stale','live_gap','live_reconnecting','live_live','contGaps','tipCached'])assert(/[À-ỹ]/.test(I.UI.vi[k]),'VI '+k+' looks untranslated: '+I.UI.vi[k]);
assert.equal(I.text('contGaps','en',{count:3}),'3 gap(s)');assert.equal(I.text('contGaps','vi',{count:3}),'thiếu 3 đoạn');
console.log('PASS live badge classification, thresholds, locale tables\n'+matrix.join('\n'));
