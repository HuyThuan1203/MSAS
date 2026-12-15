// REV2 slides 3-5 (Mau hinh xac nhan dao chieu 2): FVG detection and strength.
'use strict';
const assert=require('assert');
const A=require('../static/advanced_engine.js');
const C=(open,high,low,close)=>({open,high,low,close});
// Strong down (slide 5): c2,c3 bearish, c2 body > c3 body, c3 wide body.
let f=A.classifyFVG(C(110,112,100,102),C(101,102,80,82),C(82,83,70,72),2);
assert.strictEqual(f.direction,'down');assert.strictEqual(f.strength,'strong');
assert.strictEqual(f.top,100);assert.strictEqual(f.bottom,83);
// Weak down (slide 4): c3 is bullish with long wicks.
f=A.classifyFVG(C(110,112,100,102),C(101,102,80,82),C(82,95,60,86),2);
assert.strictEqual(f.direction,'down');assert.strictEqual(f.strength,'weak');
assert.strictEqual(f.checks.c3WithGap,false);
// Strong up mirror; c2 shorter than c3 makes it weak.
f=A.classifyFVG(C(90,100,88,98),C(99,121,98,120),C(120,131,119,130),2);
assert.deepStrictEqual([f.direction,f.strength],['up','strong']);
f=A.classifyFVG(C(90,100,88,98),C(99,106,98,105),C(105,131,104,130),2);
assert.deepStrictEqual([f.direction,f.strength],['up','weak']);
// Equality is not a gap (zero tolerance), and touching ranges produce nothing.
assert.strictEqual(A.classifyFVG(C(90,100,88,98),C(99,121,98,120),C(120,131,100,130),2),null);
// Close-only fixtures cannot form an FVG.
assert.strictEqual(A.classifyFVG({close:1},{close:2},{close:3},2),null);
// Causality: on real datasets, every FVG uses only candles <= its `at`, prefix
// results equal the full-run results up to that prefix, and S+/C/B carry the FVG
// only from the window [at-2, at].
const fs=require('fs'),path=require('path');
const E=require('../static/engine.js');
const dir=path.join(__dirname,'..','samples','normalized');
let attached=0,checked=0;
for(const name of fs.readdirSync(dir).filter(n=>n.endsWith('.json')||n.endsWith('.csv'))){
 let candles;
 try{const j=JSON.parse(fs.readFileSync(path.join(dir,name),'utf8'));candles=Array.isArray(j)?j:j.candles;}catch{continue;}
 if(!Array.isArray(candles)||candles.length<5)continue;
 const full=A.analyzeAdvancedPrefix(candles);
 for(let t=2;t<candles.length;t++){
  const pre=A.analyzeAdvancedPrefix(candles,t);
  assert.deepStrictEqual(pre.fvgs,full.fvgs.filter(x=>x.at<=t),`${name} prefix ${t}`);
 }
 for(const ev of full.events)if(ev.data?.fvg){
  attached++;assert.ok(ev.data.fvg.at<=ev.at&&ev.data.fvg.at>=ev.at-2);
  assert.strictEqual(ev.data.fvg.direction,ev.data.direction);
 }
 checked++;
}
console.log(`PASS FVG REV2 S3-S5: strong/weak up/down, equality, close-only; causal prefixes on ${checked} datasets; ${attached} reversal events carry FVG`);
