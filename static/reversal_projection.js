/* Active Major reversal projection (feedback V7 slide 2 LOG-01; Feedback 2 slide 4 closes P-2).
 * Pure, dependency-free view selection over the APPEND-ONLY event list that
 * static/advanced_engine.js already emits. It never creates, edits or deletes
 * an event: the audit stream keeps every S+ / C / B / internal event. It only
 * answers "which ONE confirmed Major reversal annotation is active at this closed bar".
 *
 * Rule (Feedback 2, policy fb2-major-slot-v1; docs/v7/FEEDBACK2_REQUIREMENT_TRACE.md):
 *  - ONLY a confirmed S+ (`major_reversal`, layer external) can occupy the Major slot, and only
 *    when its own payload proves the break: strict Close beyond the broken Major level, tolerance 0,
 *    direction consistent with the broken pivot type (SH broken -> up, SL broken -> down), and, when
 *    the caller passes the closed candles, the payload Close equals the candle's Close;
 *  - `cisd` (B, early delivery shift, REV S5-S8: it carries a reference Open, never a Major level),
 *    `mss_weak` (C, wick only) and every internal-scope event are AUDIT-ONLY: they never occupy the
 *    slot, never supersede an S+, never raise the primary notification, even when they close on the
 *    same candle as an internal reversal (this was defect P-2);
 *  - the newest eligible S+ is active; an older eligible S+ stays active until a newer one qualifies;
 *  - duplicates (same id) count once, first delivery wins (reconnect safe).
 * Result for prefix n depends only on events with at < n (replay/rewind safe).
 */
(function(root,factory){
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  root.MsasReversalProjection=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const VERSION='fb-2.0';
const POLICY_ID='fb2-major-slot-v1';
const SLOT_KIND='major_reversal';
const LABEL='S+';
// Raw kinds that stay in the audit stream and can never become a Major annotation.
const AUDIT_ONLY={cisd:'EARLY_DELIVERY_AUDIT_ONLY',mss_weak:'WICK_ATTEMPT_AUDIT_ONLY'};
const TIE_RULE='only confirmed S+ events qualify; the newest qualified S+ is active (same bar: higher engine seq)';
const PIVOT_ID=/^(SH|SL)-(\d+)$/; // engine.js: id = type + '-' + center index

function scopeKey(scope){
  if(scope===null||scope===undefined)return null;
  if(typeof scope==='string')return scope;
  const part=v=>v===undefined||v===null?'':String(v);
  // venue / lineage are optional: appended only when known, so a context without them keeps its old key.
  const extra=[scope.venue,scope.lineage].filter(v=>v!==undefined&&v!==null&&v!=='').map(part);
  return [scope.symbol,scope.timeframe,scope.dataset].map(part).concat(extra).join('|');
}
function seqOf(ev,pos){
  const n=Number(String(ev.id).split(':').pop());
  return Number.isInteger(n)?n:pos;
}
/** Why a `major_reversal` event is NOT a qualified Major slot occupant, or null when it is.
 *  Judged from the event's own contemporaneous payload (never from the Major levels active now). */
function evidenceFailure(ev,candles){
  const d=ev.data;
  if(ev.layer==='internal')return 'INTERNAL_LAYER';
  if(ev.layer!=='external')return 'NOT_EXTERNAL';
  if(d.label!==LABEL)return 'NOT_S_PLUS';
  if(d.confirmed!==true)return 'NOT_CONFIRMED';
  if(d.tolerance!==0)return 'NONZERO_TOLERANCE';
  if(!Number.isFinite(d.close)||!Number.isFinite(d.brokenLevel))return 'MISSING_EVIDENCE';
  const m=PIVOT_ID.exec(String(d.majorPivotId??''));
  if(!m)return 'MISSING_EVIDENCE';
  // Main DOWN->UP breaks the Major HIGH (an SH pivot); Main UP->DOWN breaks the Major LOW (an SL pivot).
  if(m[1]!==(d.direction==='up'?'SH':'SL'))return 'WRONG_DIRECTION';
  if(!(d.direction==='up'?d.close>d.brokenLevel:d.close<d.brokenLevel))return 'NOT_STRICT_CLOSE_BREAK';
  const bar=Array.isArray(candles)?candles[ev.at]:null;
  if(bar&&Number.isFinite(bar.close)&&bar.close!==d.close)return 'CLOSE_MISMATCH';
  return confirmationFailure(ev);
}
/** Feedback 3 (fb3-inside-bar-gate-v1): a gated S+ must prove its Inside-Bar confirmation. Events from an older engine carry no `confirmation`
 *  and stay direct closes; a direct close breaks the Major level itself, a gated one breaks the mother candle edge BEYOND that level, and its
 *  mother candle and pending start must precede the confirming candle. */
function confirmationFailure(ev){
  const d=ev.data,c=d.confirmation;
  if(c===undefined||c==='direct_close')return c!==undefined&&Number.isFinite(d.majorLevel)&&d.majorLevel!==d.brokenLevel?'CONFIRMATION_LEVEL_MISMATCH':null;
  if(c!=='inside_bar_breakout')return 'UNKNOWN_CONFIRMATION';
  if(!Number.isInteger(d.motherIndex)||d.motherIndex<0||d.motherIndex>=ev.at||!Number.isInteger(d.pendingSince)||d.pendingSince<0||d.pendingSince>=ev.at||
     !Number.isFinite(d.majorLevel))return 'MISSING_CONFIRMATION_EVIDENCE';
  if(!(d.direction==='up'?d.brokenLevel>d.majorLevel:d.brokenLevel<d.majorLevel))return 'CONFIRMATION_LEVEL_MISMATCH';
  return null;
}
function anchorOf(ev){
  const d=ev.data,m=PIVOT_ID.exec(String(d.majorPivotId));
  const pivotIndex=m?Number(m[2]):null,gated=d.confirmation==='inside_bar_breakout';
  // A gated S+ breaks the edge of the mother candle, so its level belongs to that candle, not to the Major pivot it passed.
  return {label:LABEL,direction:d.direction,at:ev.at,knownAt:ev.at,
    level:d.brokenLevel,levelSource:gated?'motherEdge':'brokenLevel',lineStartIndex:gated?d.motherIndex:pivotIndex,pivotIndex,
    majorPivotId:d.majorPivotId,confirmation:gated?'inside_bar_breakout':'direct_close',
    majorLevel:Number.isFinite(d.majorLevel)?d.majorLevel:d.brokenLevel,motherIndex:gated?d.motherIndex:null,pendingSince:gated?d.pendingSince:null};
}
/** selectActiveReversal(events, visibleLen, opts?)
 *  events: engine event array (advanced events, or the stream's combined list).
 *  visibleLen: number of visible CLOSED bars; only events with at < visibleLen count.
 *  opts.scope: {symbol,timeframe,dataset[,venue,lineage]} or string; an event that carries its own
 *    `scope` with a different key is excluded (engine events carry none: the caller
 *    passes only the current context's events).
 *  opts.candles: optional closed candles; when given, an S+ payload Close must equal the candle Close.
 *  -> {version, policy, scopeKey, cursor, active, anchor, superseded, rejected, reason, tieRule, counts}
 *     rejected: [{id,kind,at,reason}] for S+ whose evidence fails and for B/C kept audit-only (never silent).
 */
function selectActiveReversal(events,visibleLen,opts={}){
  if(!Array.isArray(events))throw TypeError('events must be an array');
  if(!Number.isInteger(visibleLen)||visibleLen<0)throw RangeError('visibleLen must be an integer >= 0');
  const key=scopeKey(opts.scope);
  const seen=new Set(),pool=[],rejected=[];
  const counts={eligible:0,duplicates:0,future:0,notSlot:0,otherScope:0,malformed:0,auditOnly:0,rejected:0};
  events.forEach((ev,pos)=>{
    if(!ev||typeof ev!=='object'){counts.malformed++;return;}
    const audit=AUDIT_ONLY[ev.kind];
    if(ev.kind!==SLOT_KIND&&!audit){counts.notSlot++;return;}
    const d=ev.data;
    if(typeof ev.id!=='string'||!Number.isInteger(ev.at)||ev.at<0||!d||typeof d!=='object'||
       (d.direction!=='up'&&d.direction!=='down')){counts.malformed++;return;}
    if(ev.at>=visibleLen){counts.future++;return;}
    if(key!==null&&ev.scope!==undefined&&scopeKey(ev.scope)!==key){counts.otherScope++;return;}
    if(seen.has(ev.id)){counts.duplicates++;return;}
    seen.add(ev.id);
    const why=audit||evidenceFailure(ev,opts.candles);
    if(why){
      if(audit)counts.auditOnly++;else counts.rejected++;
      rejected.push({id:ev.id,kind:ev.kind,at:ev.at,reason:why});
      return;
    }
    pool.push({ev,at:ev.at,seq:seqOf(ev,pos)});
  });
  counts.eligible=pool.length;
  pool.sort((a,b)=>a.at-b.at||a.seq-b.seq);
  const top=pool.length?pool[pool.length-1]:null;
  return {version:VERSION,policy:POLICY_ID,scopeKey:key,cursor:visibleLen-1,
    active:top?top.ev:null,anchor:top?anchorOf(top.ev):null,
    superseded:pool.slice(0,-1).map(x=>x.ev.id),rejected,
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
return {VERSION,POLICY_ID,TIE_RULE,SLOT_KINDS:[SLOT_KIND],AUDIT_ONLY_KINDS:Object.keys(AUDIT_ONLY),scopeKey,selectActiveReversal,primaryNotification};
});
