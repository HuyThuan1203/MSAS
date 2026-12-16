/* Active Major reversal projection (feedback V7 slide 2, LOG-01).
 * Pure, dependency-free view selection over the APPEND-ONLY event list that
 * static/advanced_engine.js already emits. It never creates, edits or deletes
 * an event: the audit stream keeps every S+ / C / B / internal event. It only
 * answers "which ONE Major reversal annotation is active at this closed bar".
 *
 * Rule (owner decision 2026-12, see docs/v7/FEEDBACK_ENGINE_NOTES.md):
 *  - slot kinds: `major_reversal` (MSS S+) and `cisd` (CISD B); the newest one
 *    visible at the cursor is active, irrespective of direction;
 *  - `mss_weak` (C) and every internal-scope event never occupy the slot;
 *  - same closed bar: S+ wins over B (PROVISIONAL tie rule; the engine already
 *    suppresses C/B on an S+ bar, advanced_engine.js `advance`), then the
 *    higher engine sequence number from the deterministic id `kind:at:seq`;
 *  - duplicates (same id) count once, first delivery wins (reconnect safe).
 * Result for prefix n depends only on events with at < n (replay/rewind safe).
 */
(function(root,factory){
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  root.MsasReversalProjection=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const VERSION='fb-1.0';
// kind -> [label, priority on the same bar, field that carries the anchor level]
const SLOT={major_reversal:['S+',2,'brokenLevel'],cisd:['B',1,'referenceOpen']};
const TIE_RULE='same bar: S+ before B (provisional), then higher engine seq';
const PIVOT_ID=/^(SH|SL)-(\d+)$/; // engine.js: id = type + '-' + center index

function scopeKey(scope){
  if(scope===null||scope===undefined)return null;
  if(typeof scope==='string')return scope;
  return [scope.symbol,scope.timeframe,scope.dataset].map(v=>v===undefined||v===null?'':String(v)).join('|');
}
function seqOf(ev,pos){
  const n=Number(String(ev.id).split(':').pop());
  return Number.isInteger(n)?n:pos;
}
function anchorOf(ev){
  const [label,,field]=SLOT[ev.kind],d=ev.data,raw=d[field];
  let lineStartIndex=null,pivotIndex=null;
  if(ev.kind==='major_reversal'){
    const m=PIVOT_ID.exec(String(d.majorPivotId??''));
    if(m)pivotIndex=lineStartIndex=Number(m[2]);
  }else if(Number.isInteger(d.referenceStartIndex))lineStartIndex=d.referenceStartIndex;
  return {label,direction:d.direction,at:ev.at,knownAt:ev.at,
    level:Number.isFinite(raw)?raw:null,levelSource:field,lineStartIndex,pivotIndex,
    majorPivotId:ev.kind==='major_reversal'?(d.majorPivotId??null):null};
}
/** selectActiveReversal(events, visibleLen, opts?)
 *  events: engine event array (advanced events, or the stream's combined list).
 *  visibleLen: number of visible CLOSED bars; only events with at < visibleLen count.
 *  opts.scope: {symbol,timeframe,dataset} or string; an event that carries its own
 *    `scope` with a different key is excluded (engine events carry none: the caller
 *    passes only the current context's events).
 *  -> {version, scopeKey, cursor, active, anchor, superseded, reason, tieRule, counts}
 */
function selectActiveReversal(events,visibleLen,opts={}){
  if(!Array.isArray(events))throw TypeError('events must be an array');
  if(!Number.isInteger(visibleLen)||visibleLen<0)throw RangeError('visibleLen must be an integer >= 0');
  const key=scopeKey(opts.scope);
  const seen=new Set(),pool=[];
  const counts={eligible:0,duplicates:0,future:0,notSlot:0,otherScope:0,malformed:0};
  events.forEach((ev,pos)=>{
    if(!ev||typeof ev!=='object'){counts.malformed++;return;}
    if(!SLOT[ev.kind]||ev.layer==='internal'){counts.notSlot++;return;}
    const d=ev.data;
    if(typeof ev.id!=='string'||!Number.isInteger(ev.at)||ev.at<0||!d||
       (d.direction!=='up'&&d.direction!=='down')||(d.label!==undefined&&d.label!==SLOT[ev.kind][0])){counts.malformed++;return;}
    if(ev.at>=visibleLen){counts.future++;return;}
    if(key!==null&&ev.scope!==undefined&&scopeKey(ev.scope)!==key){counts.otherScope++;return;}
    if(seen.has(ev.id)){counts.duplicates++;return;}
    seen.add(ev.id);
    pool.push({ev,at:ev.at,prio:SLOT[ev.kind][1],seq:seqOf(ev,pos)});
  });
  counts.eligible=pool.length;
  pool.sort((a,b)=>a.at-b.at||a.prio-b.prio||a.seq-b.seq);
  const top=pool.length?pool[pool.length-1]:null;
  return {version:VERSION,scopeKey:key,cursor:visibleLen-1,
    active:top?top.ev:null,anchor:top?anchorOf(top.ev):null,
    superseded:pool.slice(0,-1).map(x=>x.ev.id),
    reason:top?'latest_eligible':'none',tieRule:TIE_RULE,counts};
}
/** primaryNotification(projection, state?) -> {notify, event, state}
 *  state is a plain per-scope high-water mark {[scopeKey]: {at, id}} (never mutated;
 *  a new object is returned). Notify only when the active event closed ON the cursor
 *  bar and is newer than anything already announced in that scope, so duplicates,
 *  reconnects, rerenders, rewinds/seeks and context switches never re-announce.
 *  Feed the returned state back on the next call.
 */
function primaryNotification(projection,state={}){
  const a=projection&&projection.active,s=state||{};
  if(!a||a.at!==projection.cursor)return {notify:false,event:null,state:s};
  const k=projection.scopeKey??'',seen=s[k];
  if(seen&&(a.at<seen.at||(a.at===seen.at&&a.id===seen.id)))return {notify:false,event:null,state:s};
  return {notify:true,event:a,state:{...s,[k]:{at:a.at,id:a.id}}};
}
return {VERSION,TIE_RULE,SLOT_KINDS:Object.keys(SLOT),scopeKey,selectActiveReversal,primaryNotification};
});
