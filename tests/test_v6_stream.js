'use strict';
const assert=require('node:assert/strict'),path=require('node:path');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const {load}=require('../scripts/live_causal_check.js');
let prefixes=0;
function compare(candles){
 const stream=A.createStream();
 assert.equal(stream.current(),null);
 for(let i=0;i<candles.length;i++){
  const cold=E.analyzePrefix(candles,i);
  cold.advanced=A.analyzeAdvancedPrefix(candles,i,cold);
  cold.events=cold.events.concat(cold.advanced.events).sort((a,b)=>a.at-b.at);
  assert.deepEqual(stream.append(candles[i]),cold,'full cursor parity at '+i);
  prefixes++;
 }
 const last=structuredClone(stream.current());
 assert.throws(()=>stream.append({close:NaN}));
 assert.deepEqual(stream.current(),last);
}
for(const sample of ['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv',
 'normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json']){
 compare(load(path.join(__dirname,'../samples',sample)));
}
// Ties, inside children and same-leg supersession in dense synthetic histories.
let seed=737;
function price(){seed=(Math.imul(1664525,seed)+1013904223)>>>0;return 100+seed%13;}
for(let k=0;k<6;k++){
 const bars=Array.from({length:128},(_,i)=>{
  const open=price(),close=price();
  return {open,close,high:Math.max(open,close,price()),low:Math.min(open,close,price()),
   open_ms:i*60000,close_ms:(i+1)*60000,lineage_id:'A',time:new Date(i*60000).toISOString()};
 });
 compare(bars);
}
console.log('PASS V6 incremental vs cold full snapshots at',prefixes,'prefixes');
