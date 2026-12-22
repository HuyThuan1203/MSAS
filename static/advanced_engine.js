/* Advanced structure overlay V1: major/external and minor/internal structural roles.
 * Sources: Cau_truc_nang_cao_-_Final.pptx slides 3-14.
 * This module consumes pre-confirmed alternating pivots from engine.js and CLOSED candles.
 * It does not alter raw 3-bar pivot detection, mother zones, or their audit semantics.
 * Assumptions which are not fully specified by slides are documented in docs/advanced/.
 */
(function(root,factory){
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  root.AdvancedStructureEngine=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const VALID_TRENDS=new Set(['unknown','up','down']);
// PPT 'Mau_hinh_xac_nhan_ao_chieu_-_Final' slide 8: zero tolerance.
// A wick only is a weak MSS attempt (C); only a CLOSE strictly beyond the
// active Major confirms MSS S+ and reverses the main trend.
const MSS_TOLERANCE=0;
// Feedback 3 (docs/v7/FEEDBACK3_SPEC.md). Pullback filter, slides 8-11:
// delta = 2y/(x1+x2); the pivot before the new Major edge ("level 1") is the
// opposing Major only when deltaMin < delta < deltaMax (strict), else the
// opposing Major is the previous pivot of the same type ("level 2").
const DEFAULT_POLICY=Object.freeze({deltaMin:.2,deltaMax:.4});
const DELTA_LIMIT=2,DELTA_EPS=1e-9; // EPS absorbs binary rounding only: an exact bound stays excluded
function normalizePolicy(policy){
 const out={...DEFAULT_POLICY};
 if(policy!==undefined&&policy!==null){
  if(typeof policy!=='object'||Array.isArray(policy))throw Error('Structure policy must be an object.');
  for(const k of Object.keys(out))if(policy[k]!==undefined)out[k]=policy[k];
 }
 const {deltaMin:a,deltaMax:b}=out;
 if(typeof a!=='number'||typeof b!=='number'||!(a>=0&&a<b&&b<=DELTA_LIMIT))throw Error('Structure policy: 0 <= deltaMin < deltaMax <= 2 required.');
 return out;
}
const level=p=>p?{id:p.id,index:p.index,type:p.type,price:p.price,confirmedAt:p.structConfirmedAt??p.confirmedAt??null}:null;
const latest=(pivots,type)=>{for(let i=pivots.length-1;i>=0;i--)if(pivots[i].type===type)return pivots[i];return null;};
/** Slides 8-11 on ONE candidate edge: h[i] = the new HH (Main UP; LL mirrored).
 * level1 = h[i-1], the turn before it = h[i-2], level2 = h[i-3] (path alternates).
 * The push/pullback model only exists on a real staircase (level1 is a HL of
 * level2, the edge is a HH of the earlier top, and price did pull back between
 * them); otherwise level1 stands. */
function assessPullback(h,edge,policy){
 const i=h.findIndex(p=>p.id===edge.id),up=edge.type==='SH',sign=up?1:-1;
 const l1=h[i-1],top=h[i-2],l2=h[i-3];
 if(!l1||l1.type===edge.type)return null;
 const base={level1:level(l1),level2:l2?level(l2):null,top:top?level(top):null,x1:null,x2:null,y:null,delta:null,
             min:policy.deltaMin,max:policy.deltaMax};
 if(!top||!l2)return {...base,verdict:'not_enough_swings',selected:'level1'};
 if(!(sign*(l1.price-l2.price)>0&&sign*(edge.price-top.price)>0&&sign*(top.price-l1.price)>0))return {...base,verdict:'not_a_staircase',selected:'level1'};
 const x1=sign*(top.price-l2.price),x2=sign*(edge.price-l1.price),y=sign*(top.price-l1.price),delta=2*y/(x1+x2);
 const verdict=delta-policy.deltaMin<=DELTA_EPS?'pullback_too_small':policy.deltaMax-delta<=DELTA_EPS?'pullback_too_deep':'accepted';
 return {...base,x1,x2,y,delta,verdict,selected:verdict==='accepted'?'level1':'level2'};
}
// REV2 slides 3-5: FVG between 3 consecutive CLOSED candles. Up: low(c3)>high(c1);
// down: high(c3)<low(c1). Strong iff c2,c3 both move with the gap, c2 body > c3
// body, and c3 has a wide body / short wicks. The PPT gives no numeric cut-off for
// "wide body": FVG_MIN_BODY_RATIO is a PROVISIONAL policy (body/range of c3).
const FVG_MIN_BODY_RATIO=0.6;
const body=c=>Math.abs(c.close-c.open);
// Gateway close_ms is the exclusive interval end. For legacy input with
// no interval metadata, reject irregular spacing when UTC times are present.
// Equally spaced missing intervals cannot be detected without the timeframe.
function contiguous(a,b){
 if(a.lineage_id!==b.lineage_id || a.series_key!==b.series_key)return false;
 if(a.close_ms!==undefined || b.close_ms!==undefined)
  return Number.isSafeInteger(a.close_ms)&&a.close_ms===b.open_ms;
 return true;
}
// Imported files carry only `time`. Two equal steps are not enough: a 30-min
// step in an M15 file means a missing candle. `minStep` is the smallest step
// seen so far in this series (causal; a hole before the first regular step
// cannot be detected from the data alone).
function consecutive(c1,c2,c3,minStep){
 if(!contiguous(c1,c2)||!contiguous(c2,c3))return false;
 if(c1.close_ms!==undefined)return true;
 const times=[c1,c2,c3].map(c=>c.open_ms??Date.parse(c.time));
 if(!times.every(Number.isFinite))return true;
 const step=times[1]-times[0];
 return step>0&&times[2]-times[1]===step&&!(step>minStep);
}
function classifyFVG(c1,c2,c3,at,minStep){
 if(![c1,c2,c3].every(c=>c&&[c.open,c.high,c.low,c.close].every(Number.isFinite)))return null;
 if(!consecutive(c1,c2,c3,minStep))return null;
 const direction=c3.low>c1.high?'up':c3.high<c1.low?'down':null;
 if(!direction)return null;
 const withGap=c=>direction==='up'?c.close>c.open:c.close<c.open;
 const range=c3.high-c3.low, bodyRatio=range>0?body(c3)/range:0;
 const checks={c2WithGap:withGap(c2),c3WithGap:withGap(c3),c2LongerThanC3:body(c2)>body(c3),
               c3WideBody:bodyRatio>=FVG_MIN_BODY_RATIO};
 return {at,direction,strength:Object.values(checks).every(Boolean)?'strong':'weak',
         top:direction==='up'?c3.low:c1.low,bottom:direction==='up'?c1.high:c3.high,
         c3BodyRatio:bodyRatio,checks,source:'REV2:S3-S5',policy:{minBodyRatio:FVG_MIN_BODY_RATIO,provisional:true}};
}
// Strongest FVG in `direction` whose 3rd candle closed in [at-2, at] (causal).
function reversalFVG(s,at,direction){
 // Preserve earliest strong / latest weak tie-breaking. The ledger is ordered.
 let chosen=null;
 for(let i=s.fvgs.length-1;i>=0;i--){
  const f=s.fvgs[i];
  if(f.at<at-2)break;
  if(f.direction!==direction||f.at>at)continue;
  let ok=true;
  for(let t=at;t>f.at;t--)if(!consecutive(s.closed[t-2],s.closed[t-1],s.closed[t],s.minStep))ok=false;
  if(ok&&(!chosen||f.strength==='strong'))chosen=f;
 }
 return chosen;
}
function pairTrend(pivots){
 const hs=pivots.filter(p=>p.type==='SH'),ls=pivots.filter(p=>p.type==='SL');
 if(hs.length<2||ls.length<2)return 'unknown';
 const H=hs.at(-1).price-hs.at(-2).price,L=ls.at(-1).price-ls.at(-2).price;
 if(H>0&&L>0)return 'up';if(H<0&&L<0)return 'down';return 'unknown';
}
function makeState(policy){return {
 policy:normalizePolicy(policy),range:null,
 at:-1,previousClose:null,history:[],events:[],fvgs:[],roleChanges:[],closed:[],
 mss:{tolerance:MSS_TOLERANCE,last:null,lastWeak:null,weakAttempt:null,pending:null},
 cisd:{reference:null,last:null,emitted:[]},
 external:{trend:'unknown',phase:'uninitialized',majorHigh:null,majorLow:null,breakAt:null,breakLevel:null,pullback:null},
 internal:{trend:'unknown',phase:'uninitialized',internalHigh:null,internalLow:null,protectedHigh:null,protectedLow:null,pendingDirection:null,pendingBreakAt:null,confirmed:false},
 segmentStart:-1,majorRoleAt:-1
};}
function log(s,at,kind,layer,title,detail,refs=[],source='ADV:S14',severity='info',data=null){
 if(data&&['major_reversal','mss_weak','cisd'].includes(kind)&&data.direction){
  const f=data.fvg=reversalFVG(s,at,data.direction);
  if(f)detail+=` FVG ${f.direction==='up'?'↑':'↓'} ${f.strength==='strong'?'mạnh':'yếu'} (nến thứ 3 đóng tại ${f.at}) bổ trợ độ mạnh đảo chiều.`;
 }
 const ev={id:`${kind}:${at}:${s.events.length}`,at,kind,layer,title,detail,severity,source,refs,data};
 s.events.push(ev);return ev;
}
function changeRole(s,at,p,from,to,reason){if(!p)return; s.roleChanges.push({at,pivot_id:p.id,pivot_index:p.index,from,to,reason});}
function clearInternal(s,at){
 // End active Internal roles when the parent range is retired (ADV 8–11).
 changeRole(s,at,s.internal.internalHigh,'internal_sh','historical_swing','internal_reset');
 changeRole(s,at,s.internal.internalLow,'internal_sl','historical_swing','internal_reset');
 s.internal={trend:'unknown',phase:'collecting',internalHigh:null,internalLow:null,protectedHigh:null,protectedLow:null,pendingDirection:null,pendingBreakAt:null,confirmed:false};}
function validInternalPivots(s){
 const ext=s.external;
 if(!ext.majorHigh||!ext.majorLow)return [];
 const lo=ext.majorLow.price,hi=ext.majorHigh.price;
 // Production accepted pivots are ordered by center. The lower bound
 // avoids rescanning every previous Major segment on each closed candle.
 let start=s.history.length;
 while(start&&s.history[start-1].index>s.segmentStart)start--;
 return s.history.slice(start).filter(p=>p.price>=lo && p.price<=hi);
}
function protectedLevel(pivots,direction){
 // A local downtrend reverses against the HIGH preceding the latest genuine LL.
 // It is not necessarily the latest SH (slide 13: point 12 must break 8, not 10).
 // Symmetric for an uptrend: use the low preceding its latest HH.
 const kind=direction==='down'?'SL':'SH',reverse=direction==='down'?'SH':'SL';
 const same=pivots.filter(p=>p.type===kind);
 if(same.length<2)return null;
 for(let i=same.length-1;i>0;i--){
  const progressed=direction==='down'?same[i].price<same[i-1].price:same[i].price>same[i-1].price;
  if(!progressed)continue;
  const before=pivots.filter(p=>p.type===reverse && p.index<same[i].index).at(-1);
  if(before)return level(before);
 }
 return null;
}
function refreshInternal(s,at){
 const set=validInternalPivots(s),prevHigh=s.internal.internalHigh,prevLow=s.internal.internalLow;
 s.internal.internalHigh=level(latest(set,'SH'));
 s.internal.internalLow=level(latest(set,'SL'));
 if(prevHigh?.id!==s.internal.internalHigh?.id){
  if(prevHigh)changeRole(s,at,prevHigh,'internal_sh','historical_swing','newer_internal_high');
  if(s.internal.internalHigh)changeRole(s,at,s.internal.internalHigh,'confirmed_swing','internal_sh','latest_internal_high');
 }
 if(prevLow?.id!==s.internal.internalLow?.id){
  if(prevLow)changeRole(s,at,prevLow,'internal_sl','historical_swing','newer_internal_low');
  if(s.internal.internalLow)changeRole(s,at,s.internal.internalLow,'confirmed_swing','internal_sl','latest_internal_low');
 }
 const direction=pairTrend(set);
 // Protected levels are retained through a pullback. A weaker intermediate high
 // does not supersede the high protecting the last lower low (ADV slide 13).
 if(s.internal.trend==='down')s.internal.protectedHigh=protectedLevel(set,'down');
 if(s.internal.trend==='up')s.internal.protectedLow=protectedLevel(set,'up');
 if(s.internal.pendingDirection){
  const newHigh=latest(set,'SH'),newLow=latest(set,'SL');
  const confirmedSequence=s.internal.pendingDirection==='up' ?
    (newHigh && newLow && newHigh.index>=s.internal.pendingBreakAt && newLow.index>newHigh.index) :
    (newLow && newHigh && newLow.index>=s.internal.pendingBreakAt && newHigh.index>newLow.index);
  if(direction===s.internal.pendingDirection && confirmedSequence){
   s.internal.trend=direction;s.internal.confirmed=true;s.internal.phase='confirmed';
   s.internal.protectedHigh=protectedLevel(set,'down');s.internal.protectedLow=protectedLevel(set,'up');
   s.internal.pendingDirection=null;s.internal.pendingBreakAt=null;
   log(s,at,'internal_confirmed','internal','Internal '+(direction==='up'?'TĂNG':'GIẢM')+' đã xác nhận',
      'Cặp HH+HL hoặc LH+LL của các Swing Internal đã xác nhận hướng mới.',
      [s.internal.internalHigh?.id,s.internal.internalLow?.id].filter(Boolean),'ADV:S13-14','success',{direction});
  }
 }else if(s.internal.trend==='unknown'&&direction!=='unknown'){
  s.internal.trend=direction;s.internal.confirmed=true;s.internal.phase='confirmed';
  s.internal.protectedHigh=protectedLevel(set,'down');s.internal.protectedLow=protectedLevel(set,'up');
  log(s,at,'internal_established','internal','Nhận diện Internal '+(direction==='up'?'TĂNG':'GIẢM'),
      'Các Swing nằm trong biên Major đáp ứng '+(direction==='up'?'HH+HL':'LH+LL')+'; không thay đổi xu hướng Major.',
      [s.internal.internalHigh?.id,s.internal.internalLow?.id].filter(Boolean),'ADV:S6-7','info',{direction});
 }
}
const pick=(h,a)=>h.find(p=>p.id===a[a.selected].id);
function setMajor(s,at,trend,high,low,reason,pullback=null){
 const e=s.external,oldHighId=e.majorHigh?.id,oldLowId=e.majorLow?.id;
 if(e.majorHigh&&e.majorHigh.id!==high?.id)changeRole(s,at,e.majorHigh,'major_high','historical_major','major_rolled');
 if(e.majorLow&&e.majorLow.id!==low?.id)changeRole(s,at,e.majorLow,'major_low','historical_major','major_rolled');
 e.trend=trend;e.phase='confirmed';e.majorHigh=level(high);e.majorLow=level(low);e.breakAt=null;e.breakLevel=null;e.pullback=pullback;
 clearInternal(s,at);
 if(high&&high.id!==oldHighId)changeRole(s,at,high,'confirmed_swing','major_high',reason);
 if(low&&low.id!==oldLowId)changeRole(s,at,low,'confirmed_swing','major_low',reason);
 s.segmentStart=trend==='up'?high.index:low.index;
 s.majorRoleAt=at;
}
function initialize(s,at){
 if(s.external.phase!=='uninitialized')return;
 const trend=pairTrend(s.history);
 if(trend==='unknown')return;
 const edge=latest(s.history,trend==='up'?'SH':'SL');
 const pullback=assessPullback(s.history,edge,s.policy);
 const opposite=pullback?pick(s.history,pullback):null;
 if(!opposite)return;
 const H=trend==='up'?edge:opposite,L=trend==='up'?opposite:edge;
 setMajor(s,at,trend,H,L,'initial_major_pair',pullback);
 log(s,at,'major_established','external','Khởi tạo cấu trúc chính '+(trend==='up'?'TĂNG':'GIẢM'),
     `Major High ${H.price}; Major Low ${L.price}. Xác định từ Swing đã được chấp nhận theo HH+HL / LH+LL.`,
     [H.id,L.id],'ADV:S5,S14','success',{direction:trend,majorHigh:H.price,majorLow:L.price,pullback});
}
function pullbackText(a){
 if(!a||a.delta===null)return '';
 const pct=v=>(v*100).toFixed(1)+'%';
 return ` Delta = 2y/(x1+x2) = ${pct(a.delta)} (cho phép ${pct(a.min)} – ${pct(a.max)}): `+
  (a.selected==='level1'?`giữ mức 1 ${a.level1.price}.`:`sóng hồi ${a.verdict==='pullback_too_small'?'quá nhỏ':'quá sâu'}, bỏ mức 1 ${a.level1.price}, lùi về mức 2 ${a.level2.price}.`);
}
/** Major update on a newly CONFIRMED swing (user rule 2026-11-21; ADV slide 11).
 * Main UP: an accepted SH strictly above the active Major High (or above the
 * broken level while the new MH is still unknown after S+) immediately becomes
 * the Major High, and the Major Low moves to the latest accepted SL preceding
 * that SH (the low the new leg started from). Main DOWN is symmetric.
 * Runs at the candle that confirms the swing; never earlier, never later.
 */
function rollMajorOnSwing(s,at,p){
 const e=s.external;
 if(e.trend!=='up'&&e.trend!=='down')return false;
 const up=e.trend==='up';
 if(p.type!==(up?'SH':'SL'))return false;
 const edge=up?(e.majorHigh?e.majorHigh.price:e.breakLevel):(e.majorLow?e.majorLow.price:e.breakLevel);
 if(edge===null||edge===undefined)return false;
 if(!(up?p.price>edge+MSS_TOLERANCE:p.price<edge-MSS_TOLERANCE))return false;
 const pullback=assessPullback(s.history,p,s.policy);
 const opposite=pullback?pick(s.history,pullback):null;
 const keep=up?e.majorLow:e.majorHigh;
 if(!opposite&&!keep)return false;
 const high=up?p:(opposite||keep),low=up?(opposite||keep):p;
 const wasPending=e.phase!=='confirmed';
 setMajor(s,at,e.trend,high,low,'swing_outside_major',pullback);
 log(s,at,'major_updated','external','Đã cập nhật Major High / Major Low',
     up?`Swing High ${p.price} đã xác nhận nằm ngoài Major High ${edge}: Major High → ${high.price}; Major Low → ${low.price}.${pullbackText(pullback)}`:
        `Swing Low ${p.price} đã xác nhận nằm ngoài Major Low ${edge}: Major Low → ${low.price}; Major High → ${high.price}.${pullbackText(pullback)}`,
     [high.id,low.id],'ADV:S11,S13-14;USER:2026-11-21','success',
     {direction:e.trend,majorHigh:high.price,majorLow:low.price,majorHighIndex:high.index,majorLowIndex:low.index,
      previousEdge:edge,afterPending:wasPending,selection:'confirmed_swing_outside_major',pullback});
 return true;
}
/** Most recent candle cluster moving in the OLD main trend, within the latest
 * eligible swing wave. The Open of its FIRST candle is the CISD reference.
 * The wave boundary uses confirmed opposite swing evidence only, never future
 * pivots. See REV slides 5-8; the exact wave-boundary tie-break is provisional.
 */
function lastOldDirectionCluster(s,at,trend){
 const oldBearish=trend==='down';
 const oppositeType=oldBearish?'SH':'SL';
 const opposite=latest(s.history,oppositeType);
 const waveStart=Math.max(0,s.segmentStart,opposite?.index??0);
 const oldDirection=c=>c && Number.isFinite(c.open)&&
    (oldBearish?c.close<c.open:c.close>c.open);
 let end=-1;
 for(let i=at-1;i>=waveStart;i--){if(oldDirection(s.closed[i])){end=i;break;}}
 if(end<0)return null;
 let start=end;
 while(start-1>=waveStart&&oldDirection(s.closed[start-1]))start--;
 return {direction:trend,startIndex:start,endIndex:end,open:s.closed[start].open,
         waveStartIndex:waveStart,opposingSwingId:opposite?.id??null};
}
function scanReversalSignals(s,at,bar,previousMajor){
 const {trend,majorHigh,majorLow}=previousMajor;
 if(!['up','down'].includes(trend)||!Number.isFinite(bar.open))return;
 const isDown=trend==='down';
 const threshold=isDown?majorHigh:majorLow;
 if(threshold&&Number.isFinite(isDown?bar.high:bar.low)){
  // C: only wick crosses the Major boundary; the body stays inside it.
  const wickBreak=isDown?bar.high>threshold.price+MSS_TOLERANCE:bar.low<threshold.price-MSS_TOLERANCE;
  // REV slide 4 / MSS_CISD_RULEBOOK: C needs Close strictly back inside
  // (Close < MH in Main DOWN). Close exactly on the level is neither S+ nor C.
  const bodyInside=isDown?bar.open<=threshold.price && bar.close<threshold.price:
                           bar.open>=threshold.price && bar.close>threshold.price;
  const weak=wickBreak&&bodyInside;
  const key=trend+':'+threshold.id;
  if(weak&&s.mss.weakAttempt!==key){
   const direction=isDown?'up':'down';
   const ev=log(s,at,'mss_weak','external','MSS C · nỗ lực đảo chiều yếu',
      `Râu nến vượt ${isDown?'Major High':'Major Low'} ${threshold.price}, nhưng Close ${bar.close} trở lại biên. Main ${trend==='up'?'TĂNG':'GIẢM'} giữ nguyên.`,
      [threshold.id],'REV:S4,S8','warning',
      {label:'C',direction,mainTrend:trend,close:bar.close,wick:isDown?bar.high:bar.low,
       brokenLevel:threshold.price,majorPivotId:threshold.id,confirmed:false,tolerance:MSS_TOLERANCE});
   s.mss.lastWeak={at,label:'C',eventId:ev.id,majorPivotId:threshold.id};
  }
  s.mss.weakAttempt=weak?key:null;
 }else s.mss.weakAttempt=null;
 // B: this candle must oppose the old direction; a close through the FIRST
 // old-direction candle's Open of the LAST contiguous group is required.
 const ref=lastOldDirectionCluster(s,at,trend);
 s.cisd.reference=ref;
 if(!ref)return;
 const reversesDelivery=isDown?bar.close>bar.open:bar.close<bar.open;
 const crossed=isDown?bar.close>ref.open+MSS_TOLERANCE:bar.close<ref.open-MSS_TOLERANCE;
 const key=trend+':'+ref.startIndex;
 if(reversesDelivery&&crossed&&!s.cisd.emitted.includes(key)){
  const direction=isDown?'up':'down';
  const ev=log(s,at,'cisd','delivery','CISD B · thay đổi hành vi giá',
    `Close ${bar.close} vượt Open ${ref.open} của nến đầu cụm ${trend==='down'?'GIẢM':'TĂNG'} cuối cùng. Đây chỉ là tín hiệu sớm; Major vẫn ${trend==='up'?'TĂNG':'GIẢM'}.`,
    [],'REV:S5-S8','warning',
    {label:'B',direction,mainTrend:trend,close:bar.close,referenceOpen:ref.open,
     referenceStartIndex:ref.startIndex,referenceEndIndex:ref.endIndex,
     waveStartIndex:ref.waveStartIndex,confirmed:false,tolerance:MSS_TOLERANCE});
  s.cisd.emitted.push(key);
  s.cisd.last={at,label:'B',eventId:ev.id,referenceOpen:ref.open,
                referenceStartIndex:ref.startIndex,majorDirectionUnchanged:true};
 }
}
/** Inside-Bar range of the closed prefix, same rule as engine.js zones (inclusive,
 * children never replace the mother). Returns {inside, range, broken}: `broken`
 * is the range this candle left. Close-only fixtures have no range. */
function trackRange(s,at,bar){
 const fits=r=>r&&bar.high!==null&&bar.low!==null&&bar.high<=r.high&&bar.low>=r.low;
 if(fits(s.range))return {inside:true,range:s.range,broken:null};
 const broken=s.range,m=s.closed[at-1];
 s.range=null;
 if(m&&m.high!==null&&m.low!==null){
  const next={mother:at-1,high:m.high,low:m.low};
  if(fits(next)){s.range=next;return {inside:true,range:next,broken};}
 }
 return {inside:false,range:null,broken};
}
/** S+ : strict Close beyond the ACTIVE opposing Major (tolerance 0), confirmed
 * at once unless that Close is still held by an Inside-Bar range (Feedback 3
 * slides 5-7): then the MSS is PENDING until a candle that is not an inside bar
 * closes strictly beyond the mother candle, and the MSS level becomes that edge.
 * The pending MSS ends without S+ when the range breaks on the other side or the
 * opposing Major itself changes. Returns true when Main was reversed.
 */
function strictReversal(s,at,bar){
 const e=s.external,down=e.trend==='up',major=down?e.majorLow:e.majorHigh,close=bar.close;
 const {inside,range,broken}=trackRange(s,at,bar);
 if(!major)return false;
 const beyond=(v,edge)=>down?v<edge-MSS_TOLERANCE:v>edge+MSS_TOLERANCE;
 const near=r=>down?r.low:r.high,escaped=r=>bar.high!==null&&bar.low!==null&&(down?bar.high>r.high:bar.low<r.low);
 let p=s.mss.pending;
 const crossed=beyond(close,major.price);
 // This Close is held: an inside bar, or a bar that left the range without closing beyond its reversal side.
 const holder=inside?range:broken&&!beyond(close,near(broken))?broken:null;
 if(crossed&&holder){
  const edge=near(holder);
  const moved=p&&beyond(edge,p.edge)?p.edge:null;
  if(!p||moved!==null){
   // A new range may only move the confirm level away from the Major and never narrows the opposite edge.
   p=s.mss.pending=p?{...p,edge,motherIndex:holder.mother,rangeHigh:Math.max(p.rangeHigh,holder.high),rangeLow:Math.min(p.rangeLow,holder.low)}:{direction:down?'down':'up',at,majorPivotId:major.id,majorLevel:major.price,edge,motherIndex:holder.mother,rangeHigh:holder.high,rangeLow:holder.low};
   log(s,at,'mss_pending','external','MSS chờ xác nhận · Close còn trong Inside Bar',
     `Close ${close} đã vượt ${down?'Major Low':'Major High'} ${major.price} nhưng còn trong phạm vi nến mẹ [${holder.low}; ${holder.high}]. Chờ Close ${down?'<':'>'} ${edge}; Main giữ nguyên.`,
     [major.id],'FB3:S5-S7','warning',{direction:p.direction,close,majorLevel:major.price,majorPivotId:major.id,confirmLevel:edge,movedFrom:moved,motherIndex:holder.mother,confirmed:false});
  }
  return false;
 }
 if(inside)return false;
 if(p&&!beyond(close,p.edge)){
  if(!crossed&&escaped({high:p.rangeHigh,low:p.rangeLow}))cancelPending(s,at,'range_broken_opposite');
  return false;
 }
 if(!crossed)return false;
 const brokenLevel=p?p.edge:major.price,kept=down?e.majorHigh:e.majorLow;
 changeRole(s,at,major,down?'major_low':'major_high',down?'broken_major_low':'broken_major_high','external_reversal');
 e.trend=down?'down':'up';e.phase=down?'awaiting_major_low':'awaiting_major_high';
 if(down)e.majorLow=null;else e.majorHigh=null;
 e.breakAt=at;e.breakLevel=brokenLevel;const pullback=e.pullback;e.pullback=null;
 s.mss.pending=null;s.segmentStart=at;clearInternal(s,at);
 log(s,at,'major_reversal','external',down?'Cấu trúc chính đảo chiều TĂNG → GIẢM':'Cấu trúc chính đảo chiều GIẢM → TĂNG',
   `Giá đóng ${close} ${down?'thấp':'cao'} hơn ${p?`biên nến mẹ Inside Bar ${brokenLevel} (${down?'Major Low':'Major High'} gốc ${major.price})`:`${down?'Major Low':'Major High'} ${brokenLevel}`}; `+
   `giữ ${down?'Major High':'Major Low'} ${kept?.price??'chưa có'}, ${down?'Major Low':'Major High'} mới chờ xác nhận.`,
   down?[kept?.id,major.id].filter(Boolean):[major.id,kept?.id].filter(Boolean),
   (down?'ADV:S3,S7,S13-14;REV:S3,S8':'ADV:S3,S7,S14;REV:S3,S8')+(p?';FB3:S7':''),down?'error':'success',
   {label:'S+',direction:down?'down':'up',close,brokenLevel,retainedLevel:kept?.price??null,majorPivotId:major.id,confirmed:true,tolerance:MSS_TOLERANCE,
    majorLevel:major.price,confirmation:p?'inside_bar_breakout':'direct_close',pendingSince:p?p.at:null,motherIndex:p?p.motherIndex:null,pullback});
 return true;
}
function cancelPending(s,at,reason){
 const p=s.mss.pending;s.mss.pending=null;
 log(s,at,'mss_cancelled','external','Hủy MSS chờ xác nhận',
   reason==='range_broken_opposite'?`Phạm vi Inside Bar bị phá về phía ngược lại; ${p.direction==='down'?'Major Low':'Major High'} ${p.majorLevel} vẫn hiệu lực.`:
   `Major ${p.majorLevel} không còn hiệu lực; MSS chờ xác nhận bị hủy.`,
   [p.majorPivotId],'FB3:S5-S7','info',{direction:p.direction,majorLevel:p.majorLevel,confirmLevel:p.edge,pendingSince:p.at,reason,confirmed:false});
}
function cross(prev,now,threshold,direction){
 if(threshold===null||threshold===undefined)return false;
 return direction==='up'?(now>threshold&&(prev===null||prev<=threshold)):(now<threshold&&(prev===null||prev>=threshold));
}
// Derived indexes are not serialized. Rebuild on first use of restored state.
const pivotIds=new WeakMap();
function advance(s,at,candleOrClose,newlyConfirmed=[],supersededIds=[]){
 // Numeric close-only synthetic fixtures are supported for structural tests.
 // They cannot generate candle-shape (C) or Open/Close (B) labels.
 const raw=typeof candleOrClose==='number'?{close:candleOrClose}:candleOrClose;
 const close=raw?.close;
 if(!Number.isFinite(close))throw Error('Giá đóng cửa phải hữu hạn.');
 const bar={open:Number.isFinite(raw.open)?raw.open:null,
            high:Number.isFinite(raw.high)?raw.high:null,
            low:Number.isFinite(raw.low)?raw.low:null,close};
 if(at!==s.at+1)throw Error('Phải xử lý từng nến đã đóng theo thứ tự, không bỏ qua hoặc quay ngược.');
 // Validate every input BEFORE any state mutation (state stays reusable on error).
 for(const field of ['open_ms','close_ms','lineage_id','series_key','time']){
  if(raw[field]!==undefined)bar[field]=raw[field];
 }
 const superseded=new Set(supersededIds);
 let ids=pivotIds.get(s);
 if(!ids){ids=new Set(s.history.map(p=>p.id));pivotIds.set(s,ids);}
 for(const id of superseded)if(!ids.has(id))throw Error(`Swing ${id} bị thay thế nhưng chưa từng được chấp nhận.`);
 const seen=new Set();
 for(const p of newlyConfirmed){
  if(p.structConfirmedAt!==at)throw Error(`Swing ${p.id} được cung cấp sai thời điểm xác nhận.`);
  if(p.index>=at)throw Error('Swing chỉ hợp lệ khi nến phía sau đã đóng.');
  if(!['SH','SL'].includes(p.type)||!Number.isFinite(p.price))throw Error('Swing không hợp lệ.');
  if(seen.has(p.id)||(ids.has(p.id)&&!superseded.has(p.id)))throw Error('Pivot ID đã tồn tại.');
  seen.add(p.id);
 }
 s.closed.push(bar);
 if(at>=1){
  const step=Date.parse(bar.time)-Date.parse(s.closed[at-1].time);
  if(step>0&&!(step>=s.minStep))s.minStep=step;
 }
 if(at>=2){const f=classifyFVG(s.closed[at-2],s.closed[at-1],bar,at,s.minStep);if(f)s.fvgs.push(f);}
 const prev=s.previousClose,external=s.external,internal=s.internal;
 const majorBefore={trend:external.trend,majorHigh:external.majorHigh,majorLow:external.majorLow};
 // Price breaches are evaluated against levels known BEFORE the current candle closed.
 const reversed=strictReversal(s,at,bar);
 if(external.trend!=='unknown'){
  const h=external.majorHigh,l=external.majorLow;
  if(reversed){
  }else if(external.phase==='confirmed'&&h&&l){
   if(external.trend==='up'&&cross(prev,close,h.price,'up')){
    external.phase='awaiting_major_high';external.breakAt=at;external.breakLevel=h.price;
    clearInternal(s,at);
    log(s,at,'major_continuation','external','Cấu trúc chính tiếp diễn TĂNG',
        `Close ${close} > Major High ${h.price}. Chờ Swing High mới hợp lệ để cập nhật cặp Major.`,[h.id],'ADV:S7,S11,S14','success',{direction:'up',close,brokenLevel:h.price});
   }else if(external.trend==='down'&&cross(prev,close,l.price,'down')){
    external.phase='awaiting_major_low';external.breakAt=at;external.breakLevel=l.price;
    clearInternal(s,at);
    log(s,at,'major_continuation','external','Cấu trúc chính tiếp diễn GIẢM',
        `Close ${close} < Major Low ${l.price}. Chờ Swing Low mới hợp lệ để cập nhật cặp Major.`,[l.id],'ADV:S7,S14','success',{direction:'down',close,brokenLevel:l.price});
   }else if(internal.confirmed && internal.internalHigh && internal.internalLow){
    if(internal.trend==='down'&&cross(prev,close,(internal.protectedHigh||internal.internalHigh).price,'up')){
     const threshold=internal.protectedHigh||internal.internalHigh;
     internal.trend='up';internal.pendingDirection='up';internal.pendingBreakAt=at;internal.confirmed=false;internal.phase='pending_confirmation';
     log(s,at,'internal_reversal','internal','Internal GIẢM → TĂNG (chờ xác nhận)',
         `Giá đóng ${close} phá Internal SH ${threshold.price}. Major ${external.trend==='up'?'TĂNG':'GIẢM'} chưa thay đổi; chờ HH+HL xác nhận.`,
         [threshold.id],'ADV:S7,S13-14','warning',{direction:'up',majorDirection:external.trend,close,brokenLevel:threshold.price});
    }else if(internal.trend==='up'&&cross(prev,close,(internal.protectedLow||internal.internalLow).price,'down')){
     const threshold=internal.protectedLow||internal.internalLow;
     internal.trend='down';internal.pendingDirection='down';internal.pendingBreakAt=at;internal.confirmed=false;internal.phase='pending_confirmation';
     log(s,at,'internal_reversal','internal','Internal TĂNG → GIẢM (chờ xác nhận)',
         `Giá đóng ${close} phá Internal SL ${threshold.price}. Major ${external.trend==='up'?'TĂNG':'GIẢM'} chưa thay đổi; chờ LH+LL xác nhận.`,
         [threshold.id],'ADV:S7,S14','warning',{direction:'down',majorDirection:external.trend,close,brokenLevel:threshold.price});
    }
   }
  }
 }
 // A confirmed S+ takes priority over weak C / early B on this same candle.
 // C and B never switch external.trend and never create Major pivots.
 if(majorBefore.trend!=='unknown'&&external.trend!==majorBefore.trend){
  const ev=s.events.at(-1);
  s.mss.last={at,label:'S+',direction:external.trend,eventId:ev?.id??null,
              brokenLevel:ev?.data?.brokenLevel??null};
  s.mss.weakAttempt=null;s.cisd.reference=null;
 }else{
  scanReversalSignals(s,at,bar,majorBefore);
 }
 // Same-leg replacements known at THIS candle (engine.js alternation): the
 // superseded pivot leaves the ledger now, never retroactively.
 for(const id of superseded){
  ids.delete(id);
  if(s.history.at(-1).id===id)s.history.pop();
  else s.history.splice(s.history.findIndex(x=>x.id===id),1);
 }
 // Only pivots which are structurally confirmed by THIS closed candle may enter the ledger.
 const added=[];
 for(const p of newlyConfirmed){
  const q={id:p.id,index:p.index,type:p.type,price:p.price,structConfirmedAt:at};
  ids.add(q.id);s.history.push(q);added.push(q);
 }
 // Init when the local accepted swing history is sufficient.
 initialize(s,at);
 // Update Major immediately on each newly confirmed swing outside it.
 for(const q of added)rollMajorOnSwing(s,at,q);
 // An active Major pivot replaced by a more extreme pivot of the SAME leg
 // (and not already rolled above) follows that replacement: it is the same
 // swing, now known to extend further.
 for(const key of ['majorHigh','majorLow']){
  const m=external[key];
  if(!m||!superseded.has(m.id))continue;
  const r=added.find(q=>q.type===m.type);
  if(!r)continue;
  changeRole(s,at,m,key==='majorHigh'?'major_high':'major_low','historical_major','same_leg_replaced');
  changeRole(s,at,r,'confirmed_swing',key==='majorHigh'?'major_high':'major_low','same_leg_replaced');
  external[key]=level(r);
 }
 // MSS_CISD_RULEBOOK: a candle's Close is judged against the Major that was
 // active BEFORE that candle. A pair that becomes active on this candle (roll
 // or initialization) is first tested by the NEXT closed candle.
 const wait=s.mss.pending;
 if(wait&&(wait.direction==='down'?external.majorLow:external.majorHigh)?.id!==wait.majorPivotId)cancelPending(s,at,'major_changed');
 if(external.phase==='confirmed')refreshInternal(s,at);
 s.at=at;s.previousClose=close;
 if(!VALID_TRENDS.has(external.trend)||!VALID_TRENDS.has(s.internal.trend))throw Error('Xu hướng không hợp lệ.');
 return s;
}
function analysisFromAccepted(candles,accepted,upto,policy){
 if(!Array.isArray(candles)||!candles.length)throw Error('Không có nến đã đóng.');
 const end=upto===undefined?candles.length-1:Math.min(candles.length-1,Math.max(0,upto));
 const grouped=new Map(),removed=new Map();
 for(const p of accepted){
  const at=p.structConfirmedAt;
  if(at===null||at===undefined||at>end)continue;
  if(!Number.isInteger(at)||at<=p.index||at<0)throw Error('Thời điểm xác nhận Swing không hợp lệ.');
  if(!grouped.has(at))grouped.set(at,[]);
  grouped.get(at).push(p);
  const gone=p.supersededAt;
  if(gone!==null&&gone!==undefined&&gone<=end){
   if(!Number.isInteger(gone)||gone<=at)throw Error('Thời điểm thay thế Swing không hợp lệ.');
   if(!removed.has(gone))removed.set(gone,[]);
   removed.get(gone).push(p.id);
  }
 }
 const state=makeState(policy);
 for(let t=0;t<=end;t++)advance(state,t,candles[t],grouped.get(t)||[],removed.get(t)||[]);
 return snapshot(state);
}
function snapshot(state){
 return {end:state.at,external:state.external,internal:state.internal,
         mss:{tolerance:MSS_TOLERANCE,last:state.mss.last,lastWeak:state.mss.lastWeak,pending:state.mss.pending},
         cisd:{reference:state.cisd.reference,last:state.cisd.last},
         events:state.events,roleChanges:state.roleChanges,fvgs:state.fvgs,
         acceptedCount:state.history.length,policy:{source:'ADV PPT S3-S14',majorSelection:'confirmed swing outside Major -> new edge + preceding opposite swing (user rule 2026-11-21)',
            initialMajor:'latest confirmed trend pair',closeBreak:'strict',tolerance:0,deltaMin:state.policy.deltaMin,deltaMax:state.policy.deltaMax,
            pullbackSource:'FB3 S8-S11',insideBarGate:'FB3 S5-S7',
            mssSource:'REV S3-S4,S8',cisdSource:'REV S5-S8',
            cisdWaveBoundary:'latest eligible opposite pivot (provisional)',fvgSource:'REV2 S3-S5',fvgWindow:'3rd candle within [event-2, event] (provisional)',noLookahead:true},
         _state:state};
}
function analyzeAdvancedPrefix(candles,upto,base,policy){
 const end=upto===undefined?candles.length-1:Math.min(candles.length-1,Math.max(0,upto));
 if(!base){
  const L=(typeof require==='function' ? require('./engine.js') :
    (typeof globalThis!=='undefined'?globalThis.MarketStructureEngine:null));
  if(!L)throw Error('Yêu cầu MarketStructureEngine để tính Swing nguồn.');
  base=L.analyzePrefix(candles,end);
 }
 // `accepted` is the causal log (incl. later-superseded pivots with their
 // supersededAt); `confirmed` alone would rewrite history at earlier prefixes.
 if(!Array.isArray(base.accepted)){
  const L=(typeof require==='function' ? require('./engine.js') :
    (typeof globalThis!=='undefined'?globalThis.MarketStructureEngine:null));
  if(!L)throw Error('Thiếu nhật ký Swing nhân quả (accepted).');
  base=L.analyzePrefix(candles,end);
 }
 return analysisFromAccepted(candles,base.accepted,end,policy);
}
// Append-only LIVE head. The result is a borrowed view, not a historical
// snapshot. Rebuild the stream from durable source on correction or reset.
const ENGINE_VERSION='v7.2',CHECKPOINT_FORMAT='msas-stream-checkpoint';
const engineApi=()=>typeof require==='function'?require('./engine.js'):globalThis.MarketStructureEngine;
// Deterministic pure-JS FNV-1a (two independent 32-bit halves) over the closed
// candles in order; identical in browsers, Node and QuickJS.
function prefixHash(candles){
 let a=0x811c9dc5,b=0xcbf29ce4;
 for(const c of candles){
  const t=[c.time,c.open,c.high,c.low,c.close,c.volume,c.revision,c.lineage_id].map(v=>v===undefined||v===null?'':String(v)).join('|')+'\n';
  for(let i=0;i<t.length;i++){const k=t.charCodeAt(i);a=Math.imul(a^k,0x01000193);b=Math.imul(b^k,0x9e3779b1);}
 }
 return (a>>>0).toString(16).padStart(8,'0')+(b>>>0).toString(16).padStart(8,'0');
}
// JSON-safe deep copy (see engine.js): undefined/NaN/Infinity/-0 are tagged.
const enc=v=>v===undefined?{$u:1}:typeof v==='number'&&(!Number.isFinite(v)||Object.is(v,-0))?{$n:String(v)}:
 Array.isArray(v)?v.map(enc):v&&typeof v==='object'?Object.fromEntries(Object.entries(v).map(([k,x])=>[k,enc(x)])):v;
const dec=v=>Array.isArray(v)?v.map(dec):v&&typeof v==='object'?('$u' in v?undefined:'$n' in v?Number(v.$n):
 Object.fromEntries(Object.entries(v).map(([k,x])=>[k,dec(x)]))):v;
function createStream(policy){return streamOf(engineApi().createCursor(),makeState(policy),[],null);}
function streamOf(basic,state,events,head){
 return {current:()=>head,append(candle){
  if(!candle||!['open','high','low','close'].every(k=>Number.isFinite(candle[k])))throw Error('Invalid closed OHLC');
  const step=basic.append(candle),offset=state.events.length;
  advance(state,step.result.end,candle,step.added,step.removed);
  events.push(...step.events,...state.events.slice(offset));
  head={...step.result,advanced:snapshot(state),events};
  return head;
 },
 snapshot(){
  const view=basic.view(),candles=view?view.candles:[];
  return {format:CHECKPOINT_FORMAT,version:1,engineVersion:ENGINE_VERSION,count:candles.length,
   prefixHash:prefixHash(candles),basic:basic.snapshot(),advanced:enc(state),events:enc(events)};
 }};
}
// `policy`: when given, a checkpoint computed under another policy is refused.
function restoreStream(snap,candles,policy){
 if(!snap||snap.format!==CHECKPOINT_FORMAT)throw Error('Checkpoint: wrong format.');
 if(snap.version!==1)throw Error('Checkpoint: unsupported version '+snap.version+'.');
 if(snap.engineVersion!==ENGINE_VERSION)throw Error('Checkpoint: engine version '+snap.engineVersion+' != '+ENGINE_VERSION+'.');
 if(!Array.isArray(candles)||candles.length!==snap.count)throw Error('Checkpoint: candle count '+(candles&&candles.length)+' != '+snap.count+'.');
 if(prefixHash(candles)!==snap.prefixHash)throw Error('Checkpoint: candle prefix hash mismatch.');
 const basic=engineApi().restoreCursor(snap.basic),view=basic.view();
 if((view?view.candles.length:0)!==snap.count||prefixHash(view?view.candles:[])!==snap.prefixHash)throw Error('Checkpoint: corrupted cursor candles.');
 const state=dec(snap.advanced),events=dec(snap.events);
 if(!state||!Array.isArray(events)||state.at!==snap.count-1||!Array.isArray(state.closed)||state.closed.length!==snap.count)throw Error('Checkpoint: corrupted advanced state.');
 const kept=normalizePolicy(state.policy);
 if(policy!==undefined){const want=normalizePolicy(policy);if(kept.deltaMin!==want.deltaMin||kept.deltaMax!==want.deltaMax)throw Error('Checkpoint: structure policy changed.');}
 return streamOf(basic,state,events,view?{...view,advanced:snapshot(state),events}:null);
}
return {createStream,restoreStream,ENGINE_VERSION,prefixHash,makeState,advance,classifyFVG,FVG_MIN_BODY_RATIO,analysisFromAccepted,analyzeAdvancedPrefix,DEFAULT_POLICY,DELTA_LIMIT,normalizePolicy,assessPullback,pairTrend,lastOldDirectionCluster,MSS_TOLERANCE};
});

