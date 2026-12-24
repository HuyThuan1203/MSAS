'use strict';
/* Feedback 4 B4: higher timeframes from closed candles (static/resample.js), checked against a brute-force oracle written here from the spec. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const R=require('../static/resample.js');
const MIN=60000;
const iso=(ms,suffix='+00:00')=>new Date(ms).toISOString().slice(0,19).replace('T',' ')+suffix;
function rng(seed){let a=seed;return()=>{a=(a*1664525+1013904223)>>>0;return a/2**32;};}
function data(start,count,minutes,{skip=()=>false,vol=()=>1,suffix='+00:00',seed=3}={}){
 const r=rng(seed),candles=[];let p=100;
 for(let i=0;i<count;i++){
  const o=p,c=o+(r()-.5)*4,h=Math.max(o,c)+r(),l=Math.min(o,c)-r();p=c;
  if(skip(i))continue;
  candles.push({time:iso(start+i*minutes*MIN,suffix),open:o,high:h,low:l,close:c,volume:vol(i),index:candles.length});
 }
 return {candles,meta:{timeframe:minutes%60?'M'+minutes:'H'+minutes/60,interval_seconds:minutes*60,timezone:suffix?'UTC'+suffix:null,gaps:0},dataset:{id:'x',name:'X',filename:'x.csv'},warnings:[]};
}
// ---- time text -> instants, in one place
assert.deepEqual(R.parseTime('2025-06-18 06:00:00+00:00'),{ms:Date.UTC(2025,5,18,6),offset:0});
assert.deepEqual(R.parseTime('2025-06-18 06:00:00+07:00'),{ms:Date.UTC(2025,5,17,23),offset:420});
assert.deepEqual(R.parseTime('2025-06-18T06:00:00Z'),{ms:Date.UTC(2025,5,18,6),offset:0});
assert.deepEqual(R.parseTime('2025-06-18 06:00:00.250-03:30'),{ms:Date.UTC(2025,5,18,9,30,0,250),offset:-210});
assert.equal(R.parseTime('2025-06-18 06:00').offset,null,'no zone in the text = unknown, never UTC');
for(const bad of ['','x','2025-06-18 6',null,undefined,{},'<b>'])assert.equal(R.parseTime(bad),null);
for(const s of ['2025-06-18 06:00:00+00:00','2024-02-29 23:45:00-03:30','2025-01-01 00:00:00']){const p=R.parseTime(s);assert.equal(R.formatTime(p.ms,p.offset),s);}

// ---- against the oracle: every timeframe, random holes, ragged ends
function oracle(p,tfMin){
 const base=p.meta.interval_seconds/60,by=new Map(),rows=p.candles.map(c=>({c,at:Date.parse(c.time.replace(' ','T'))/MIN}));
 const start=at=>{const d=new Date(at*MIN);if(tfMin===10080){const day=(d.getUTCDay()+6)%7;return Date.UTC(d.getUTCFullYear(),d.getUTCMonth(),d.getUTCDate()-day)/MIN;}
  const midnight=Date.UTC(d.getUTCFullYear(),d.getUTCMonth(),d.getUTCDate())/MIN;return midnight+Math.floor((at-midnight)/tfMin)*tfMin;};
 for(const r of rows){const s=start(r.at);if(!by.has(s))by.set(s,[]);by.get(s).push(r);}
 const first=rows[0].at,end=rows.at(-1).at+base,out=[];
 for(const [s,list] of [...by].sort((a,b)=>a[0]-b[0])){
  if(first>s||end<s+tfMin)continue;
  out.push({time:iso(s*MIN),open:list[0].c.open,close:list.at(-1).c.close,high:Math.max(...list.map(x=>x.c.high)),low:Math.min(...list.map(x=>x.c.low)),
   volume:list.some(x=>x.c.volume===null)?null:list.reduce((a,x)=>a+x.c.volume,0),missing:tfMin/base-list.length});
 }
 return out;
}
const TF={M30:30,H1:60,H2:120,H4:240,H6:360,H12:720,D1:1440,W1:10080};let compared=0;
for(let seed=1;seed<=12;seed++){
 const r=rng(seed*77),holes=new Set(Array.from({length:seed%3*9},()=>1+Math.floor(r()*1900)));
 const p=data(Date.UTC(2025,2,3+seed,seed*3%24,15*(seed%4)),2000,15,{seed,skip:i=>holes.has(i)||(seed>8&&i>300&&i<520),vol:i=>i%401===7&&seed%2?null:Math.round(r()*50)});
 for(const [tf,m] of Object.entries(TF)){
  const got=R.resample(p,tf),want=oracle(p,m);
  assert.equal(R.frames(p).find(f=>f.tf===tf).count,want.length,`${tf} count, seed ${seed}`);
  if(!want.length){assert.equal(got,null);continue;}
  assert.deepEqual(got.candles.map(c=>({time:c.time,open:c.open,close:c.close,high:c.high,low:c.low,volume:c.volume,missing:c.missing||0})),want,`${tf} seed ${seed}`);
  assert.deepEqual(got.candles.map(c=>c.index),want.map((_,i)=>i));
  assert.equal(got.meta.derived.missing,want.reduce((a,w)=>a+w.missing,0));assert.equal(got.meta.derived.affected,want.filter(w=>w.missing).length);
  compared+=want.length;
 }
}
assert(compared>5000);
// ---- a candle that is not over is never shown, at every length of the data (what a growing file would show)
for(let n=1;n<=70;n++){
 const p=data(Date.UTC(2025,0,1),n,15),q=R.resample(p,'H4');
 assert.equal(q?q.candles.length:0,Math.floor(n/16),`${n} x M15 -> H4`);
 if(q){const full=R.resample(data(Date.UTC(2025,0,1),200,15),'H4').candles.slice(0,q.candles.length);assert.deepEqual(q.candles,full,'closed H4 candles never change later');}
}
// ---- missing candle: reported, not invented; volume null stays null
{const p=data(Date.UTC(2025,0,1),48,15,{skip:i=>i===18||i===19}),q=R.resample(p,'H4');
 assert.deepEqual(q.candles.map(c=>c.missing||0),[0,2,0]);assert.deepEqual([q.meta.derived.missing,q.meta.derived.affected,q.meta.derived.dropped],[2,1,0]);assert.match(q.warnings.at(-1),/2 missing M15 candle/);}
{const q=R.resample(data(Date.UTC(2025,0,1),32,15,{vol:i=>i===5?null:2}),'H4');assert.deepEqual(q.candles.map(c=>c.volume),[null,32]);}
// ---- alignment follows the clock written in the file; weeks start on Monday
assert.equal(R.resample(data(Date.UTC(2025,0,1,1),40,15,{suffix:'+07:00'}),'H4').candles[0].time,'2025-01-01 04:00:00+07:00');
assert.equal(R.resample(data(Date.UTC(2025,0,1,1),40,15,{suffix:''}),'H4').candles[0].time,'2025-01-01 04:00:00');
assert.equal(R.resample(data(Date.UTC(2025,0,1),24*20,60),'W1').candles[0].time.slice(0,10),'2025-01-06');
// ---- refused: not a multiple, own or lower timeframe, irregular grid, live, already derived, junk names
{const m15=data(Date.UTC(2025,0,1),100,15),h4=data(Date.UTC(2025,0,1),100,240),h1=data(Date.UTC(2025,0,1),100,60);
 for(const [p,tf] of [[m15,'M15'],[m15,'M5'],[h4,'H6'],[h4,'H4'],[h1,'M30'],[m15,'constructor'],[m15,'MN1'],[m15,'']])assert.equal(R.resample(p,tf),null,tf);
 assert.deepEqual(R.frames(h4).map(f=>f.tf),['H12','D1','W1']);
 const off=data(Date.UTC(2025,0,1,1),50,240);assert.deepEqual(R.frames(off),[],'H4 candles that open at 01:00 straddle the day: nothing is offered');
 assert.deepEqual(R.frames({...m15,dataset:{id:'l',live:true}}),[]);assert.equal(R.resample(R.resample(m15,'H1'),'H4'),null);
 assert.deepEqual(R.frames({candles:[],meta:{}}),[]);assert.deepEqual(R.frames(null),[]);}
// ---- a file written in local time across a clock change (explicit offsets): days, weeks and hours follow the written clock (brute force per local date)
{const zone=(from,change,a,b,hours,minutes=60)=>{const c=[];for(let i=0;i*minutes<hours*60;i++){const ms=from+i*minutes*MIN;c.push({time:R.formatTime(ms,ms<change?a:b),open:i,high:i+.5,low:i-.5,close:i+.25,volume:1,index:i});}
  return {candles:c,meta:{timeframe:minutes===60?'H1':'M30',interval_seconds:minutes*60,gaps:0},dataset:{id:'z',name:'Z'},warnings:[]};};
 const spring=zone(Date.UTC(2025,2,8,5),Date.UTC(2025,2,9,7),-300,-240,24+23+24+5),fall=zone(Date.UTC(2025,10,1,4),Date.UTC(2025,10,2,6),-240,-300,24+25+24+5);
 for(const [p,want] of [[spring,[['2025-03-08 00:00:00-05:00',24],['2025-03-09 00:00:00-05:00',23],['2025-03-10 00:00:00-04:00',24]]],[fall,[['2025-11-01 00:00:00-04:00',24],['2025-11-02 00:00:00-04:00',25],['2025-11-03 00:00:00-05:00',24]]]]){
  const q=R.resample(p,'D1');assert.deepEqual(q.candles.map(c=>[c.time,c.volume]),want);
  for(const c of q.candles){const own=p.candles.filter(x=>x.time.slice(0,10)===c.time.slice(0,10));assert.deepEqual([c.open,c.close,c.missing],[own[0].open,own.at(-1).close,undefined]);}
  assert.equal(q.meta.derived.missing,0);assert.equal(q.meta.gaps,0);
  const t=R.times(q.candles,86400000),h=R.times(p.candles,3600000);let i=0;q.candles.forEach((c,k)=>{i+=want[k][1];assert.equal(t.close[k],h.close[i-1],'a day of 23 or 25 hours closes with its last hour, never earlier');});
 }
 const cut=zone(Date.UTC(2025,10,1,4),Date.UTC(2025,10,2,6),-240,-300,24+24);assert.equal(R.resample(cut,'D1').candles.length,1,'24 of 25 hours: not over');
 const end=zone(Date.UTC(2025,10,1,4),Date.UTC(2025,10,2,6),-240,-300,24+25),e=R.resample(end,'D1');assert.equal(R.times(e.candles,86400000).close[1],R.times(end.candles,3600000).close[48]);
 const half=zone(Date.UTC(2025,10,2,4),Date.UTC(2025,10,2,6),-240,-300,4,30);assert.deepEqual(R.resample(half,'H1').candles.map(c=>[c.time.slice(11),c.volume]),[['00:00:00-04:00',2],['01:00:00-04:00',2],['01:00:00-05:00',2],['02:00:00-05:00',2]],'the repeated hour is two candles');
 const weeks=R.resample(zone(Date.UTC(2025,2,3,5),Date.UTC(2025,2,9,7),-300,-240,24*14-1),'W1');assert.deepEqual(weeks.candles.map(c=>[c.time,c.volume,c.missing]),[['2025-03-03 00:00:00-05:00',167,undefined],['2025-03-10 00:00:00-04:00',168,undefined]]);}
// ---- identity: own dataset id, source kept, source payload untouched
{const p=data(Date.UTC(2025,0,1),64,15),before=JSON.stringify(p),q=R.resample(p,'H4');
 assert.equal(q.dataset.id,'x@H4');assert.equal(q.dataset.base_id,'x');assert.equal(q.meta.timeframe,'H4');assert.equal(q.meta.interval_seconds,14400);assert.equal(q.meta.derived.from,'M15');
 assert.equal(JSON.stringify(p),before);}
// ---- open / close instants: the close never passes the next open; a growing array is extended, an exchange close wins
{const p=data(Date.UTC(2025,0,1),3,15),t=R.times(p.candles,900000);assert.equal(t.close[2],Date.UTC(2025,0,1,0,45));
 p.candles.push({time:iso(Date.UTC(2025,0,1,0,45))});assert.equal(R.times(p.candles,900000).close[3],Date.UTC(2025,0,1,1));
 assert.equal(R.times([{time:'2025-02-01 00:00:00+00:00',close_ms:Date.UTC(2025,2,1)}],0).close[0],Date.UTC(2025,2,1));
 assert.equal(R.times([{time:'2025-02-01 00:00:00'},{time:'2025-02-28 00:00:00'}],31*86400000).close[0],Date.UTC(2025,1,28));}
{const l=[1,3,5];assert.deepEqual([0,1,2,5,9].map(x=>R.lastAtOrBefore(l,x)),[-1,0,0,2,2]);assert.equal(R.lastAtOrBefore(l,9,1),1);assert.equal(R.lastAtOrBefore([],1),-1);}
// ---- the engine runs on the result as on any dataset
{const E=require('../static/engine.js'),A=require('../static/advanced_engine.js'),q=R.resample(data(Date.UTC(2025,0,1),2000,15,{seed:9}),'H1');
 const end=q.candles.length-1,base=E.analyzePrefix(q.candles,end);assert.equal(A.analyzeAdvancedPrefix(q.candles,end,base).end,end);}
console.log(`PASS resample: ${compared} aggregated candles equal the oracle`);
