/* Sessions indicator (Feedback 5, F4b): highest High and lowest Low of the Asia, London, New York AM and New York PM sessions as dashed lines.
 *
 * Presentation only: never an engine input, never part of an export. `compute` is pure: its answer depends only on the candles that closed at or before
 * `until` (the cursor), never on the order in which cursors were visited. studio.js calls render() once per drawn frame, below the candles and inside the
 * plot clip; levels are kept per candle array + cursor, so a pan or a zoom only maps slots to pixels.
 *
 * A session needs candles that divide 30 minutes. Local data: the dataset as stored. Live data: the chart's own candles when they qualify and reach back
 * far enough, else closed M15 candles of the same instrument (GET /api/live/companion: one shared, cached answer per instrument, no subscription),
 * continued after the last of them with the chart's own candles where those are fine enough. Tests: tests/test_fb5_sessions.js.
 */
(function(root,factory){
 const node=typeof module==='object'&&module.exports,api=factory(node?require('./resample.js'):root.MSASResample,node?require('./market_time.js'):root.MSASMarketTime);
 if(node)module.exports=api;
 root.MSASSessionsCore=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(R,MT){
'use strict';
const MIN=60000,HOUR=60*MIN,DAY=24*HOUR,M15=15*MIN,KEY='msas.sessions.v1',MAX_DAYS=5,SPACE=10;
// Minutes after New York midnight. Colours: sampled from the owner's picture.
const SESSIONS=Object.freeze([{id:'asia',from:1200,to:1440,color:'#df6b92'},{id:'london',from:120,to:300,color:'#55b9d1'},
 {id:'nyam',from:570,to:660,color:'#762326'},{id:'nypm',from:810,to:960,color:'#3861f6'}]);
const atLeast=(list,x)=>R.lastAtOrBefore(list,x-1)+1;                       // first index with list[i] >= x (whole ms)
/** Can candles of this interval be told apart at the session boundaries? */
const exact=(step,t)=>step>0&&30*MIN%step===0&&t.open.length>0&&t.open[0]%step===0;
/**
 * src = {open[],close[],candles[]} (instants, ascending); until = the instant known so far. Returns the levels, oldest session first:
 * {session, side:'high'|'low', level, start, end, from, to, state} with from = index of the (earliest) candle that made the level and to = index of the
 * candle at which the line ends, or null. state: running (session not over), open, mitigated, stopped (the same session started again; only with stop).
 */
function compute(src,until,{days=2,stop=false}={}){
 const {open,close,candles}=src,n=R.lastAtOrBefore(close,until)+1,since=until-days*DAY,list=[];
 if(!n)return [];
 const today=Math.floor(MT.wall(until)/DAY)*DAY;
 for(let day=today-(days+1)*DAY;day<=today;day+=DAY)for(const s of SESSIONS){
  const start=MT.instant(day+s.from*MIN),end=MT.instant(day+s.to*MIN);
  if(start<since||start>=until||open[0]>start)continue;                     // open[0] > start: the data begins inside it, its extreme is unknown
  let hi=-1,lo=-1,first=-1;
  for(let i=atLeast(open,start);i<n&&open[i]<end;i++){
   if(close[i]>end)continue;
   if(first<0)first=hi=lo=i;
   if(candles[i].high>candles[hi].high)hi=i;
   if(candles[i].low<candles[lo].low)lo=i;
  }
  if(first>=0)list.push({session:s.id,start,end,first,hi,lo});
 }
 list.sort((a,b)=>a.start-b.start);
 const out=[];
 list.forEach((s,k)=>{
  const next=stop?list.find((x,j)=>j>k&&x.session===s.session):null,after=atLeast(open,s.end);
  for(const side of ['high','low']){
   const from=side==='high'?s.hi:s.lo,level=candles[from][side];let to=null,state=until<s.end?'running':'open';
   if(state==='open')for(let i=after;i<n;i++)if(side==='high'?candles[i].high>=level:candles[i].low<=level){to=i;state='mitigated';break;}
   if(next&&(to===null||next.first<to)){to=next.first;state='stopped';}
   out.push({session:s.session,side,level,start:s.start,end:s.end,from,to,state});
  }
 });
 return out;
}
/** Older closed M15 candles, continued with the chart's own ones. null = there is a hole between the two (then only one of them can be used). */
function join(a,b,until){
 const n=R.lastAtOrBefore(a.close,until)+1,end=n?a.close[n-1]:-Infinity,k=atLeast(b.open,end);
 if(!n||b.open[0]>end)return null;
 const put=f=>a[f].slice(0,n).concat(b[f].slice(k));
 return {open:put('open'),close:put('close'),candles:put('candles')};
}
/** Which 8-day block of M15 candles holds the sessions before a cursor in the past: its end, on a 3-day grid (server: COMPANION_GRID). */
const blockEnd=until=>Math.ceil(until/(3*DAY))*3*DAY;
const defaults=()=>({days:2,labels:false,stop:false,...Object.fromEntries(SESSIONS.map(s=>[s.id,{on:true,color:s.color}]))});
/** Stored or received settings -> valid ones, field by field. */
function normalize(x){
 const d=defaults();if(!x||typeof x!=='object')return d;
 if(Number.isInteger(x.days)&&x.days>=1&&x.days<=MAX_DAYS)d.days=x.days;
 for(const k of ['labels','stop'])if(typeof x[k]==='boolean')d[k]=x[k];
 for(const s of SESSIONS){const v=x[s.id];if(!v||typeof v!=='object')continue;if(typeof v.on==='boolean')d[s.id].on=v.on;if(/^#[0-9a-f]{6}$/i.test(v.color))d[s.id].color=v.color.toLowerCase();}
 return d;
}
const parse=raw=>{try{return normalize(JSON.parse(raw));}catch(_){return defaults();}};
return {KEY,SESSIONS,MAX_DAYS,SPACE,M15,DAY,HOUR,exact,compute,join,blockEnd,defaults,normalize,parse};
});

(function(){
'use strict';
if(typeof document==='undefined')return;     // Node: only MSASSessionsCore is wanted
const C=window.MSASSessionsCore,R=window.MSASResample,I=window.MSASI18N,{SESSIONS,M15,DAY,HOUR}=C;
const t=(k,p)=>I.text(k,document.documentElement.lang==='vi'?'vi':'en',p);
let cfg=C.defaults(),memo=null,reason='',drawn=[];const listeners=[],syncs=[];
try{cfg=C.parse(localStorage.getItem(C.KEY));}catch(_){}
const redraw=()=>window.MSASStudio?.redraw?.();
/** Take over settings (chart 2 from its host, or another tab): nothing is stored. */
function adopt(x){const n=C.normalize(x);if(JSON.stringify(n)===JSON.stringify(cfg))return;cfg=n;memo=null;for(const f of [...syncs,...listeners])f();redraw();}
function set(change){adopt({...cfg,...change});try{localStorage.setItem(C.KEY,JSON.stringify({v:1,...cfg}));}catch(_){}}
window.addEventListener('storage',e=>{if(e.key===C.KEY)adopt(C.parse(e.newValue));});

/* ---- closed M15 candles next to a live chart ------------------------------------------------------------------------------------------------------
 * One request at a time, asked for only while a drawn chart needs it. `head` is refreshed when the next M15 candle has closed (the server says when);
 * a block in the past never changes. A failed answer keeps the last good candles and is tried again later and later. An answer for an instrument
 * that is no longer on the chart is dropped. */
const store=new Map(),stats={asks:0,failed:0,dropped:0};
let inst='',sub='',want=null,timer=0,job=null,fails=0,parked=false,bucket=0,late=false;
function plan(ms){clearTimeout(timer);timer=setTimeout(ask,ms);}
function rest(){if(want===null)return;clearTimeout(timer);job?.abort();job=null;want=null;parked=false;}
function need(instrument,subscription,key){
 if(instrument!==inst){rest();store.clear();inst=instrument;fails=0;late=false;}
 sub=subscription;if(key===want)return;
 clearTimeout(timer);want=key;fails=0;
 if(!job&&(key==='head'||!store.has(key)))plan(key==='head'?0:250);             // 250 ms: dragging the timeline does not ask for every block on the way
}
function read(body){                                                           // trust boundary: only plain, ordered numbers become candles
 const d={open:[],close:[],candles:[]};
 if(!Array.isArray(body?.rows))throw Error('rows');
 for(const [o,high,low] of body.rows){
  if(![o,high,low].every(Number.isFinite)||low>high||o%M15||d.open.length&&o<=d.open.at(-1))throw Error('row');
  d.open.push(o);d.close.push(o+M15);d.candles.push({high,low});
 }
 return d;
}
async function ask(){
 if(document.hidden){parked=true;return;}
 const key=want,who=inst,ctl=job=new AbortController(),limit=setTimeout(()=>ctl.abort(),45000);let wait=null;
 if(key===null){job=null;clearTimeout(limit);return;}
 stats.asks++;
 try{
  const r=await fetch('/api/live/companion?subscription_id='+encodeURIComponent(sub)+(key==='head'?'':'&end='+key),{cache:'no-store',signal:ctl.signal});
  if(!r.ok)throw Error('HTTP '+r.status);
  const body=await r.json(),d=read(body);
  if(job!==ctl||who!==inst){stats.dropped++;return;}
  if(body.provider+':'+body.symbol!==who)throw Error('source');                 // the server just changed venue; the chart reloads and asks for that one
  if(d.open.length||key!=='head'){store.delete(key);store.set(key,d);if(store.size>8)store.delete([...store.keys()].find(k=>k!=='head'&&k!==want));}
  late=!!body.stale;fails=late?fails+1:0;
  if(late||key==='head')wait=Math.max(1000,Math.min(60000,(Number(body.next_ms)||0)+300));
 }catch(_){
  if(job!==ctl)return;                                                         // given up on purpose
  stats.failed++;late=true;wait=Math.min(300000,5000*2**fails++);
 }finally{clearTimeout(limit);}
 job=null;memo=null;redraw();
 if(want!==key)plan(0);else if(wait!==null)plan(wait);
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&parked){parked=false;ask();}});

/* ---- drawing ------------------------------------------------------------------------------------------------------------------------------------- */
/** The candles that decide the levels, and the instant known so far; null + `reason` when there are none. */
function source(q){
 reason='';
 const own=q.clock.times(q.candles,q.step);
 if(q.step>4*HOUR||q.clock.daily)reason='tf';else if(!own)reason='zone';
 if(reason){rest();return null;}
 const until=own.close[q.current];
 if(!q.live){
  rest();const step=R.stepOf(q.base),c=q.base.candles,b=q.clock.times(c,step);
  if(!C.exact(step,b)){reason='base';return null;}
  return {src:{...b,candles:c},until};
 }
 const fine=C.exact(q.step,own),mine={open:own.open,close:own.close,candles:q.candles},span=cfg.days*DAY;
 if(fine&&own.open[0]<=until-span){rest();return {src:mine,until};}
 const m=q.meta||{},newest=own.close.at(-1),key=until>newest-2.5*DAY?'head':C.blockEnd(until);
 need(m.provider+':'+m.symbol,q.id.slice(5),key);
 const d=store.get(key);
 if(d&&key==='head'&&newest-d.close.at(-1)>=M15&&bucket!==Math.floor(newest/M15)){bucket=Math.floor(newest/M15);if(!job)plan(300);}     // this chart saw an M15 candle close first
 if(!d?.open.length){reason=d?'short':late?'failed':'loading';     // empty: the venue does not keep candles that old
  return fine?{src:mine,until}:null;}
 const now=q.head?Math.max(until,d.close.at(-1)):until,both=fine?C.join(d,mine,now):null;
 if(late)reason='late';else if(d.open[0]>until-span)reason='short';
 return {src:both||(fine?mine:d),until:now};
}
/** Slot of source candle k on this chart: the chart candle that shows it; `hit` picks the exact one when the chart is finer than the source. */
function slot(q,own,src,k,hit){
 const a=src.open[k],b=src.close[k];
 if(a>=own.close[q.current])return q.current+Math.max(1,Math.floor(R.future(q.candles,q.step,q.current).slot(a-own.open[q.current])));
 const i=R.lastAtOrBefore(own.open,a,q.current);
 for(let j=Math.max(0,i);j<=q.current&&own.open[j]<b;j++)if(own.open[j]>=a&&hit(q.candles[j]))return j;
 return i;
}
function levels(q){
 const key=[q.candles,q.candles.length,q.current,q.rev,q.clock,q.head,q.base];
 if(memo&&memo.key.every((x,i)=>x===key[i]))return memo.list;
 const s=source(q);let list=[];
 if(s){
  const own=q.clock.times(q.candles,q.step);
  list=C.compute(s.src,s.until,cfg).filter(l=>cfg[l.session].on).map(l=>{
   const same=c=>c[l.side]===l.level,over=c=>l.side==='high'?c.high>=l.level:c.low<=l.level;
   return {...l,a:slot(q,own,s.src,l.from,same),b:l.to===null?null:slot(q,own,s.src,l.to,l.state==='mitigated'?over:()=>true),
    made:s.src.open[l.from],ended:l.to===null?null:s.src.open[l.to]};
  });
 }
 memo={key,list};status();return list;
}
const DASH=[6,7],PERIOD=13;   // another period than MH/ML (7+4): on one level each shows through the other's gaps
/** studio.js draw(): below the candles, already clipped to the plot. q: see the call. */
function render(ctx,g,q){
 drawn=[];
 if(!q.on||q.hidden){rest();memo=null;reason=q.on?reason:'off';status();return;}
 const dpr=ctx.getTransform().a||1,right=g.left+g.innerW;
 ctx.save();ctx.lineWidth=1;ctx.setLineDash(DASH);ctx.font='9px ui-monospace,monospace';ctx.textAlign='left';
 for(const l of levels(q)){
  const y=(Math.round((g.yAt(l.level)-.5)*dpr))/dpr+.5,from=l.a<0?g.left:g.xAt(l.a);
  const x2=Math.min(right,l.b===null?g.xAt(q.current+C.SPACE):Math.max(g.xAt(l.b),from+g.step/2));
  const x1=from<g.left?from+Math.ceil((g.left-from)/PERIOD)*PERIOD-PERIOD:from;            // off-screen starts keep the phase of their dashes
  if(y<g.top||y>g.bottom||x2<=g.left||x1>=x2)continue;
  const color=cfg[l.session].color,text=cfg.labels?t('sess_'+l.session)+' '+(l.side==='high'?'H':'L'):'';
  ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(x1,y);ctx.lineTo(x2,y);ctx.stroke();
  if(text){ctx.fillStyle=color;ctx.fillText(text,Math.max(g.left,x1)+3,l.side==='high'?y-4:y+10);}
  drawn.push({session:l.session,side:l.side,level:l.level,state:l.state,made:l.made,ended:l.ended,a:l.a,b:l.b,x1:Math.max(g.left,x1),x2,y,color,text});
 }
 ctx.restore();
}

/* ---- settings (built into the drawer by settings.js) ------------------------------------------------------------------------------------------------ */
let line=null,shown=null;
function status(){
 const text=reason&&reason!=='off'?t('sessWhy_'+reason):'';
 if(line&&text!==shown){shown=text;line.textContent=text;line.hidden=!text;}
}
function settings(sec){
 const el=(tag,p={},...kids)=>{const e=Object.assign(document.createElement(tag),p);e.append(...kids);return e;};
 const word=k=>{const e=el('span',{textContent:t(k)});e.dataset.i18n=k;return e;};
 const toggle=(id,on)=>{const i=el('input',{type:'checkbox',id});i.setAttribute('role','switch');i.addEventListener('change',()=>on(i.checked));return i;};
 line=el('p',{id:'sessStatus',className:'set-note'});line.setAttribute('role','status');
 const rows=SESSIONS.map(s=>{
  const color=el('input',{type:'color',id:'sessColor_'+s.id}),on=toggle('sess_'+s.id,v=>set({[s.id]:{...cfg[s.id],on:v}}));
  color.dataset.i18nAria='sessColor';color.setAttribute('aria-label',t('sessColor'));
  color.addEventListener('input',()=>set({[s.id]:{...cfg[s.id],color:color.value}}));
  syncs.push(()=>{color.value=cfg[s.id].color;on.checked=cfg[s.id].on;});
  const label=el('label',{className:'sess-name'},word('sessRow_'+s.id));label.htmlFor=on.id;
  return el('div',{className:'set-row'},label,color,on);
 });
 const days=el('select',{id:'sessDays'},...Array.from({length:C.MAX_DAYS},(_,i)=>new Option(String(i+1),String(i+1))));
 days.addEventListener('change',()=>set({days:Number(days.value)}));
 const labels=toggle('sessLabels',v=>set({labels:v})),stop=toggle('sessStop',v=>set({stop:v}));
 const reset=el('button',{type:'button',id:'sessReset',className:'upload-btn',textContent:t('sessReset')});reset.dataset.i18n='sessReset';
 reset.addEventListener('click',()=>set(C.defaults()));
 syncs.push(()=>{days.value=String(cfg.days);labels.checked=cfg.labels;stop.checked=cfg.stop;});
 const row=(k,i)=>el('label',{className:'set-row'},word(k),i),note=word('sessNote');note.className='set-note';
 sec.append(line,...rows,row('sessDays',days),row('sessLabels',labels),row('sessStop',stop),note,reset);
 for(const f of syncs)f();
 shown=null;status();
}
window.MSASSessions={render,settings,relabel(){shown=null;status();},get:()=>structuredClone(cfg),set,adopt,onChange:f=>listeners.push(f),refresh:()=>{if(want!==null&&!job)plan(0);},
 state:()=>({reason,lines:structuredClone(drawn),levels:structuredClone(memo?.list||[]),want,instrument:inst,asking:!!job,last:store.get(want)?.close.at(-1)??null,...stats})};
})();
