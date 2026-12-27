// Seeded synthetic bars. Cold replay and incremental steps use the same history.
'use strict';
const E=require('../../static/engine.js'),A=require('../../static/advanced_engine.js'),os=require('os');
let seed=721;
const rand=()=>((seed=Math.imul(1664525,seed)+1013904223>>>0)/4294967296);
let close=10000;
const input=Array.from({length:50000},(_,index)=>{
 const open=close;
 close+=rand()*4-2;
 return {index,time:new Date(index*60000).toISOString(),open,close,high:Math.max(open,close)+rand(),low:Math.min(open,close)-rand()};
});
console.log(JSON.stringify({seed:721,cpu:os.cpus()[0].model,node:process.version,platform:process.platform}));
for(const n of [1000,10000,50000]){
 const candles=input.slice(0,n);
 let start=performance.now();
 const base=E.analyzePrefix(candles);
 const basicMs=performance.now()-start;
 start=performance.now();
 const adv=A.analyzeAdvancedPrefix(candles,n-1,base);
 const advancedMs=performance.now()-start;
 const steps=[],stream=A.createStream?.();
 if(stream){
  for(const c of candles){
   start=performance.now();
   stream.append(c);
   steps.push(performance.now()-start);
  }
 }
 steps.sort((a,b)=>a-b);
 const percentile=q=>steps[Math.ceil(q*n)-1];
 console.log(JSON.stringify({n,basicMs,advancedMs,events:base.events.length+adv.events.length,fvgs:adv.fvgs.length,
   peakRSSKiB:process.resourceUsage().maxRSS,steps:steps.length,p50Ms:percentile(.5),p95Ms:percentile(.95),p99Ms:percentile(.99),maxMs:percentile(1)}));
}
