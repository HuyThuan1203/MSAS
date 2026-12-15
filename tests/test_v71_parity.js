'use strict';
/* V7.1 G2 parity: one closed prefix, one answer, on every path.
 *
 * For every prefix of the four approved datasets, and for revised histories,
 * the following must be identical as canonical JSON (sorted keys, exact values; the
 * stream builds `summary` with a different key insertion order, which is counted and
 * reported but is not a semantic difference):
 *   cold-full   E.analyzePrefix(all rows, end=i)            (browser replay, getAnalysis)
 *   cold-slice  same on rows[0..i] only                      (what the native/QuickJS bridge receives)
 *   stream      A.createStream().append(...) incremental     (browser live head, engine_worker)
 *   isolated    engine files evaluated in a bare vm context with NO require/module, entry
 *               globalThis.MarketStructureEngine/AdvancedStructureEngine and the exact
 *               calculate() body of scripts/build_desktop_windows.py BASE_JS (the script
 *               environment the QuickJS bytecode runs). This is NOT the QuickJS binary.
 * Then the persistent engine_worker/worker.js process (open/append/correct) must report the
 * same Main/Internal trend, MH/ML and internal levels as cold analysis at every prefix, and
 * exactly the cold S+/C/B/major event ids of that candle.
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {spawnSync}=require('node:child_process');
const ROOT=path.resolve(__dirname,'..');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const X=require('../scripts/notify/extract_signals.js');
const {load}=require('../scripts/live_causal_check.js');

const DATASETS=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv',
 'normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];

function cold(rows,i){
 const r=E.analyzePrefix(rows,i),a=A.analyzeAdvancedPrefix(rows,i,r);
 r.advanced=a;r.events=[...r.events,...a.events].sort((x,y)=>x.at-y.at);
 return r;
}
// Bare script context: only ECMAScript built-ins (no require, module, process, structuredClone).
const BASE_JS=fs.readFileSync(path.join(ROOT,'scripts/build_desktop_windows.py'),'utf8')
 .match(/BASE_JS = """([\s\S]*?)"""/)[1];
const iso=vm.createContext({});
for(const f of ['engine.js','advanced_engine.js'])
 vm.runInContext(fs.readFileSync(path.join(ROOT,'static',f),'utf8'),iso,{filename:f});
vm.runInContext(BASE_JS+'\nglobalThis.__calc=q=>JSON.stringify(calculate(JSON.parse(q)));',iso);
assert.equal(typeof iso.require,'undefined');

const counts={structuralRevisions:0,prefixes:0,revisedPrefixes:0,workerPrefixes:0,workerCorrections:0,keyOrderOnly:0};
function canon(v){
 if(Array.isArray(v))return v.map(canon);
 if(v&&typeof v==='object'){const o={};for(const k of Object.keys(v).sort())o[k]=canon(v[k]);return o;}
 return v;
}
const J=v=>JSON.stringify(canon(typeof v==='string'?JSON.parse(v):v));
function pathsAgree(rows,label){
 const stream=A.createStream(),wire=JSON.parse(JSON.stringify(rows));
 const out=[];
 for(let i=0;i<rows.length;i++){
  const c=cold(rows,i),full=J(c),s=stream.append(rows[i]);
  assert.equal(J(cold(rows.slice(0,i+1),i)),full,`${label} cold-slice @${i}`);
  assert.equal(J(s),full,`${label} stream @${i}`);
  if(JSON.stringify(s)!==JSON.stringify(c))counts.keyOrderOnly++;
  assert.equal(J(iso.__calc(JSON.stringify({candles:wire.slice(0,i+1),end:i}))),full,`${label} isolated @${i}`);
  out.push(full);
 }
 return out;
}

// Deterministic venue revision: a wick extension (still valid OHLC) on candle k.
function revise(rows,k){
 const r=rows.map(c=>({...c})),c=r[k],span=Math.max(c.high-c.low,1e-6);
 if(k%2){c.high=+(c.high+span).toFixed(6);}else{c.low=+(c.low-span).toFixed(6);c.close=c.low+span*.1;}
 c.close=Math.min(c.high,Math.max(c.low,c.close));c.revision=2;
 return r;
}

function msOf(c){return c.open_ms??Date.parse(String(c.time).replace(' ','T').replace(/(Z|[+-]\d\d:\d\d)?$/,m=>m||'Z'));}
function workerSession(rows,revisions){
 const raw=rows.map(c=>({open_ms:msOf(c),open:c.open,high:c.high,low:c.low,close:c.close,volume:c.volume??null,revision:c.revision||1}));
 const lines=[{op:'open',key:'k',provider:'binance',symbol:'BTCUSDT',tf:'M15',lineage:'g2',candles:[]}];
 raw.forEach((c,i)=>lines.push({op:'append',key:'k',seq:i,candle:c}));
 for(const [k,rev] of revisions)lines.push({op:'correct',key:'k',seq:1000+k,candle:{...raw[k],high:rev[k].high,low:rev[k].low,close:rev[k].close,revision:2}});
 const res=spawnSync(process.execPath,[path.join(ROOT,'engine_worker/worker.js')],
  {input:lines.map(l=>JSON.stringify(l)).join('\n')+'\n',encoding:'utf8',maxBuffer:1<<28});
 assert.equal(res.status,0,res.stderr);
 return res.stdout.trim().split('\n').map(l=>JSON.parse(l));
}
const levels=a=>({main:a.advanced.external.trend,internal:a.advanced.internal.trend,
 MH:X.lv(a.advanced.external.majorHigh),ML:X.lv(a.advanced.external.majorLow),
 internal_high:X.lv(a.advanced.internal.internalHigh),internal_low:X.lv(a.advanced.internal.internalLow)});

for(const name of DATASETS){
 const rows=load(path.join(ROOT,'samples',name));
 const base=pathsAgree(rows,name);counts.prefixes+=rows.length;
 const revisions=[];
 for(let k=1;k<rows.length;k+=4){
  const rev=revise(rows,k),after=pathsAgree(rev,`${name} rev@${k}`);counts.revisedPrefixes+=rev.length;
  // A revision of candle k never changes what was known before k.
  for(let i=0;i<k;i++)assert.equal(after[i],base[i],`${name} rev@${k} changed prefix ${i}`);
  if(after.at(-1)!==base.at(-1)&&J(cold(rev,rev.length-1).advanced.external)!==J(cold(rows,rows.length-1).advanced.external))counts.structuralRevisions++;
  revisions.push([k,rev]);
 }
 // Persistent worker: append path, then each correction applied to the ORIGINAL history
 // (a correction replaces one candle; earlier corrections are not cumulative here, so the
 // worker is re-run per correction to keep the expected history exact).
 const out=workerSession(rows,[]);
 assert.equal(out[0].op,'ready');assert.equal(out[1].op,'opened');
 const appended=out.filter(m=>m.op==='appended');
 assert.equal(appended.length,rows.length,`${name} appended count`);
 appended.forEach((m,i)=>{
  const c=cold(rows,i);
  assert.deepEqual(m.state,levels(c),`${name} worker state @${i}`);
  const want=c.advanced.events.filter(e=>e.at===i&&X.KINDS[e.kind]).map(e=>e.id).sort();
  const got=m.records.filter(r=>r.kind!=='main_trend_flip').map(r=>r.source.event_id).sort();
  assert.deepEqual(got,want,`${name} worker records @${i}`);
  counts.workerPrefixes++;
 });
 for(const [k,rev] of revisions){
  const o=workerSession(rows,[[k,rev]]).filter(m=>m.op==='corrected');
  assert.equal(o.length,1);
  assert.deepEqual(o[0].state,levels(cold(rev,rev.length-1)),`${name} worker correction @${k}`);
  counts.workerCorrections++;
 }
}
// Negative control: the revisions must actually move structure somewhere, else the check is empty.
assert(counts.structuralRevisions>0,'no revision changed the final Major state');
console.log('PASS V7.1 parity cold-full == cold-slice == stream == isolated-script (canonical JSON):',
 counts.prefixes,'prefixes over 4 datasets;',counts.revisedPrefixes,'revised prefixes; worker',
 counts.workerPrefixes,'prefixes +',counts.workerCorrections,'corrections; stream key-order-only diffs',counts.keyOrderOnly,'; revisions changing final Major state',counts.structuralRevisions);
