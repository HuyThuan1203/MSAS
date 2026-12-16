'use strict';
/* LOG-03 FVG strength RESEARCH (not production, not a trade signal).
 * Isolated, deterministic, no dependencies. Existence of an FVG always comes from
 * the production baseline `classifyFVG` (static/advanced_engine.js); this module
 * only computes candle-geometry features and an EXPERIMENTAL strength candidate
 * that is OFF unless the caller passes {enabled:true}. Nothing here is imported by
 * the app; production strength (body ratio 0.6, body-longer) is unchanged.
 *
 * Run: node research/fvg/fvg_research.js          (prints the tables used in
 *      docs/research/FVG_RESEARCH.md for the 4 approved datasets)
 */
const path=require('node:path');
const A=require('../../static/advanced_engine.js'),E=require('../../static/engine.js');

const fin=(...v)=>v.every(Number.isFinite);
const validBar=c=>c&&fin(c.open,c.high,c.low,c.close)&&c.high>=Math.max(c.open,c.close)&&c.low<=Math.min(c.open,c.close);
const ratio=(a,b)=>b>0?a/b:null; // undefined ratio -> null, never NaN/Infinity

function candle(c){
 const B=Math.abs(c.close-c.open),R=c.high-c.low,U=c.high-Math.max(c.open,c.close),D=Math.min(c.open,c.close)-c.low;
 return {B,R,U,D,b:ratio(B,R),w:ratio(U+D,R),u:ratio(U,R),d:ratio(D,R),dir:c.close>c.open?'up':c.close<c.open?'down':'flat'};
}
/** Geometry features of a 3-candle window. `atr` (optional) = causal mean true range
 *  known at c3 close. `tick` (optional) flags gaps smaller than one price tick. */
function features(c1,c2,c3,{atr=null,tick=null}={}){
 if(![c1,c2,c3].every(validBar))return null;
 const direction=c3.low>c1.high?'up':c3.high<c1.low?'down':null;
 const gap=direction==='up'?c3.low-c1.high:direction==='down'?c1.low-c3.high:0;
 const k1=candle(c1),k2=candle(c2),k3=candle(c3);
 return {direction,gap,k1,k2,k3,qBody:ratio(k2.B,k3.B),qRange:ratio(k2.R,k3.R),
  gapAtr:direction&&Number.isFinite(atr)&&atr>0?gap/atr:null,
  belowTick:direction&&Number.isFinite(tick)&&tick>0?gap<tick:null};
}
/** Causal ATR: mean true range of the `n` candles ending at index `at` (all closed by then). */
function causalAtr(rows,at,n=14){
 if(at<1)return null;
 let s=0,k=0;
 for(let i=Math.max(1,at-n+1);i<=at;i++){const c=rows[i],p=rows[i-1].close;s+=Math.max(c.high-c.low,Math.abs(c.high-p),Math.abs(c.low-p));k++;}
 return k?s/k:null;
}
const DEFAULTS=Object.freeze({enabled:false,bodyMin:0.6,wickCapEach:null,longer:'body',longerRatio:1,gapAtrMin:null});
/** EXPERIMENTAL strength candidate. Returns null when disabled (default) or when the
 *  production baseline finds no FVG; never changes existence or direction. */
function candidateStrength(f,opts={}){
 const o={...DEFAULTS,...opts};
 if(!o.enabled||!f||!f.direction)return null;
 const g=f.direction,{k2,k3}=f;
 const q=o.longer==='range'?f.qRange:f.qBody;
 const longer=q===null?false:o.longerRatio===1?q>1:q>=o.longerRatio; // literal "longer": equality fails
 const checks={c2WithGap:k2.dir===g,c3WithGap:k3.dir===g,c2Longer:longer,
  c3Body:k3.b!==null&&k3.b>=o.bodyMin,
  c3Wicks:o.wickCapEach===null?true:(k3.u!==null&&k3.u<=o.wickCapEach&&k3.d<=o.wickCapEach),
  gapAtr:o.gapAtrMin===null?true:(f.gapAtr!==null&&f.gapAtr>=o.gapAtrMin)};
 return {strength:Object.values(checks).every(Boolean)?'strong':'weak',checks,params:o};
}
/** All baseline FVGs of a series with causal features. Existence = production engine. */
function scan(rows){
 const a=A.analyzeAdvancedPrefix(rows,rows.length-1,E.analyzePrefix(rows,rows.length-1));
 return a.fvgs.map(base=>{
  const t=base.at,f=features(rows[t-2],rows[t-1],rows[t],{atr:causalAtr(rows,t)});
  return {at:t,base,f};
 });
}
const DATASETS=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv',
 'normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];
function loadApproved(){
 const {load}=require('../../scripts/live_causal_check.js');
 return DATASETS.map(name=>({name,rows:load(path.join(__dirname,'../../samples',name))}));
}
const BODY_MIN=[0.5,0.6,0.65,0.7,0.75,0.8,0.85],WICK_CAP=[0.1,0.15,0.2],LONGER_RATIO=[1,1.05,1.1,1.2,1.35,1.5],GAP_ATR=[0,0.05,0.1,0.2,0.3];
function report(){
 const sets=loadApproved().map(d=>({...d,fvgs:scan(d.rows)}));
 const all=sets.flatMap(d=>d.fvgs.map(x=>({...x,ds:d.name,half:x.at<d.rows.length/2?'early':'late'})));
 const strong=(xs,p)=>xs.filter(x=>candidateStrength(x.f,{enabled:true,...p})?.strength==='strong').length;
 const fmt=v=>v===null?'n/a':Number(v.toFixed(3));
 const out=[];
 out.push('### Counts per dataset (chronological halves by candle index)','','| Dataset | bars | FVG up/down | early/late | baseline strong |','|---|---:|---:|---:|---:|');
 for(const d of sets){
  const up=d.fvgs.filter(x=>x.f.direction==='up').length,early=d.fvgs.filter(x=>x.at<d.rows.length/2).length;
  out.push(`| ${d.name} | ${d.rows.length} | ${up}/${d.fvgs.length-up} | ${early}/${d.fvgs.length-early} | ${d.fvgs.filter(x=>x.base.strength==='strong').length} |`);
 }
 const dirOk=all.filter(x=>x.f.k2.dir===x.f.direction&&x.f.k3.dir===x.f.direction);
 out.push('',`Total FVG ${all.length}; both c2 and c3 directional: ${dirOk.length}.`,'');
 out.push('### Feature distribution (all FVGs)','','| Feature | min | median | max | undefined |','|---|---:|---:|---:|---:|');
 const med=v=>{const s=[...v].sort((a,b)=>a-b);return s.length?s[Math.floor((s.length-1)/2)]:null;};
 for(const [k,get] of [['b3 body/range',x=>x.f.k3.b],['u3 upper wick/range',x=>x.f.k3.u],['d3 lower wick/range',x=>x.f.k3.d],
   ['qBody B2/B3',x=>x.f.qBody],['qRange R2/R3',x=>x.f.qRange],['gap/ATR14',x=>x.f.gapAtr]]){
  const v=all.map(get),def=v.filter(Number.isFinite);
  out.push(`| ${k} | ${fmt(def.length?Math.min(...def):null)} | ${fmt(med(def))} | ${fmt(def.length?Math.max(...def):null)} | ${v.length-def.length} |`);
 }
 out.push('','### Sensitivity: c3 body ratio (longer = body, literal >)','','| bodyMin | strong (all) | early | late | vs baseline disagreements |','|---:|---:|---:|---:|---:|');
 for(const bm of BODY_MIN){
  const p={bodyMin:bm},dis=all.filter(x=>candidateStrength(x.f,{enabled:true,...p}).strength!==x.base.strength).length;
  out.push(`| ${bm} | ${strong(all,p)} | ${strong(all.filter(x=>x.half==='early'),p)} | ${strong(all.filter(x=>x.half==='late'),p)} | ${dis} |`);
 }
 out.push('','### Sensitivity: per-wick cap on c3 (after bodyMin)','','| bodyMin | cap 0.10 | cap 0.15 | cap 0.20 | no cap |','|---:|---:|---:|---:|---:|');
 for(const bm of [0.6,0.7])out.push(`| ${bm} | ${WICK_CAP.map(c=>strong(all,{bodyMin:bm,wickCapEach:c})).join(' | ')} | ${strong(all,{bodyMin:bm})} |`);
 out.push('','### Sensitivity: "c2 longer than c3" (bodyMin 0.6)','','| ratio | by body | by range | body/range disagree |','|---:|---:|---:|---:|');
 for(const r of LONGER_RATIO){
  const dis=all.filter(x=>candidateStrength(x.f,{enabled:true,longerRatio:r}).checks.c2Longer!==candidateStrength(x.f,{enabled:true,longer:'range',longerRatio:r}).checks.c2Longer).length;
  out.push(`| ${r===1?'> 1 (literal)':'>= '+r} | ${strong(all,{longerRatio:r})} | ${strong(all,{longer:'range',longerRatio:r})} | ${dis} |`);
 }
 out.push('','### Diagnostic: gap/ATR14 gate (bodyMin 0.6, body-longer)','','| gap/ATR >= | strong |','|---:|---:|');
 for(const g of GAP_ATR)out.push(`| ${g} | ${strong(all,{gapAtrMin:g})} |`);
 out.push('','### Cases where body-longer and range-longer disagree (ratio > 1)','','| Dataset | c3 at | dir | B2 | B3 | R2 | R3 | b3 | baseline |','|---|---:|---|---:|---:|---:|---:|---:|---|');
 for(const x of all.filter(x=>(x.f.qBody>1)!==(x.f.qRange>1)))
  out.push(`| ${x.ds} | ${x.at} | ${x.f.direction} | ${fmt(x.f.k2.B)} | ${fmt(x.f.k3.B)} | ${fmt(x.f.k2.R)} | ${fmt(x.f.k3.R)} | ${fmt(x.f.k3.b)} | ${x.base.strength} |`);
 return out.join('\n');
}
module.exports={features,candle,causalAtr,candidateStrength,scan,loadApproved,DEFAULTS,report};
if(require.main===module)console.log(report());
