'use strict';
/* Feedback 4 D1: the replay path of static/studio.js (getAnalysis: one causal stream, views cut back to an index) must equal the cold
 * path (E.analyzePrefix + ADV.analyzeAdvancedPrefix merged) in EVERY field at EVERY index, whatever the order of the visits.
 * The code under test is taken from studio.js itself, between `let stream=null` and `function setError(`; nothing is re-implemented here.
 * Every view handed out is kept and compared only after the whole run, so a view that a later append changes fails too.
 * Run: node tests/test_fb4_replay_parity.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const ROOT=path.join(__dirname,'..'),R=p=>path.join(ROOT,p);
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const {load}=require('../scripts/live_causal_check.js');

const studio=fs.readFileSync(R('static/studio.js'),'utf8').replace(/\r\n/g,'\n');
const cut=(a,b)=>{const i=studio.indexOf(a),j=studio.indexOf(b,i);assert(i>=0&&j>i,'studio.js layout changed: '+a);return studio.slice(i,j);};
const CODE=cut('let stream=null,','const diagnostics=')+cut('function rebuildHead(){','function setError(');
const count={append:0,cold:0};
const ADV={createStream(p){const s=A.createStream(p);return {current:s.current,append(c){count.append++;return s.append(c);}};},
 analyzeAdvancedPrefix(...a){count.cold++;return A.analyzeAdvancedPrefix(...a);}};
// The page around the extracted code: the same variables studio.js has. `idle` holds the callbacks of requestIdleCallback until run().
function page(rows,{live=false,policy,win}={}){
 const idle=[];
 const ui=new Function('E','ADV','window','candles','liveMode','structPolicy',`let cache=new Map();${CODE}
  return {getAnalysis,rebuildHead,candles,cacheSize:()=>cache.size,cached:()=>[...cache.keys()],
   append(c){candles.push(c);headAnalysis=stream.append(c);},
   correct(c,index){candles[index]=c;for(const k of [...cache.keys()])if(k>=index)cache.delete(k);rebuildHead();}};`)(
  E,ADV,win||{requestIdleCallback:f=>idle.push(f)},rows.slice(),live,()=>policy);
 ui.rebuildHead();
 ui.run=(ticks)=>{const f=idle.shift();if(f)f({timeRemaining:()=>ticks-->0?8:0});};
 return ui;
}
function cold(rows,i,policy){
 const r=E.analyzePrefix(rows,i);r.advanced=A.analyzeAdvancedPrefix(rows,i,r,policy);
 r.events=[...r.events,...r.advanced.events].sort((a,b)=>a.at-b.at);return r;
}
// Same verdict as assert.deepStrictEqual on plain data, several times faster; a difference is reported by assert itself.
function same(a,b){
 if(Object.is(a,b))return true;
 if(typeof a!=='object'||typeof b!=='object'||!a||!b||Array.isArray(a)!==Array.isArray(b))return false;
 const k=Object.keys(a);
 return k.length===Object.keys(b).length&&k.every(x=>Object.hasOwn(b,x)&&same(a[x],b[x]));
}
const equal=(got,want,msg)=>{if(!same(got,want)){assert.deepStrictEqual(got,want,msg);assert.fail(msg);}};
let seed=20261224;
const rnd=()=>{seed=(Math.imul(1664525,seed)+1013904223)>>>0;return seed/4294967296;};
const total={series:0,views:0,survived:0};
function visit(ui,want,order,name){
 const got=order.map(i=>{if(rnd()<.2)ui.run(Math.floor(rnd()*9));return ui.getAnalysis(i);});
 order.forEach((i,k)=>equal(got[k],want[i],`${name}: index ${i} (visit ${k})`));
 total.views+=order.length;
}
/** All orders on one series; the forward order visits every index. `sample`: number of indexes of the backward and random orders (0 = every index). */
function check(name,rows,policy,sample=0){
 const n=rows.length,want=rows.map((_,i)=>cold(rows,i,policy)),forward=rows.map((_,i)=>i);
 const some=k=>Array.from({length:k},()=>Math.floor(rnd()*n));
 visit(page(rows,{policy}),want,forward,name+' forward');
 visit(page(rows,{policy}),want,!sample?forward.slice().reverse():some(sample).sort((a,b)=>b-a),name+' backward');
 visit(page(rows,{policy}),want,some(sample||Math.min(n,40)),name+' random seek');
 // Live: open with half of the history, then append; the head and an older bar are read after each append.
 const half=Math.max(1,n>>1),live=page(rows.slice(0,half),{live:true,policy}),kept=[];
 for(let i=half;i<n;i++){
  live.append(rows[i]);if(sample&&i%3)continue;
  equal(live.getAnalysis(i),want[i],`${name} live head ${i}`);
  const back=Math.floor(rnd()*i);kept.push([back,live.getAnalysis(back)]);total.views+=2;
 }
 for(const [i,view] of kept)equal(view,want[i],`${name} live history ${i}`);
 // Correction of one closed candle: earlier bars stay, the corrected bar and later ones are analysed again.
 if(n>half+1){
  const at=half,c=rows[at],fixed={...c,high:c.high+3,close:c.high+2};
  const after=rows.slice(),want2=i=>cold(after,i,policy);
  for(const i of [at-3,at-2,at-1,at,at+1])if(i>=0)live.getAnalysis(i);
  after[at]=fixed;live.correct(fixed,at);
  const left=live.cached();assert(left.every(i=>i<at),`${name}: a view at or after the corrected candle was kept`);total.survived+=left.length;
  for(const i of left){equal(live.getAnalysis(i),want2(i),`${name} kept over a correction ${i}`);total.views++;}
  for(const i of [at-1,at,Math.min(at+2,n-1),n-1]){equal(live.getAnalysis(i),want2(i),`${name} corrected ${i}`);total.views++;}
 }
 total.series++;
}
const OPEN={deltaMin:0,deltaMax:2},POLICIES=[undefined,OPEN,{deltaMin:.1,deltaMax:.3},{deltaMin:.35,deltaMax:1.2}];

// 1. bundled samples, kit fixtures, generated fixtures: every index, default and open filter
for(const f of ['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv','normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'])
 for(const p of POLICIES)check(f,load(R('samples/'+f)),p);
for(const c of JSON.parse(fs.readFileSync(R('fixtures/feedback2/reversal_cases.json'),'utf8')).cases)if(c.candles?.length)for(const p of [undefined,OPEN])check(c.id,c.candles,p);
for(const c of JSON.parse(fs.readFileSync(R('fixtures/feedback2/fvg_cases.json'),'utf8')).cases)if(c.bars?.length)check(c.id,c.bars);
for(const f of fs.readdirSync(R('fixtures/generated')).filter(f=>f.endsWith('.csv')))check(f,load(R('fixtures/generated/'+f)),undefined,40);
const d1=JSON.parse(fs.readFileSync(R('fixtures/feedback3/bybit_btcusdt_d1.json'),'utf8'));
const DAY=864e5,daily=d1.rows.map(([d,open,high,low,close])=>{const open_ms=Date.parse(d+'T00:00:00Z');return {time:new Date(open_ms).toISOString(),open_ms,close_ms:open_ms+DAY,open,high,low,close};});
check('bybit D1',daily.slice(0,260),undefined,60);
const fixed=total.series;

assert(!same({a:undefined},{b:undefined})&&!same({a:1},{a:1,b:undefined})&&!same([0],[-0])&&!same([],{})&&same({a:[1,{b:null}]},{a:[1,{b:null}]}));

// 2. seeded random series: coarse prices (equal highs / lows / closes), many inside bars, price gaps, missing candles, trending runs
function series(k){
 const n=24+Math.floor(rnd()*50),grid=[1,.5,.25,.01][k%4],q=v=>Math.round(v/grid)*grid,out=[];
 let p=100,slot=0,drift=0;
 for(let i=0;i<n;i++){
  if(i%9===0)drift=(rnd()-.5)*(k%3===0?6:2);
  slot+=k%5===1&&rnd()<.06?2:1;                              // a missing candle
  const last=out.at(-1);let open,close,high,low;
  if(last&&rnd()<(k%2?.35:.12)&&last.high-last.low>grid){      // inside bar, often touching the mother's edge
   high=q(last.high-(rnd()<.4?0:rnd()*(last.high-last.low)/3));low=q(last.low+(rnd()<.4?0:rnd()*(last.high-last.low)/3));
   if(!(high>low)){high=last.high;low=last.low;}
   open=q(low+rnd()*(high-low));close=q(low+rnd()*(high-low));
  }else{
   open=q(p+(rnd()<.15?(rnd()-.5)*8:0));close=q(open+drift+(rnd()-.5)*5);
   high=q(Math.max(open,close)+rnd()*2);low=q(Math.min(open,close)-rnd()*2);
  }
  high=Math.max(high,open,close);low=Math.min(low,open,close);p=close;
  const ms=slot*9e5,c={time:new Date(ms).toISOString(),open,high,low,close,volume:rnd()<.2?null:Math.floor(rnd()*900)};
  if(k%3===2)Object.assign(c,{open_ms:ms,close_ms:ms+9e5,lineage_id:'A',series_key:'S'});
  out.push(c);
 }
 return out;
}
const RANDOM=240,seen={inside:0,equal:0,replaced:0,policy2:0,pending:0};
for(let k=0;k<RANDOM;k++){
 const rows=series(k),policy=POLICIES[k%POLICIES.length];check('random '+k,rows,policy,k%4?8:0);
 const last=cold(rows,rows.length-1,policy);
 seen.inside+=last.zones.length;seen.replaced+=last.accepted.filter(p=>p.supersededAt!==null).length;
 seen.equal+=rows.filter((c,i)=>i&&(c.high===rows[i-1].high||c.low===rows[i-1].low||c.close===rows[i-1].close)).length;
 seen.pending+=last.advanced.events.filter(e=>e.kind==='mss_pending').length;
 seen.policy2+=last.advanced.events.filter(e=>e.data?.pullback?.selected==='level2').length;
}
for(const [k,v] of Object.entries(seen))assert(v>20,`the random series do not exercise '${k}' (${v})`);

// 3. cost: the whole visit pattern feeds each candle to the engine ONCE and never runs the cold path; the view cache is bounded
{
 const rows=daily.slice(0,200),ui=page(rows);count.append=count.cold=0;
 for(let i=0;i<200;i++)ui.getAnalysis(i);for(let i=199;i>=0;i--)ui.getAnalysis(i);for(let i=0;i<300;i++)ui.getAnalysis(Math.floor(rnd()*200));
 assert.deepEqual(count,{append:200,cold:0},'replay work is not one engine append per candle');
 assert(ui.cacheSize()<=8);
 assert.equal(ui.getAnalysis(50),ui.getAnalysis(50),'the same bar gives the same object (projection memos depend on it)');
 // idle warm-up finishes the pass alone, and a stopped series stops it
 const warm=page(rows);count.append=0;warm.getAnalysis(0);for(let i=0;i<100;i++)warm.run(5);assert.equal(count.append,200);
 const gone=page(rows);count.append=0;gone.getAnalysis(0);gone.rebuildHead();for(let i=0;i<100;i++)gone.run(5);assert.equal(count.append,1);
}
// 3b. a browser without requestIdleCallback (Safari): the timer fallback works in short slices too, and still finishes
{
 const timers=[],real=global.setTimeout,clock=global.performance.now;let now=0;
 const rows=daily.slice(0,200),slices=[];
 global.setTimeout=f=>{timers.push(f);return 0;};global.performance.now=()=>now++;      // every look at the clock costs 1 ms
 try{
  const ui=page(rows,{win:{}});count.append=0;ui.getAnalysis(0);
  while(timers.length&&slices.length<500){const from=count.append;timers.shift()();slices.push(count.append-from);}
 }finally{global.setTimeout=real;global.performance.now=clock;}
 assert.equal(count.append,200,'the fallback did not finish the pass');
 assert(Math.max(...slices)<=10,`one timer task ran ${Math.max(...slices)} candles without looking at the clock`);
}
// 4. memory: 2000 more replay steps over a finished pass keep the heap where it was
{
 require('node:v8').setFlagsFromString('--expose_gc');const gc=require('node:vm').runInNewContext('gc');
 let p=100;const rows=Array.from({length:2000},(_,i)=>{const open=p,close=p+(rnd()-.5)*4;p=close;return {time:new Date(i*9e5).toISOString(),open,close,high:Math.max(open,close)+rnd(),low:Math.min(open,close)-rnd()};});
 const ui=page(rows);for(let i=0;i<2000;i++)ui.getAnalysis(i);
 gc();const before=process.memoryUsage().heapUsed;
 for(let i=0;i<2000;i++)ui.getAnalysis(i);
 gc();const grown=(process.memoryUsage().heapUsed-before)/1e6;
 assert(grown<4,`heap grew by ${grown.toFixed(1)} MB over 2000 replay steps`);
 assert(ui.getAnalysis(1999).end===1999);
}
assert(total.survived>500,'no cached view survived a correction');
console.log(`PASS replay parity: ${total.views} views on ${fixed} fixture runs + ${RANDOM} random series, every field equal to the cold path`);
