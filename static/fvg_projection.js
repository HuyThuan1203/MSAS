/* FVG display eligibility (Feedback 2 slide 5). Pure, dependency-free VIEW projection.
 *
 * Raw detection and strength stay exactly as static/advanced_engine.js `classifyFVG` emits them
 * (REV2 S3-S5, append-only ledger `advanced.fvgs`). This module never changes, adds or removes a raw FVG: it only
 * decides which raw FVG may be SHOWN on a primary surface (chart zone, FVG badge, in-app FVG notification) at the
 * closed-bar cursor, and records WHY with finite numbers (metrics) and a stable reason.
 *
 * Policy `feedback2_candidate_v1` is PROPOSED, not source- or owner-certified (docs/v7/FEEDBACK2_REQUIREMENT_TRACE.md):
 *   eligible = raw strong
 *              AND an active, ordered, confirmed Major leg is known at the cursor
 *              AND the full triple [at-2, at] lies inside the leg index span (inclusive)
 *              AND the full gap price band lies inside [Major Low, Major High]
 *              AND the gap direction equals the Major leg direction
 *              AND range(c2) > 0 AND gap / range(c2) >= minGapRange2 (0.10).
 * Evaluated with unrounded prices; the only tolerance is a float-noise epsilon (bounded to eight machine-epsilon units at the price scale; gap tolerance additionally capped at 1e-5 of range2; policy overrides cannot exceed these caps); no viewport/pixel input. Viewport, zoom, pan and the
 * layer toggles are presentation AFTER eligibility and never change it. Fail closed: missing evidence -> not visible.
 * Reason order when several apply (all are listed in `reasons`, the first is `reason`):
 *   FUTURE, NO_CONFIRMED_PAIR, OUTSIDE_MAJOR_LEG, OUTSIDE_MAJOR_PRICE, WEAK, WRONG_LEG_DIRECTION, INVALID_METRICS,
 *   GAP_TOO_SMALL, otherwise ELIGIBLE.
 */
(function(root,factory){
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  root.MsasFvgProjection=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const VERSION='fb2-fvg-1.0';
const DEFAULT_POLICY=Object.freeze({id:'feedback2_candidate_v1',minGapRange2:0.1,minBodyRatio3:0.6,requireDirectionMatch:true,
  fullTripleInLeg:true,fullPriceZoneInBand:true,provisional:true,
  epsilonRel:1e-9,epsilonAbs:0,tickSize:null,   // float-noise tolerance only, see tol(); never widens a rule by a real tick
  source:'Feedback 2 slide 5; 10% threshold, range2 denominator and same-direction rule APPROVED by the owner 2026-12-19; epsilon added the same day'});
const finite=Number.isFinite;
const bar=c=>c&&[c.open,c.high,c.low,c.close].every(finite)?c:null;
/** Comparison tolerance for price decisions. Decimal prices are not exact in binary (0.3/3 === 0.0999...), so an exact-10% gap or a band
    that touches ML/MH would flip on rounding. requested epsilon is capped at 8*Number.EPSILON*scale (scale is the largest absolute price).
    The threshold additionally caps tolerance at 1e-5*range2 to reject real ratio shortfalls even when range2 is tiny.
    Overrides may tighten the tolerance, never widen it beyond these bounds. */
const tol=(policy,scale)=>Math.min(Math.max(policy.epsilonAbs||0,policy.tickSize>0?policy.tickSize*1e-3:0,(policy.epsilonRel||0)*Math.abs(scale)),8*Number.EPSILON*Math.abs(scale));
const gapTol=(policy,scale,range2)=>Math.min(tol(policy,scale),range2*1e-5);

/** Role-effective time of a Major pivot at the cursor: the later of its structural confirmation and the candle where the
 *  role ledger made it the active Major High/Low (a roll can happen long after the pivot itself was confirmed). */
function roleAt(p,role,roleChanges,cursor){
  let at=finite(p.confirmedAt)?p.confirmedAt:0;
  if(Array.isArray(roleChanges))for(const r of roleChanges)
    if(r&&r.pivot_id===p.id&&r.to===role&&finite(r.at)&&r.at<=cursor&&r.at>at)at=r.at;
  return at;
}
/** The active ordered Major leg known at `cursor`, or null (unknown trend, pending/missing endpoint, wrong order, endpoint not yet known). */
function legOf(ext,cursor,roleChanges){
  if(!ext||(ext.trend!=='up'&&ext.trend!=='down'))return null;
  const mh=ext.majorHigh,ml=ext.majorLow,ok=p=>p&&Number.isInteger(p.index)&&finite(p.price);
  if(!ok(mh)||!ok(ml))return null;
  const up=ext.trend==='up',start=up?ml:mh,end=up?mh:ml;
  if(!(start.index<end.index))return null;                       // an UP leg runs ML -> MH, a DOWN leg MH -> ML
  const knownAt=Math.max(roleAt(mh,'major_high',roleChanges,cursor),roleAt(ml,'major_low',roleChanges,cursor));
  if(knownAt>cursor)return null;
  return {id:`${ext.trend}:${start.id??start.index}>${end.id??end.index}`,direction:ext.trend,
    startIndex:start.index,endIndex:end.index,high:mh.price,low:ml.price,knownAt};
}
/** Finite decision metrics from the three closed candles, or null when any of them is missing. */
function metricsOf(f,candles){
  const [c1,c2,c3]=[2,1,0].map(k=>bar(candles&&candles[f.at-k]));
  if(!c1||!c2||!c3)return null;
  const gap=f.top-f.bottom,range2=c2.high-c2.low,range3=c3.high-c3.low,body2=Math.abs(c2.close-c2.open),body3=Math.abs(c3.close-c3.open);
  const ratio=(a,b)=>b>0&&finite(a)?a/b:null;               // never Infinity / NaN: a zero denominator is null
  return {gap,range2,body2,range3,body3,
    gapRange2:ratio(gap,range2),gapBody2:ratio(gap,body2),body2OverBody3:ratio(body2,body3),
    body3Ratio:ratio(body3,range3),
    upperWick3Ratio:ratio(c3.high-Math.max(c3.open,c3.close),range3),lowerWick3Ratio:ratio(Math.min(c3.open,c3.close)-c3.low,range3),
    c2Direction:c2.close>c2.open?'up':c2.close<c2.open?'down':'flat',c3Direction:c3.close>c3.open?'up':c3.close<c3.open?'down':'flat'};
}
function decide(f,ctx){
  const {policy,cursor,candles,leg,scopeKey}=ctx;
  const c3=candles&&candles[f.at];
  const id=`${scopeKey?scopeKey+'|':''}fvg:${f.direction}:${f.at-2}-${f.at}${c3&&c3.time?'@'+c3.time:''}`;
  const d={id,at:f.at,direction:f.direction,strength:f.strength,eligible:false,reason:'',reasons:[],policyVersion:policy.id,
    source:policy.source,activeLegId:leg?leg.id:null,c3KnownAt:f.at,eligibleAt:null,metrics:null,
    thresholds:{minGapRange2:policy.minGapRange2,minBodyRatio3:policy.minBodyRatio3,epsilonRel:policy.epsilonRel,epsilonAbs:policy.epsilonAbs,tickSize:policy.tickSize}};
  if(f.at>cursor){d.reasons.push('FUTURE');d.reason='FUTURE';return d;}
  if(!leg){d.reasons.push('NO_CONFIRMED_PAIR');d.reason='NO_CONFIRMED_PAIR';return d;}
  const m=d.metrics=metricsOf(f,candles),r=d.reasons,lo=Math.min(f.top,f.bottom),hi=Math.max(f.top,f.bottom);
  if(policy.fullTripleInLeg&&!(f.at-2>=leg.startIndex&&f.at<=leg.endIndex))r.push('OUTSIDE_MAJOR_LEG');
  const eb=tol(policy,Math.max(Math.abs(hi),Math.abs(lo),Math.abs(leg.high),Math.abs(leg.low)));
  if(policy.fullPriceZoneInBand&&!(lo>=leg.low-eb&&hi<=leg.high+eb))r.push('OUTSIDE_MAJOR_PRICE');
  if(f.strength!=='strong')r.push('WEAK');
  if(policy.requireDirectionMatch&&f.direction!==leg.direction)r.push('WRONG_LEG_DIRECTION');
  if(!m||!(m.range2>0)||m.gapRange2===null)r.push('INVALID_METRICS');
  else if(!(m.gap>=policy.minGapRange2*m.range2-gapTol(policy,Math.max(Math.abs(f.top),Math.abs(f.bottom)),m.range2)))r.push('GAP_TOO_SMALL');   // gap/range2>=min, tolerant of float noise
  d.eligible=r.length===0;
  d.reason=d.eligible?'ELIGIBLE':r[0];
  if(d.eligible)d.eligibleAt=Math.max(f.at,leg.knownAt);
  return d;
}
/** projectVisibleFvgs({fvgs,candles,external,cursor,policy,roleChanges,scopeKey}) -> {version,policy,cursor,leg,visible,decisions,counts}
 *  fvgs: the raw `advanced.fvgs` ledger. candles: CLOSED candles (index = closed bar index). external: `advanced.external` AT the cursor
 *  (the prefix state, never the live head when a past bar is shown). roleChanges: optional `advanced.roleChanges`. */
function projectVisibleFvgs({fvgs,candles,external,cursor,policy,roleChanges,scopeKey=null}={}){
  if(!Array.isArray(fvgs))throw TypeError('fvgs must be an array');
  if(!Number.isInteger(cursor)||cursor<0)throw RangeError('cursor must be an integer >= 0');
  const pol={...DEFAULT_POLICY,...(policy||{})};
  const leg=legOf(external,cursor,roleChanges);
  const decisions=fvgs.filter(f=>f&&Number.isInteger(f.at)&&finite(f.top)&&finite(f.bottom))
    .map(f=>({f,d:decide(f,{policy:pol,cursor,candles,leg,scopeKey})}));
  const visible=decisions.filter(x=>x.d.eligible).map(({f,d})=>({...f,id:d.id,legId:d.activeLegId,eligibleAt:d.eligibleAt,metrics:d.metrics}));
  const counts={raw:decisions.length,visible:visible.length,hidden:decisions.length-visible.length};
  for(const {d} of decisions)if(!d.eligible)counts[d.reason]=(counts[d.reason]||0)+1;
  return {version:VERSION,policy:pol,scopeKey,cursor,leg,visible,decisions:decisions.map(x=>x.d),counts};
}
/** Zones that became eligible exactly at this closed bar and were never announced in this scope/leg/policy.
 *  state: plain {[scopeKey]:{[legId|zoneId|policyId]:1}}; a new object is returned. Every currently visible zone is
 *  remembered, so a rewind followed by a step forward never re-announces. Callers announce only on a +1 step. */
function newlyEligible(projection,state={}){
  const k=projection.scopeKey??'',seen={...(state&&state[k]||{})},fresh=[];
  for(const v of projection.visible){
    const key=`${v.legId}|${v.id}|${projection.policy.id}`;
    if(!seen[key]&&v.eligibleAt===projection.cursor)fresh.push(v);
    seen[key]=1;
  }
  return {fresh,state:{...state,[k]:seen}};
}
return {VERSION,DEFAULT_POLICY,legOf,metricsOf,projectVisibleFvgs,newlyEligible};
});
