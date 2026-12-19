'use strict';
/* Negative controls for the Feedback 2 projections. Each mutant is a throwaway in-memory copy of static/reversal_projection.js or
 * static/fvg_projection.js (vm; no file is written) that re-introduces ONE failure mode named in the Feedback 2 audit. The real
 * suites (kit acceptance + extended + the older projection suite) must PASS on the original and FAIL on every mutant.
 * Run: node tests/test_fb2_mutants.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {runKit}=require('./test_fb2_kit_acceptance.js');
const rev=require('./test_fb2_reversal_extended.js'),fvg=require('./test_fb2_fvg_extended.js');
const old=require('./test_fb_projection.js');
const SRC=n=>fs.readFileSync(path.join(__dirname,'../static',n),'utf8');
const REV_SRC=SRC('reversal_projection.js'),FVG_SRC=SRC('fvg_projection.js');
const host=v=>v===undefined?v:JSON.parse(JSON.stringify(v)); // vm realm -> host objects
function loadRev(src){
 const ctx=vm.createContext({});vm.runInContext(src,ctx,{filename:'reversal_projection.mutant.js'});const a=ctx.MsasReversalProjection;
 return {scopeKey:(...x)=>a.scopeKey(...x),selectActiveReversal:(...x)=>host(a.selectActiveReversal(...x)),primaryNotification:(...x)=>host(a.primaryNotification(...x))};
}
function loadFvg(src){
 const ctx=vm.createContext({});vm.runInContext(src,ctx,{filename:'fvg_projection.mutant.js'});const a=ctx.MsasFvgProjection;
 return {DEFAULT_POLICY:a.DEFAULT_POLICY,projectVisibleFvgs:(...x)=>host(a.projectVisibleFvgs(...x)),newlyEligible:(...x)=>host(a.newlyEligible(...x))};
}
const suiteRev=P=>{const r=runKit(P,loadFvg(FVG_SRC),{quiet:true});assert.equal(r.fail,0,`kit acceptance: ${r.fail} failed`);rev.runAll(P);old.runAll(P);};
const suiteFvg=FP=>{const r=runKit(loadRev(REV_SRC),FP,{quiet:true});assert.equal(r.fail,0,`kit acceptance: ${r.fail} failed`);fvg.runAll(FP);};
// [name, [[from,to],...]]
const REV_MUTANTS=[
 ['B (early delivery) takes the slot / overwrites S+',[["const why=audit||evidenceFailure(ev,opts.candles);","const why=audit?null:evidenceFailure(ev,opts.candles);"]]],
 ['no evidence check at all (any event of kind major_reversal)',[["const why=audit||evidenceFailure(ev,opts.candles);","const why=audit;"]]],
 ['internal-layer S+ allowed',[["if(ev.layer==='internal')return 'INTERNAL_LAYER';",""],["if(ev.layer!=='external')return 'NOT_EXTERNAL';",""]]],
 ['equality / wick treated as a strict break',[["d.close>d.brokenLevel:d.close<d.brokenLevel","d.close>=d.brokenLevel:d.close<=d.brokenLevel"]]],
 ['unconfirmed S+ accepted',[["if(d.confirmed!==true)return 'NOT_CONFIRMED';",""]]],
 ['non-zero tolerance accepted',[["if(d.tolerance!==0)return 'NONZERO_TOLERANCE';",""]]],
 ['label not checked (C / B posing as S+)',[["if(d.label!==LABEL)return 'NOT_S_PLUS';",""]]],
 ['wrong pivot type / direction accepted',[["if(m[1]!==(d.direction==='up'?'SH':'SL'))return 'WRONG_DIRECTION';",""]]],
 ['missing close / level accepted',[["if(!Number.isFinite(d.close)||!Number.isFinite(d.brokenLevel))return 'MISSING_EVIDENCE';",""]]],
 ['payload Close not cross-checked against the candle',[["if(bar&&Number.isFinite(bar.close)&&bar.close!==d.close)return 'CLOSE_MISMATCH';",""]]],
 ['audit-only events dropped silently (no rejected list)',[["rejected.push({id:ev.id,kind:ev.kind,at:ev.at,reason:why});",""]]],
 ['anchor uses the retained level, not the broken level',[["level:d.brokenLevel,levelSource:'brokenLevel'","level:d.retainedLevel,levelSource:'retainedLevel'"]]],
 ['S+ line start lost',[["const pivotIndex=m?Number(m[2]):null;","const pivotIndex=null;"]]],
 ['oldest instead of newest',[["const top=pool.length?pool[pool.length-1]:null;","const top=pool.length?pool[0]:null;"]]],
 ['venue / lineage ignored in the scope key',[[".filter(v=>v!==undefined&&v!==null&&v!=='')",".filter(()=>false)"]]],
 ['scope ignored',[["if(key!==null&&ev.scope!==undefined&&scopeKey(ev.scope)!==key){counts.otherScope++;return;}",""]]],
 ['no de-duplication',[["if(seen.has(ev.id)){counts.duplicates++;return;}",""]]],
 ['future / forming bar visible',[["if(ev.at>=visibleLen){counts.future++;return;}",""]]],
 ['notify on any bar (seek / rewind announces)',[["if(!a||a.at!==projection.cursor)","if(!a)"]]],
 ['notify twice',[["if(seen&&(a.at<seen.at||(a.at===seen.at&&a.id===seen.id)))","if(false)"]]],
 ['input mutated',[["seen.add(ev.id);","seen.add(ev.id);d.projected=true;"]]],
];
const FVG_MUTANTS=[
 ['weak FVG shown (strong-only gate skipped)',[["if(f.strength!=='strong')r.push('WEAK');",""]]],
 ['relative-size gate skipped',[["else if(!(m.gap>=policy.minGapRange2*m.range2-gapTol(policy,Math.max(Math.abs(f.top),Math.abs(f.bottom)),m.range2)))r.push('GAP_TOO_SMALL');",""]]],
 ['market-sized tolerance on the threshold (1% of the threshold)',[["m.gap>=policy.minGapRange2*m.range2-gapTol(","m.gap>=0.99*policy.minGapRange2*m.range2-gapTol("]]],
 ['epsilon removed from the threshold (exact decimal 10% flips)',[["m.gap>=policy.minGapRange2*m.range2-gapTol(policy,Math.max(Math.abs(f.top),Math.abs(f.bottom)),m.range2)","m.gap>=policy.minGapRange2*m.range2"]]],
 ['epsilon removed from the price band (touching ML/MH flips)',[["lo>=leg.low-eb&&hi<=leg.high+eb","lo>=leg.low&&hi<=leg.high"]]],
 ['epsilon is a market-sized band (0.5 price units)',[["const tol=(policy,scale)=>Math.min(","const tol=(policy,scale)=>0.5+Math.min("]]],
 ['uncapped price-relative epsilon',[["const tol=(policy,scale)=>Math.min(Math.max(policy.epsilonAbs||0,policy.tickSize>0?policy.tickSize*1e-3:0,(policy.epsilonRel||0)*Math.abs(scale)),8*Number.EPSILON*Math.abs(scale));","const tol=(policy,scale)=>Math.max(policy.epsilonAbs||0,policy.tickSize>0?policy.tickSize*1e-3:0,(policy.epsilonRel||0)*Math.abs(scale));"]]],
 ['leg index span ignored (price-only filter)',[["if(policy.fullTripleInLeg&&!(f.at-2>=leg.startIndex&&f.at<=leg.endIndex))r.push('OUTSIDE_MAJOR_LEG');",""]]],
 ['one-endpoint inclusion (c3 only, c1 may precede the leg)',[["f.at-2>=leg.startIndex&&f.at<=leg.endIndex","f.at>=leg.startIndex&&f.at<=leg.endIndex"]]],
 ['zone after the leg end accepted',[["f.at-2>=leg.startIndex&&f.at<=leg.endIndex","f.at-2>=leg.startIndex"]]],
 ['gap price band ignored',[["if(policy.fullPriceZoneInBand&&!(lo>=leg.low-eb&&hi<=leg.high+eb))r.push('OUTSIDE_MAJOR_PRICE');",""]]],
 ['counter-direction (internal correction) allowed',[["if(policy.requireDirectionMatch&&f.direction!==leg.direction)r.push('WRONG_LEG_DIRECTION');",""]]],
 ['future role accepted (Major endpoint not yet known)',[["if(knownAt>cursor)return null;",""]]],
 ['wrong endpoint order accepted',[["if(!(start.index<end.index))return null;",""]]],
 ['future FVG visible',[["if(f.at>cursor){d.reasons.push('FUTURE');d.reason='FUTURE';return d;}",""]]],
 ['unknown / pending pair does not fail closed',[["if(!leg){d.reasons.push('NO_CONFIRMED_PAIR');d.reason='NO_CONFIRMED_PAIR';return d;}","if(!leg)return {...d,eligible:true,reason:'ELIGIBLE'};"]]],
 ['zero range(c2) not rejected',[["if(!m||!(m.range2>0)||m.gapRange2===null)r.push('INVALID_METRICS');","if(!m)r.push('INVALID_METRICS');"]]],
 ['numeric reason dropped (metrics omitted)',[["const m=d.metrics=metricsOf(f,candles),","const m=metricsOf(f,candles),"]]],
 ['alert backdated to the c3 close',[["d.eligibleAt=Math.max(f.at,leg.knownAt)","d.eligibleAt=f.at"]]],
 ['announced on every evaluation (no memory)',[["if(!seen[key]&&v.eligibleAt===projection.cursor)fresh.push(v);","if(v.eligibleAt===projection.cursor)fresh.push(v);"]]],
 ['announced for any bar (not only the eligibility close)',[["if(!seen[key]&&v.eligibleAt===projection.cursor)fresh.push(v);","if(!seen[key])fresh.push(v);"]]],
 ['zone id ignores the scope',[["const id=`${scopeKey?scopeKey+'|':''}fvg:","const id=`fvg:"]]],
 ['role time ignored (ledger roll invisible)',[["if(r&&r.pivot_id===p.id&&r.to===role&&finite(r.at)&&r.at<=cursor&&r.at>at)at=r.at;",""]]],
];
suiteRev(loadRev(REV_SRC));suiteFvg(loadFvg(FVG_SRC));   // the unmutated modules, loaded the same way, must pass
let killed=0;const survivors=[];
function attack(kind,src,load,suite,list){
 for(const [name,edits] of list){
  let m=src;
  for(const [from,to] of edits){assert.ok(m.includes(from),`${kind} mutant "${name}": pattern not found (module changed?): ${from.slice(0,60)}`);m=m.replace(from,to);}
  let error=null;try{suite(load(m));}catch(e){error=e;}
  if(!error){survivors.push(`${kind}: ${name}`);continue;}
  killed++;console.log(`  killed: ${(kind+' '+name).padEnd(78)} <- ${String(error.message).split('\n')[0].slice(0,70)}`);
 }
}
attack('reversal',REV_SRC,loadRev,suiteRev,REV_MUTANTS);
attack('fvg',FVG_SRC,loadFvg,suiteFvg,FVG_MUTANTS);
assert.deepEqual(survivors,[],'mutants SURVIVED (the suites do not test these rules): '+survivors.join('; '));
console.log(`test_fb2_mutants PASS: ${killed}/${REV_MUTANTS.length+FVG_MUTANTS.length} mutants killed, originals pass`);
