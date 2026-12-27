/* New York market time (Feedback 5, F4a): the ONE converter between candle time strings, instants and the New York clock.
 *
 * Presentation only: candle objects, ids, drawing anchors, exports, sync messages and engine input keep the source time. US rule, no Intl: EDT (UTC-4) from
 * the 2nd Sunday of March 02:00 EST to the 1st Sunday of November 02:00 EDT; 1987-2006 1st Sunday of April to last Sunday of October (last Sunday of
 * April before that). Daily and longer candles show their own trading date. A time without a zone is never guessed: it keeps the clock it is
 * written in unless the user names the zone in Settings (stored per dataset in `msas.zone.v1`; 'NY' = the written clock is New York wall time).
 * Loadable in Node: tests/test_fb5_market_time.js.
 */
(function(root,factory){
 const api=factory(typeof module==='object'&&module.exports?require('./resample.js'):root.MSASResample);
 if(typeof module==='object'&&module.exports)module.exports=api;
 root.MSASMarketTime=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(R){
'use strict';
const MIN=60000,HOUR=60*MIN,DAY=24*HOUR,KEY='msas.zone.v1';
const ZONES=Object.freeze(['UTC','NY','UTC-08:00','UTC-07:00','UTC-06:00','UTC-05:00','UTC-04:00','UTC-03:00','UTC+01:00','UTC+02:00','UTC+03:00','UTC+04:00','UTC+05:30','UTC+07:00','UTC+08:00','UTC+09:00','UTC+10:00']);
/* Midnight (as if UTC) of the n-th Sunday of a month; n=0: the last one. */
function sunday(year,month,n){
 if(!n){const last=Date.UTC(year,month+1,0);return last-new Date(last).getUTCDay()*DAY;}
 const first=Date.UTC(year,month,1);return first+((7-new Date(first).getUTCDay())%7+7*(n-1))*DAY;
}
const years=new Map();
/** The two instants of a year at which the New York clocks change: [to EDT, to EST]. */
function changes(year){
 let c=years.get(year);
 if(!c)years.set(year,c=year>=2007?[sunday(year,2,2)+7*HOUR,sunday(year,10,1)+6*HOUR]:[sunday(year,3,year>=1987?1:0)+7*HOUR,sunday(year,9,0)+6*HOUR]);
 return c;
}
/** Minutes east of UTC in New York at an instant: -300 (EST) or -240 (EDT). */
function offset(ms){const c=changes(new Date(ms).getUTCFullYear());return ms>=c[0]&&ms<c[1]?-240:-300;}
const abbr=ms=>offset(ms)===-240?'EDT':'EST';
/** Instant -> the New York wall clock, as the epoch ms a UTC clock would show the same digits at. */
const wall=ms=>ms+offset(ms)*MIN;
/** The inverse. A wall time the clocks skip in March is the instant they skip to (02:00 -> 03:00 EDT); one that comes twice in November is the first. */
function instant(w){const early=w+240*MIN;return offset(early)===-240?early:w+300*MIN;}
const format=ms=>new Date(wall(ms)).toISOString().slice(0,16).replace('T',' ');
/** 'UTC', 'UTC+07:00' or 'NY' -> itself in one spelling; anything else -> null. */
function zone(z){
 if(z==='NY')return z;
 const m=/^(?:UTC|GMT)?([+-])(\d\d):?(\d\d)$/.exec(String(z??''));
 if(!m)return z==='UTC'||z==='Z'||z==='GMT'?'UTC':null;
 return +m[2]>14||+m[3]>59?null:m[2]+m[3]==='0000'?'UTC':'UTC'+m[1]+m[2]+':'+m[3];
}
const minutes=z=>z==='UTC'?0:(z[3]==='-'?-1:1)*(+z.slice(4,6)*60+ +z.slice(7));
/**
 * The clock of one dataset. meta = its metadata, first = the time text of its first candle, chosen = the zone the user named for it (used only when the
 * file has none). zone: 'file' (every time text carries its offset), a zone, or null = unknown.
 */
function clock(meta,first,chosen=null){
 const own=R.parseTime(first)?.offset!=null,z=own?'file':zone(meta?.timezone)||zone(chosen);
 const daily=/^(D|W|MN)/.test(meta?.timeframe||'')||meta?.interval_seconds>=86400;
 const lift=ms=>z==='NY'?instant(ms):ms-minutes(z)*MIN;
 const at=text=>{const p=R.parseTime(text);return !p?null:p.offset!==null?p.ms:z&&z!=='file'?lift(p.ms):null;};
 const stamp=text=>{if(daily)return String(text).slice(0,10);const ms=at(text);return ms===null?String(text).slice(0,16).replace('T',' '):format(ms);};
 const memo=new WeakMap();
 return {zone:z,known:z!==null,daily,instant:at,stamp,
  /** Short label: HH:MM, or MM-DD for daily and longer candles. */
  time:text=>daily?stamp(text).slice(5):stamp(text).slice(11),
  /** 'EST' / 'EDT' of a time text; '' for a date or an unknown zone. */
  abbr(text){const ms=daily?null:at(text);return ms===null?'':abbr(ms);},
  /** Open / close instants of candles of this dataset, or null when the zone is unknown. */
  times(candles,step){
   const t=R.times(candles,step);if(z==='file'||!z)return z&&t;
   let m=memo.get(candles);
   if(!m||m.open.length!==t.open.length){const open=t.open.map(lift);m={open,close:open.map((o,i)=>Math.min(step>=HOUR?lift(t.open[i]+step):o+step,i+1<open.length?open[i+1]:Infinity))};memo.set(candles,m);}
   return m;
  }};
}
/* ---- the zone the user named for a dataset without one ---------------------------------------------------------------------------------------- */
let zones={};const listeners=[];
function clean(x){const out={};if(x&&typeof x==='object'&&!Array.isArray(x))for(const [id,z] of Object.entries(x))if(/^[\w.-]{1,120}$/.test(id)&&ZONES.includes(z))out[id]=z;return out;}
function parse(raw){try{return clean(JSON.parse(raw).zones);}catch(_){return {};}}
const changed=()=>{for(const f of listeners)f();};
/** Take over the zones of the host page (chart 2) or of another tab; nothing is stored. */
function adopt(x){const next=clean(x);if(JSON.stringify(next)===JSON.stringify(zones))return;zones=next;changed();}
function setZone(id,z){
 if((zones[id]??null)===(z||null))return;
 const next={...zones};if(ZONES.includes(z))next[id]=z;else delete next[id];
 zones=clean(next);try{localStorage.setItem(KEY,JSON.stringify({v:1,zones}));}catch(_){}
 changed();
}
if(typeof window!=='undefined'&&typeof document!=='undefined'){
 try{zones=parse(localStorage.getItem(KEY));}catch(_){}
 window.addEventListener('storage',e=>{if(e.key===KEY)adopt(parse(e.newValue));});
}
const own=id=>Object.prototype.hasOwnProperty.call(zones,id)?zones[id]:null;
return {KEY,ZONES,changes,offset,abbr,wall,instant,format,zone,clock,parse,zones:()=>({...zones}),zoneOf:own,setZone,adopt,onChange:f=>listeners.push(f)};
});
