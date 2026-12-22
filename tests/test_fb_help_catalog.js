'use strict';
/* HELP-02 (T34-T36): static/help_catalog.js is checked against the REAL engines.
 * For every fixture, every `expected` annotation is recomputed from engine.js /
 * advanced_engine.js / reversal_projection.js output (never trusted as written);
 * EN and VI carry identical ids and non-empty native text, no TODO, every rule doc
 * referenced exists, and the article list covers the implemented method inventory.
 * Run: node tests/test_fb_help_catalog.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const P=require('../static/reversal_projection.js'),H=require('../static/help_catalog.js');
// Feedback 3: the catalogue examples illustrate the V7.1 Major selection ("ML moves to the preceding SL"); they are verified with the
// pullback filter open (deltaMin 0, deltaMax 2 = V7.1), the Inside-Bar gate stays on. Expectations unchanged. The new rules
// (pullback delta, Inside-Bar MSS confirmation) need their own help articles: tests/test_fb3_engine.js covers them in the engine.
const OPEN={deltaMin:0,deltaMax:2};
const ROOT=path.resolve(__dirname,'..');

const pick=(obj,keys)=>Object.fromEntries(keys.map(k=>[k,obj?.[k]]));
const price=l=>l?l.price:null;
function verifyFixture(f){
 const rows=H.candles(f.id),last=rows.length-1;
 assert.equal(f.label,'illustrative synthetic OHLC',`${f.id} label`);
 assert.ok(Array.isArray(f.expected)&&f.expected.length,`${f.id} has expected annotations`);
 for(const r of rows)assert.ok(r.high>=Math.max(r.open,r.close)&&r.low<=Math.min(r.open,r.close),`${f.id} valid OHLC`);
 const base=t=>E.analyzePrefix(rows,t??last),adv=t=>A.analyzeAdvancedPrefix(rows,t??last,E.analyzePrefix(rows,t??last),OPEN);
 const full=base(),fa=adv();
 let n=0;
 for(const x of f.expected){
  const where=`${f.id} ${x.check} ${JSON.stringify(x)}`;
  switch(x.check){
   case 'swing':{
    const s=full.swings.find(q=>q.id===x.id);assert.ok(s,`${where}: swing missing`);
    assert.deepEqual([s.index,s.type,s.price,s.confirmedAt,s.status],[x.index,x.type,x.price,x.knownAt,x.status],where);
    if('structStatus' in x)assert.equal(s.structStatus,x.structStatus,where);
    if('supersededAt' in x)assert.equal(s.supersededAt,x.supersededAt,where);
    break;}
   case 'noSwing':assert.ok(!base(x.at).swings.some(q=>q.id===x.id),where);break;
   case 'basicEvent':{
    const e=full.events.find(q=>q.kind===x.kind&&q.at===x.at);assert.ok(e,`${where}: event missing`);
    assert.deepEqual(pick(e.data,Object.keys(x.data)),x.data,where);break;}
   case 'noBasicEvent':assert.ok(!full.events.some(q=>q.kind===x.kind),where);break;
   case 'trend':assert.equal(base(x.at).trend,x.value,where);break;
   case 'event':{
    const e=fa.events.find(q=>q.kind===x.kind&&q.at===x.at);assert.ok(e,`${where}: event missing`);
    assert.deepEqual(pick(e.data,Object.keys(x.data)),x.data,where);break;}
   case 'noEvent':assert.ok(!fa.events.some(q=>x.kinds.includes(q.kind)),where);break;
   case 'state':{
    const s=adv(x.at),want={main:x.main};const got={main:s.external.trend};
    if('majorHigh' in x){want.majorHigh=x.majorHigh;got.majorHigh=price(s.external.majorHigh);}
    if('majorLow' in x){want.majorLow=x.majorLow;got.majorLow=price(s.external.majorLow);}
    if('internal' in x){want.internal=x.internal;got.internal=s.internal.trend;}
    assert.deepEqual(got,want,where);break;}
   case 'fvg':{
    const g=fa.fvgs.find(q=>q.at===x.at);assert.ok(g,`${where}: fvg missing`);
    assert.deepEqual(pick(g,['direction','strength','top','bottom']),pick(x,['direction','strength','top','bottom']),where);break;}
   case 'noFvg':assert.equal(fa.fvgs.length,0,where);break;
   case 'projection':{
    const p=P.selectActiveReversal(adv(x.at).events,x.at+1);
    assert.equal(p.active?p.active.id:null,x.active,where);
    if(x.superseded)assert.deepEqual(p.superseded,x.superseded,where);break;}
   case 'audit':assert.equal(fa.events.filter(q=>x.kinds.includes(q.kind)).length,x.count,where);break;
   default:assert.fail(`${where}: unknown check`);
  }
  n++;
 }
 if(f.mirrorOf){ // mirror really is the p -> 200-p transform of its source
  const src=H.FIXTURES[f.mirrorOf].bars;
  assert.deepEqual(f.bars,src.map(([o,h,l,c])=>[200-o,200-l,200-h,200-c]),`${f.id} mirror`);
 }
 return n;
}

// 1. every fixture against the engines
let checks=0;
for(const f of Object.values(H.FIXTURES))checks+=verifyFixture(f);

// 2. locales, structure, text hygiene, doc references
const textOf=v=>typeof v==='string'?[v]:Array.isArray(v)?v.flatMap(textOf):v&&typeof v==='object'?Object.values(v).flatMap(textOf):[];
const ids=H.ARTICLES.map(a=>a.id);
assert.deepEqual(ids,['H04','H05','H06','H07','H08','H09','H10','H11','H12','H13'],'article ids');
assert.equal(new Set(ids).size,ids.length,'unique ids');
for(const a of H.ARTICLES){
 assert.deepEqual(Object.keys(a.text).sort(),[...H.LOCALES].sort(),`${a.id} locales`);
 const [en,vi]=[a.text.en,a.text.vi];
 assert.deepEqual(Object.keys(vi).sort(),Object.keys(en).sort(),`${a.id} same fields`);
 for(const k of ['checks','steps'])assert.equal(vi[k].length,en[k].length,`${a.id} ${k} count`);
 assert.ok(en.steps.length>=3&&en.steps.every((s,i)=>s.title&&s.text&&vi.steps[i].title&&vi.steps[i].text),`${a.id} steps`);
 assert.deepEqual(Object.keys(vi.examples).sort(),Object.keys(en.examples).sort(),`${a.id} example captions`);
 const verdicts=new Set(a.examples.map(e=>e.verdict));
 assert.ok(verdicts.has('accepted')&&verdicts.has('rejected'),`${a.id} has accepted and rejected examples`);
 for(const e of a.examples){
  assert.ok(H.FIXTURES[e.fixture],`${a.id} fixture ${e.fixture} exists`);
  assert.ok(en.examples[e.fixture]&&vi.examples[e.fixture],`${a.id} caption for ${e.fixture}`);
 }
 for(const loc of H.LOCALES){
  const all=textOf(a.text[loc]);
  assert.ok(all.length&&all.every(s=>s.trim().length>0),`${a.id} ${loc} non-empty text`);
  assert.ok(!all.some(s=>/\bTODO\b|TBD|FIXME/i.test(s)),`${a.id} ${loc} no TODO`);
 }
 assert.notEqual(textOf(en).join('|'),textOf(vi).join('|'),`${a.id} VI is not a copy of EN`);
 assert.ok(/[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]/i.test(textOf(vi).join(' ')),`${a.id} VI has native diacritics`);
 assert.ok(a.rule.ids.length&&a.rule.docs.length,`${a.id} rule ids and docs`);
 for(const d of a.rule.docs)assert.ok(fs.existsSync(path.join(ROOT,d)),`${a.id} doc exists: ${d}`);
 for(const loc of H.LOCALES){
  const art=H.article(a.id,loc);
  assert.equal(art.id,a.id);assert.ok(art.examples.every(e=>e.caption&&e.label));
 }
 assert.deepEqual(H.topics('vi').map(t=>t.id),H.topics('en').map(t=>t.id),'directory ids equal');
}
// 3. T34 inventory: every implemented method (G0 inventory, engine kinds) is mapped to an article
const INVENTORY={H04:['swing'],H05:['inside','breakout','inside_rejected'],H06:['isb_rejected','replace'],
 H07:['classification','trend'],H08:['major_established','major_updated','internal_established','internal_reversal','internal_confirmed'],
 H09:['major_reversal'],H10:['cisd'],H11:['major_reversal','mss_weak'],H12:['fvg'],H13:['projection']};
const engineSrc=fs.readFileSync(path.join(ROOT,'static/engine.js'),'utf8')+fs.readFileSync(path.join(ROOT,'static/advanced_engine.js'),'utf8');
for(const [id,kinds] of Object.entries(INVENTORY)){
 assert.ok(ids.includes(id),`inventory ${id}`);
 for(const k of kinds)if(!['fvg','projection'].includes(k))assert.ok(engineSrc.includes(`'${k}'`),`${id}: ${k} is implemented`);
}
// FVG thresholds are labelled provisional, never approved
assert.ok(H.article('H12','en').checks.some(c=>/provisional/.test(c)&&/0\.6/.test(c)),'H12 flags the 0.6 policy as provisional');
assert.equal(A.FVG_MIN_BODY_RATIO,0.6,'production FVG policy unchanged');
console.log(`test_fb_help_catalog PASS: ${Object.keys(H.FIXTURES).length} fixtures, ${checks} engine-verified annotations, ${ids.length} articles x ${H.LOCALES.length} locales, catalog ${H.VERSION}`);
