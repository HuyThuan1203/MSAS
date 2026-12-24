/* MSAS higher timeframes built locally from CLOSED candles (Feedback 4 B4), and the ONE place that turns candle time strings into epoch ms.
 *
 * Buckets follow the clock the dataset is written in (UTC for live-like files): H4 opens at 0/4/8..., D1 at 00:00, W1 on Monday 00:00. The offset is
 * read per candle, so a file in local time keeps its days across a clock change (that day has 23 or 25 hours).
 *  - A bucket is shown only when it is over: its start is covered by the data and its last instant has been reached. A bucket the data begins or
 *    ends inside is dropped and counted (`meta.derived.dropped`), never shown as closed.
 *  - A closed bucket with a hole keeps the candles that exist (like an exchange or TradingView does over a session break) and the hole is
 *    reported per candle (`missing`) and in total (`meta.derived.missing`). No candle is invented.
 *  - volume is the sum, or null when any part is null (never 0).
 * A timestamp without an offset stays "clock unknown": its ms value is only an ordering coordinate, comparable inside the same dataset.
 */
(function(root,factory){
 const api=factory();
 if(typeof module==='object'&&module.exports)module.exports=api;
 root.MSASResample=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const MIN=60000,DAY=1440*MIN,WEEK=7*DAY,MONDAY=4*DAY;       // 1970-01-05 was a Monday
const FRAMES=Object.freeze({M1:MIN,M3:3*MIN,M5:5*MIN,M15:15*MIN,M30:30*MIN,H1:60*MIN,H2:120*MIN,H4:240*MIN,H6:360*MIN,H12:720*MIN,D1:DAY,W1:WEEK});
const TIME=/^(\d{4})-(\d\d?)-(\d\d?)(?:[ T](\d\d?):(\d\d)(?::(\d\d)(?:\.(\d{1,6}))?)?)?(Z|[+-]\d\d:?\d\d)?$/;
/** 'YYYY-MM-DD HH:MM[:SS[.f]][offset]' -> {ms, offset} ; offset = minutes east of UTC, or null when the text has none. null = unreadable. */
function parseTime(text){
 const m=TIME.exec(String(text));if(!m)return null;
 const wall=Date.UTC(+m[1],+m[2]-1,+m[3],+(m[4]||0),+(m[5]||0),+(m[6]||0),m[7]?Math.round(+('0.'+m[7])*1000):0);
 if(!Number.isFinite(wall))return null;
 if(!m[8])return {ms:wall,offset:null};
 const z=m[8]==='Z'?0:(m[8][0]==='-'?-1:1)*(+m[8].slice(1,3)*60+ +m[8].slice(-2));
 return {ms:wall-z*MIN,offset:z};
}
const pad=n=>String(n).padStart(2,'0');
/** Inverse of parseTime, in the text format of the importer and the live gateway. */
function formatTime(ms,offset){
 const d=new Date(ms+(offset||0)*MIN),a=Math.abs(offset||0);
 return d.getUTCFullYear()+'-'+pad(d.getUTCMonth()+1)+'-'+pad(d.getUTCDate())+' '+pad(d.getUTCHours())+':'+pad(d.getUTCMinutes())+':'+pad(d.getUTCSeconds())+
  (offset===null?'':(offset<0?'-':'+')+pad(Math.floor(a/60))+':'+pad(a%60));
}
/* Open / close instants of a candle array. The array may grow (live): only new candles are parsed. The close is the exchange's own when the candle
 * carries it, else open + interval, never later than the next open. */
const memo=new WeakMap();
function times(candles,stepMs){
 let t=memo.get(candles);
 if(!t||t.step!==stepMs||t.open.length>candles.length){t={step:stepMs,open:[],close:[],offsets:[],offset:candles.length?(parseTime(candles[0].time)||{offset:null}).offset:null};memo.set(candles,t);}
 const from=t.open.length;
 for(let i=from;i<candles.length;i++){const p=parseTime(candles[i].time);t.open.push(p?p.ms:NaN);t.offsets.push(p?.offset||0);}
 for(let i=Math.max(0,from-1);i<candles.length;i++){
  const own=candles[i].close_ms??candles[i].end_ms,next=i+1<candles.length?t.open[i+1]:Infinity;
  t.close[i]=Math.min(Number.isFinite(own)?own:t.open[i]+(stepMs||0),next);
 }
 return t;
}
/** Last index i <= max with list[i] <= x, or -1 (list ascending). */
function lastAtOrBefore(list,x,max=list.length-1){
 let lo=0,hi=Math.min(max,list.length-1),r=-1;
 while(lo<=hi){const m=(lo+hi)>>1;if(list[m]<=x){r=m;lo=m+1;}else hi=m-1;}
 return r;
}
const stepOf=payload=>Math.round((payload?.meta?.interval_seconds||0)*1000);
/* Complete buckets of `size` ms: [{wall,start,end,a,b,missing}] (wall = its start on the written clock, start / end = instants, a..b = first and last candle), plus how many ragged ends were dropped. null = the
 * candles do not sit on the clock grid of their own interval, so a candle could straddle two buckets: nothing can be built honestly. */
function group(payload,size){
 const step=stepOf(payload),c=payload?.candles;
 if(!Array.isArray(c)||!c.length||!step||size<=step||size%step)return null;
 const t=times(c,step),shift=i=>t.offsets[i]*MIN,anchor=size%WEEK===0?MONDAY:0,list=[];let dropped=0;
 for(let i=0;i<c.length;i++){
  const at=t.open[i]+shift(i);
  if(!Number.isFinite(at)||(at-anchor)%step)return null;
  const wall=Math.floor((at-anchor)/size)*size+anchor,g=list.at(-1);
  if(g&&g.wall===wall&&!(at===wall&&t.open[i]-g.start>=size))g.b=i;    // (clocks set back: the repeated hour is a candle of its own)
  else list.push({wall,start:wall-shift(i),a:i,b:i});
 }
 list.forEach((g,k)=>{                                         // the end is written with the offset in force then: known from the next bucket when that follows directly
  const n=list[k+1];g.end=n&&(n.wall===g.wall+size||n.wall===g.wall)?n.start:g.wall+size-shift(g.b);
  g.missing=Math.max(0,Math.round((g.end-g.start)/step)-(g.b-g.a+1));
 });
 if(list.length&&t.open[list[0].a]!==list[0].start){list.shift();dropped++;}
 if(list.length&&t.open[list.at(-1).b]+step<list.at(-1).end){list.pop();dropped++;}
 return {list,dropped,t,step};
}
/** Higher timeframes this dataset can offer: [{tf, count}] with count = complete buckets (0 = none yet). Empty for live series and irregular data. */
function frames(payload){
 if(!payload||payload.dataset?.live||payload.dataset?.derived)return [];
 const out=[];
 for(const [tf,size] of Object.entries(FRAMES)){const g=group(payload,size);if(g)out.push({tf,count:g.list.length});}
 return out;
}
/** A new payload with the candles of `tf`, or null when that is not possible (not a multiple, irregular data, no complete bucket). */
function resample(payload,tf){
 const size=Object.prototype.hasOwnProperty.call(FRAMES,tf)?FRAMES[tf]:0;
 if(!size||payload?.dataset?.live||payload?.dataset?.derived)return null;
 const g=group(payload,size);if(!g||!g.list.length)return null;
 const c=payload.candles;let missing=0,affected=0,gaps=0;
 const candles=g.list.map((b,index)=>{
  let high=-Infinity,low=Infinity,volume=0;
  for(let i=b.a;i<=b.b;i++){const x=c[i];high=Math.max(high,x.high);low=Math.min(low,x.low);volume=volume===null||x.volume===null||x.volume===undefined?null:volume+x.volume;}
  if(b.missing>0){missing+=b.missing;affected++;}
  if(index&&b.start!==g.list[index-1].end)gaps++;
  const time=formatTime(b.start,g.t.offset===null?null:g.t.offsets[b.a]);
  return {time,source_time:time,open:c[b.a].open,high,low,close:c[b.b].close,volume,index,...(b.end-b.start!==size?{end_ms:b.end}:{}),...(b.missing>0?{missing:b.missing}:{})};
 });
 const from=payload.meta.timeframe;
 return {candles,
  meta:{...payload.meta,timeframe:tf,interval_seconds:size/1000,rows:candles.length,gaps,volume_present:candles.some(x=>x.volume!==null),
   first_time:candles[0].time,last_time:candles.at(-1).time,derived:{from,missing,affected,dropped:g.dropped}},
  dataset:{...payload.dataset,id:payload.dataset.id+'@'+tf,base_id:payload.dataset.id,derived:true},
  warnings:[...(payload.warnings||[]),`${tf} candles built locally from closed ${from} candles; ${missing} missing ${from} candle(s) inside ${affected} candle(s); ${g.dropped} incomplete ${tf} candle(s) not shown.`]};
}
/* The empty slots after the newest candle (Feedback 4, C5b). Months follow the calendar. A market that closes at weekends is recognised from the
 * last weekends of the series itself: their usual length, ending when the latest usual one ended (a clock change makes one of them an hour shorter
 * or longer, a holiday a day longer). No such break in the data = none is assumed. Everything is relative to the open of the newest candle:
 * `open(k)` = ms from it to the open of slot k, `slot(ms)` = the inverse, with the fraction inside the slot (an instant in a break = the next open). */
const HOUR=60*MIN,futures=new WeakMap();
function weekend(open,last,stepMs){
 const breaks=[],noon=Math.floor((open[last]-2.5*DAY)/WEEK)*WEEK+2.5*DAY;                    // the last Saturday 12:00 UTC (1970-01-01 was a Thursday)
 for(let w=0;w<6;w++){
  const i=lastAtOrBefore(open,noon-w*WEEK,last);if(i<0)break;
  if(i<last){const len=open[i+1]-open[i]-stepMs;if(len>=DAY&&len<=4*DAY)breaks.push({len,end:open[i+1]});}
 }
 if(!breaks.length)return null;
 const count=x=>breaks.filter(b=>b.len===x.len).length;
 const len=breaks.slice().sort((a,b)=>count(b)-count(a)||a.len-b.len)[0].len;
 return {len,from:breaks.find(b=>Math.abs(b.len-len)<=HOUR).end-len};
}
function future(candles,stepMs,index=candles.length-1){        // index: the newest candle that may be known (a replay cursor)
 const time=index<0?null:candles[index].time,hit=futures.get(candles);
 if(hit&&hit.index===index&&hit.time===time&&hit.step===stepMs)return hit.api;
 const t=times(candles,stepMs),at=t.open[index],shut=stepMs>0&&stepMs<=DAY?weekend(t.open,index,stepMs):null;
 const day=new Date(at+(t.offsets[index]||0)*MIN),monthly=stepMs>=28*DAY&&stepMs<=31*DAY&&day.getUTCDate()===1;
 const opens=[0];
 const grow=()=>{
  if(monthly){opens.push(Date.UTC(day.getUTCFullYear(),day.getUTCMonth()+opens.length,1,day.getUTCHours(),day.getUTCMinutes())-day.getTime());return;}
  let x=opens.at(-1)+stepMs;
  if(shut){const into=(((at+x-shut.from)%WEEK)+WEEK)%WEEK;if(into<shut.len)x+=shut.len-into;}
  opens.push(x);
 };
 const api={
  open(k){if(!(stepMs>0))return NaN;while(opens.length<=k&&opens.length<5000)grow();return k<opens.length?opens[k]:opens.at(-1)+(k-opens.length+1)*stepMs;},
  slot(ms){
   if(!(stepMs>0))return NaN;if(ms<=0)return ms/stepMs;
   while(opens.at(-1)<=ms&&opens.length<5000)grow();
   const k=lastAtOrBefore(opens,ms),len=monthly&&k+1<opens.length?opens[k+1]-opens[k]:stepMs;return k+Math.min(1,(ms-opens[k])/len);
  }};
 futures.set(candles,{index,time,step:stepMs,api});return api;
}
return {FRAMES,future,parseTime,formatTime,times,lastAtOrBefore,stepOf,frames,resample};
});
