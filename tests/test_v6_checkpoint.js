'use strict';
// Checkpoint/resume: a stream restored from a JSON snapshot must continue
// exactly like the uninterrupted one, for every split point.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const A=require('../static/advanced_engine.js');
const dir=path.join(__dirname,'../samples/normalized');
const sets=fs.readdirSync(dir).filter(f=>/\.json$/.test(f)&&!/manifest/.test(f)).map(f=>({name:f,candles:JSON.parse(fs.readFileSync(path.join(dir,f),'utf8')).candles,step:null}));
let seed=20260101;
const rnd=()=>{seed=(Math.imul(1664525,seed)+1013904223)>>>0;return seed/4294967296;};
for(let k=0;k<30;k++){
 const tick=k%2?0.25:0.5,t0=Date.parse('2025-06-18T00:00:00Z');let px=100;
 const candles=Array.from({length:120},(_,i)=>{
  const q=v=>Math.round(v/tick)*tick,open=q(px+(rnd()-0.5)*4);
  let high=q(Math.max(open,px)+rnd()*3),low=q(Math.min(open,px)-rnd()*3),close=q(low+rnd()*(high-low));
  px=close;
  return {time:new Date(t0+i*900000).toISOString().slice(0,19).replace('T',' '),open,high:Math.max(high,open,close),low:Math.min(low,open,close),close,volume:Math.floor(rnd()*100)};
 });
 // equal highs/lows and inside bars
 for(let i=2;i<candles.length;i++){const r=rnd(),c=candles[i],p=candles[i-1];
  if(r<0.15){c.high=p.high;c.low=Math.min(c.low,c.close);}
  else if(r<0.3){c.high=Math.min(c.high,p.high);c.low=Math.max(c.low,p.low);c.open=Math.min(Math.max(c.open,c.low),c.high);c.close=Math.min(Math.max(c.close,c.low),c.high);if(c.low>c.high)c.low=c.high;}
  else if(r<0.4){c.low=p.low;c.high=Math.max(c.high,c.open,c.close);}
 }
 sets.push({name:'random-'+k,candles,all:true});
}
const json=o=>JSON.parse(JSON.stringify(o));
let checks=0,resumes=0;
for(const set of sets){
 const {candles}=set,full=A.createStream(),heads=candles.map(c=>structuredClone(full.append(c))),finalSnap=json(full.snapshot());
 const pre={s:A.createStream(),count:0};
 for(let k=1;k<=candles.length;k+=(set.all||candles.length<=400)?1:5){
  while(pre.count<k)pre.s.append(candles[pre.count++]);
  const snap=json(pre.s.snapshot());
  assert.equal(snap.count,k);
  const b=A.restoreStream(snap,candles.slice(0,k));
  assert.deepEqual(b.current(),heads[k-1],set.name+' head after restore at '+k);
  // Every append is compared for k%8==0; other splits compare the first 3 and the last (runtime).
  for(let i=k;i<candles.length;i++){const h=b.append(candles[i]);if(k%8===0||i<k+3||i===candles.length-1){assert.deepEqual(h,heads[i],set.name+' split '+k+' bar '+i);checks++;}}
  assert.deepEqual(json(b.snapshot()),finalSnap,set.name+' final snapshot split '+k);
  resumes++;
 }
}
// Negative tests.
const cs=sets[0].candles,s=A.createStream();for(const c of cs.slice(0,30))s.append(c);
const good=json(s.snapshot()),part=cs.slice(0,30);
const bad=(m,snap,c)=>assert.throws(()=>A.restoreStream(snap,c||part),Error,m);
bad('version',{...good,version:2});bad('format',{...good,format:'x'});bad('engineVersion',{...good,engineVersion:'v0'});
bad('count',good,cs.slice(0,29));bad('count+',good,cs.slice(0,31));
bad('hash',good,part.map((c,i)=>i===10?{...c,close:c.close+0.5}:c));
bad('corrupt basic',{...good,basic:{...good.basic,inside:good.basic.inside.slice(1)}});
bad('corrupt pivot ref',{...good,basic:{...good.basic,path:[99999]}});
bad('corrupt state',{...good,advanced:{...good.advanced,closed:[]}});
bad('null',null);
A.restoreStream(good,part);
console.log(`PASS v6 checkpoint: ${sets.length} series, ${resumes} resumes, ${checks} post-restore appends deep-equal, 10 negative cases`);
