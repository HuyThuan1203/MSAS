/* Feedback 4 (C1-C9): high-impact USD news on the time axis. Presentation only, never an engine input.
 * Data: GET /api/news (the local server fetches Forex Factory; this page never talks to the internet).
 * studio.js calls render() at the end of draw(); markers are real buttons in #newsLayer over the canvas.
 * The pure time/geometry part is loadable in Node: tests/test_fb4_news_core.js. */
(function(root){
'use strict';
const GROUP_PX=22,GROUP_TOUCH_PX=30;

/* ---- time: never guess a zone (C6, C9) ------------------------------ */
const STAMP=/^(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?)?\s*(Z|UTC|[+-]\d\d(?::?\d\d)?)?$/i;
function offsetMinutes(z){
 const m=/^(?:UTC|GMT)?\s*(?:([+-])(\d\d?)(?::?(\d\d))?)?$/i.exec(z==='Z'||z==='z'?'UTC':String(z||'').trim());
 if(!m||!String(z||'').trim())return null;
 if(!m[1])return 0;
 const h=Number(m[2]),mm=Number(m[3]||0);
 return h>14||mm>59?null:(m[1]==='-'?-1:1)*(h*60+mm);
}
/* Candle time string -> epoch ms. An offset written in the string wins; otherwise the dataset zone; unknown -> null. */
function toEpochMs(time,zone){
 const m=STAMP.exec(String(time??'').trim());if(!m)return null;
 const off=offsetMinutes(m[8]||zone);if(off===null)return null;
 const ms=Date.UTC(+m[1],+m[2]-1,+m[3],+(m[4]||0),+(m[5]||0),+(m[6]||0))+(m[7]?Math.round(Number('0.'+m[7])*1000):0);
 return Number.isFinite(ms)?ms-off*60000:null;
}
/* Candle interval in ms: live candles carry it (months differ), datasets state it. */
function duration_ms(c,meta){const d=c.close_ms-c.open_ms;return d>0?d:(meta?.interval_seconds||0)*1000;}
const RS=()=>root.MSASResample||require('./resample.js');
/* A candle built from smaller ones over a clock change is an hour shorter or longer than its interval and says so (`end_ms`). */
function span_ms(c,meta){const p=c.end_ms?RS().parseTime(c.time):null;return p?c.end_ms-p.ms:duration_ms(c,meta);}
/* Slots from the newest candle's slot to the one an instant falls in, on the timeframe grid and without the weekend break (C5 / C5b); null when unknown. */
function futureSlots(at,candles,meta){
 const c=candles[candles.length-1],s=c?toEpochMs(c.time,meta?.timezone):null,d=c?duration_ms(c,meta):0;
 return s===null||!d?null:Math.floor(RS().future(candles,d).slot(at-s));
}
/* A dataset that ends about now (not an old import) also gets the countdown chip. */
function recent(candles,meta,now){
 const c=candles[candles.length-1],s=c?toEpochMs(c.time,meta?.timezone):null,d=c?duration_ms(c,meta):0;
 return s!==null&&d>0&&s<=now&&now-s<=3*d;
}
/* Where each event sits. Slot i of the chart spans xAt(i) +- step/2 and stands for the candle interval [open, open+duration),
 * so an event is placed at its exact fraction of that interval; in a gap between candles it goes to the boundary. An event
 * after the newest candle sits at its own future time on the same grid, as far as the plot reaches (C5).
 * events: [{at: epoch ms, ...}] sorted by at. Returns [{ev, x, upcoming}]. */
function place(events,geo,info,now){
 const {candles,current,meta}=info,{step,first,count,left,innerW,xAt}=geo;
 const zone=meta?.timezone,last=Math.min(current,first+count-1),out=[];
 const head=current===candles.length-1;                  // at the newest candle; in replay nothing after the cursor is shown
 const start=i=>toEpochMs(candles[i].time,zone);
 const dur=i=>span_ms(candles[i],meta);
 const end=i=>{const s=start(i),e=s+dur(i),n=i+1<candles.length?start(i+1):null;return n!==null&&n<e?n:e;};
 if(!candles[current]||start(current)===null||!dur(current))return out;
 const seen=last>=first;                                 // false once the view is panned past the newest candle
 if(!seen&&!head)return out;
 const s0=seen?start(first):null,future=end(current);
 const lowest=!seen?future:first>0?end(first-1):s0;      // an event in the gap before the first visible candle too
 const limit=!seen?future:last<current?Math.max(end(last),start(last+1)):end(last);
 let lo=0,hi=events.length;
 while(lo<hi){const m=(lo+hi)>>1;if(events[m].at<lowest)lo=m+1;else hi=m;}
 for(let k=lo;k<events.length;k++){
  const ev=events[k];let x;
  if(ev.at<limit){
   if(ev.at<s0)x=xAt(first)-step/2;
   else{
    let a=first,b=last;
    while(a<b){const m=(a+b+1)>>1;if(start(m)<=ev.at)a=m;else b=m-1;}
    x=ev.at<end(a)?xAt(a)-step/2+(ev.at-start(a))/dur(a)*step:xAt(a)+step/2;
   }
  }else if(head&&ev.at>=future){
   x=xAt(current)-step/2+RS().future(candles,duration_ms(candles[current],meta)).slot(ev.at-start(current))*step;
   if(x>left+innerW+.5)break;
  }else break;
  if(x<left-.5||x>left+innerW+.5)continue;
  out.push({ev,x,upcoming:ev.at>now});
 }
 return out;
}
/* Markers that would overlap become one (C4). The group sits where its first event is. */
function group(placed,min){
 const out=[];
 for(const p of placed.slice().sort((a,b)=>a.x-b.x)){
  const g=out[out.length-1];
  if(g&&p.x-g.x<min){g.events.push(p.ev);g.upcoming=g.upcoming&&p.upcoming;}
  else out.push({x:p.x,events:[p.ev],upcoming:p.upcoming});
 }
 return out;
}
/* Trust boundary: whatever /api/news returned, only well-formed USD High events reach the DOM. */
function clean(list){
 const out=[];
 if(!Array.isArray(list))return out;
 for(const e of list.slice(-5000)){
  if(!e||typeof e.id!=='string'||!/^[\w-]{1,64}$/.test(e.id)||typeof e.title!=='string'||!e.title||e.title.length>200||e.country!=='USD'||e.impact!=='High')continue;
  const at=toEpochMs(e.at,null);if(at===null)continue;
  const short=v=>typeof v==='string'&&v.length<=40?v:'';
  out.push({id:e.id,title:e.title,at,forecast:short(e.forecast),previous:short(e.previous)});
 }
 return out.sort((a,b)=>a.at-b.at);
}
const core={toEpochMs,offsetMinutes,futureSlots,recent,place,group,clean,GROUP_PX};
if(typeof module==='object'&&module.exports)module.exports=core;
if(typeof document==='undefined')return;

/* ---- page ------------------------------------------------------------ */
const I=root.MSASI18N,$=id=>document.getElementById(id);
Object.assign(I.UI.en,{newsToggle:'USD news',newsToggleTitle:'High-impact USD news on the time axis (Forex Factory)',
 newsOne:'High-impact USD news: {title}, {time}',newsMany:'{n} high-impact USD news events, first: {title}, {time}',
 newsDialog:'High-impact USD news',newsClose:'Close',newsChip:'USD · HIGH',newsForecast:'Forecast',newsPrevious:'Previous',
 newsIn:'in {d}',newsNext:'Next high-impact USD news: {title} in {d}. Show details.',
 newsSource:'Source: Forex Factory calendar',newsUpdated:'updated {age} ago',newsStale:'last update {age} ago; the newest fetch did not succeed or is late',
 newsNever:'not updated yet',newsNoZoneMark:'News markers are not placed: this dataset has no time zone',
 newsNoZone:'This dataset has no known time zone, so news events are not placed on its time axis. Import timestamps with an explicit UTC offset to see them.',
 newsD:'{d}d {h}h',newsH:'{h}h {m}m',newsM:'{m}m {s}s',newsDs:'{d}d {h}h',newsHs:'{h}h {m}m',newsMs:'{m}m {s}s',newsMin:'{m} min'});
Object.assign(I.UI.vi,{newsToggle:'Tin USD',newsToggleTitle:'Tin USD ảnh hưởng cao trên trục thời gian (Forex Factory)',
 newsOne:'Tin USD ảnh hưởng cao: {title}, {time}',newsMany:'{n} tin USD ảnh hưởng cao, đầu tiên: {title}, {time}',
 newsDialog:'Tin USD ảnh hưởng cao',newsClose:'Đóng',newsChip:'USD · CAO',newsForecast:'Dự báo',newsPrevious:'Kỳ trước',
 newsIn:'còn {d}',newsNext:'Tin USD ảnh hưởng cao tiếp theo: {title}, còn {d}. Xem chi tiết.',
 newsSource:'Nguồn: lịch Forex Factory',newsUpdated:'cập nhật {age} trước',newsStale:'cập nhật lần cuối {age} trước; lần tải mới nhất không thành công hoặc bị trễ',
 newsNever:'chưa cập nhật lần nào',newsNoZoneMark:'Không đặt dấu tin: bộ dữ liệu này không có múi giờ',
 newsNoZone:'Bộ dữ liệu này không có múi giờ xác định nên không đặt tin lên trục thời gian. Hãy nhập dữ liệu có ghi rõ độ lệch UTC để xem tin.',
 newsDs:'{d}n {h}g',newsHs:'{h}g {m}p',newsMs:'{m}p {s}s',newsD:'{d} ngày {h} giờ',newsH:'{h} giờ {m} phút',newsM:'{m} phút {s} giây',newsMin:'{m} phút'});

const STORE='msas.news.v1',POLL=300000;
const FLAG='<svg aria-hidden="true" viewBox="0 0 16 16"><circle cx="8" cy="8" r="8" fill="#fff"/><path d="M1 4.5h14M0 8h16M1 11.5h14" stroke="#d22f3d" stroke-width="1.8"/><path d="M8 0a8 8 0 0 0-8 8h8z" fill="#2b4a9b"/></svg>';
const lang=()=>($('languageSelect')?.value==='vi'?'vi':'en');
const t=(k,p)=>I.text(k,lang(),p);
let events=[],feed={fetched_at:null,stale:false},rev=0,on=true,available=false,loadedAt=0;
let geo=null,info=null,key='',layer=null,pop=null,chip=null,line=null,open=null,timer=null;   // open = {ids, anchor}
const nodes=new Map();
try{on=localStorage.getItem(STORE)!=='off';}catch(_){}

const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
const setText=(n,v)=>{if(n.textContent!==v)n.textContent=v;};
const utc=ms=>new Date(ms).toISOString().slice(0,16).replace('T',' ')+' UTC';
// The reader's own clock next to UTC; nothing when the computer runs on UTC.
const local=ms=>new Date(ms).getTimezoneOffset()?[{weekday:'short',day:'2-digit',month:'2-digit'},{hour:'2-digit',minute:'2-digit',timeZoneName:'short'}].map(o=>new Intl.DateTimeFormat(lang()==='vi'?'vi-VN':'en-GB',o).format(ms)).join(' '):'';
function duration(ms,short=''){
 const s=Math.max(0,Math.floor(ms/1000)),d=Math.floor(s/86400),h=Math.floor(s/3600)%24,m=Math.floor(s/60)%60;
 return d?t('newsD'+short,{d,h}):h?t('newsH'+short,{h,m}):t('newsM'+short,{m,s:s%60});
}
function age(ms){const m=Math.max(0,Math.floor(ms/60000));return m<60?t('newsMin',{m}):m<1440?t('newsH',{h:Math.floor(m/60),m:m%60}):t('newsD',{d:Math.floor(m/1440),h:Math.floor(m/60)%24});}
const redraw=()=>{key='';root.MSASStudio?.redraw?.();};

function ensureDom(){
 const box=$('chartBox');if(layer||!box)return !!layer;
 layer=el('div');layer.id='newsLayer';
 line=el('div','news-line');line.hidden=true;layer.append(line);
 chip=el('button','news-next');chip.id='newsNext';chip.type='button';chip.hidden=true;
 chip.append(el('span','news-next-title'),el('b','mono'));
 pop=el('div','news-popover');pop.id='newsPopover';pop.hidden=true;pop.tabIndex=-1;pop.setAttribute('role','dialog');
 box.append(layer,chip,pop);
 for(const b of [chip]){b.setAttribute('aria-haspopup','dialog');b.setAttribute('aria-controls','newsPopover');}
 // Forwarded so that wheel zoom / pan keeps working while the pointer rests on a marker.
 for(const n of [layer,chip])n.addEventListener('wheel',e=>{e.preventDefault();$('chart').dispatchEvent(new WheelEvent('wheel',e));},{passive:false});
 return true;
}
/* The button exists only when there is something to switch (never in the offline file or with news.enabled=false). */
function ensureToggle(){
 if($('toggleNews')||!available)return;
 const panel=$('layersPanel');if(!panel)return;
 const b=el('button','layer');b.type='button';b.id='toggleNews';
 const label=el('span','',t('newsToggle'));label.dataset.i18n='newsToggle';
 b.append(el('i'),label);b.dataset.i18nTitle='newsToggleTitle';b.title=t('newsToggleTitle');b.setAttribute('aria-pressed',String(on));
 const set=v=>{on=v;b.setAttribute('aria-pressed',String(on));if(!on)close();redraw();};
 b.addEventListener('click',()=>{set(!on);try{localStorage.setItem(STORE,on?'on':'off');}catch(_){}});
 panel.append(b);
}

// Two charts: chart 2 has no switch of its own and follows the one of the page (also between browser tabs).
root.addEventListener('storage',e=>{if(e.key!==STORE&&e.key!==null)return;on=e.newValue!=='off';$('toggleNews')?.setAttribute('aria-pressed',String(on));if(!on)close();redraw();});

/* ---- markers --------------------------------------------------------- */
function clearMarkers(){for(const n of nodes.values())n.remove();nodes.clear();if(line)line.hidden=true;}
function showLine(node){
 if(!node||!geo||node.dataset.eventIds===''){line.hidden=true;return;}
 line.hidden=false;line.style.left=node.style.left;line.style.top=geo.top+'px';line.style.height=(geo.bottom-geo.top)+'px';
}
function marker(id){
 let b=nodes.get(id);if(b)return b;
 b=el('button','news-marker');b.type='button';b.dataset.eventIds=id;
 b.setAttribute('aria-haspopup','dialog');b.setAttribute('aria-controls','newsPopover');b.setAttribute('aria-expanded','false');
 b.innerHTML=FLAG;b.append(el('em'));   // constant markup only
 for(const [type,fn] of [['pointerenter',()=>showLine(b)],['focus',()=>showLine(b)],['pointerleave',()=>showLine(anchorNode())],['blur',()=>showLine(anchorNode())]])b.addEventListener(type,fn);
 nodes.set(id,b);layer.append(b);return b;
}
function anchorNode(){return open?(open.chip?chip:nodes.get(open.ids)):null;}
function paint(){
 const zoneKnown=toEpochMs(info.candles[info.current]?.time,info.meta?.timezone)!==null;
 let groups=[];
 if(events.length&&zoneKnown){
  const touch=root.matchMedia?.('(pointer:coarse)').matches;
  groups=group(place(events,geo,info,Date.now()),touch?GROUP_TOUCH_PX:GROUP_PX);
 }else if(events.length)groups=[{x:geo.left+geo.innerW-9,events:[],unknown:true}];
 const keep=new Set();
 for(const g of groups){
  const ids=g.events.map(e=>e.id).join(','),b=marker(ids),n=g.events.length;keep.add(ids);
  b.style.left=g.x.toFixed(2)+'px';b.style.top=(geo.bottom+1)+'px';
  b.classList.toggle('upcoming',!!g.upcoming);b.classList.toggle('unknown',!!g.unknown);
  setText(b.lastChild,g.unknown?'?':n>1?String(n):'');
  const label=g.unknown?t('newsNoZoneMark'):t(n>1?'newsMany':'newsOne',{n,title:g.events[0].title,time:utc(g.events[0].at)});
  if(b.getAttribute('aria-label')!==label){b.setAttribute('aria-label',label);b.title=label;}
 }
 for(const [ids,b] of nodes)if(!keep.has(ids)){b.remove();nodes.delete(ids);}
}

/* ---- next event chip (live, or a dataset that ends about now) ---------- */
const nextEvent=()=>{const now=Date.now();return events.find(e=>e.at>now);};
function tick(){
 if(document.hidden)return;
 if(chip&&!chip.hidden)updateChip();
 if(open)for(const [n,at] of countdowns)setText(n,when(at));
 keepTime();
}
function keepTime(){   // one clock for the chip and the open popover; none when neither counts down
 const need=!!chip&&!chip.hidden||!!open&&countdowns.length>0;
 if(need&&!timer)timer=setInterval(tick,1000);else if(!need&&timer){clearInterval(timer);timer=null;}
}
function updateChip(){
 const show=on&&geo&&info&&info.current===info.candles.length-1&&(info.live||recent(info.candles,info.meta,Date.now())),e=show?nextEvent():null;
 if(!e){
  if(chip&&!chip.hidden){chip.hidden=true;if(open?.chip)close();}
  keepTime();return;
 }
 const same=events.filter(x=>x.at===e.at),ids=same.map(x=>x.id).join(','),name=(same.length>1?same.length+'× ':'')+e.title;
 if(open?.chip&&chip.dataset.eventIds!==ids)close();   // never describe a release the chip no longer names
 chip.hidden=false;chip.dataset.eventIds=ids;
 const left=geo.left+geo.innerW+3;
 chip.style.left=left+'px';chip.style.top=(geo.bottom+8)+'px';chip.style.maxWidth=Math.max(60,geo.w-left-3)+'px';
 chip.classList.toggle('narrow',geo.w-left<150);      // no room for a readable name: the countdown only, the name stays in the tooltip
 const d=duration(e.at-Date.now());
 setText(chip.firstChild,name);setText(chip.lastChild,duration(e.at-Date.now(),'s'));
 chip.classList.toggle('soon',e.at-Date.now()<900000);
 chip.setAttribute('aria-label',t('newsNext',{title:name,d}));chip.title=name+' · '+utc(e.at);
 keepTime();
}

/* ---- popover ---------------------------------------------------------- */
let countdowns=[];                                       // [node, instant] of the open popover
const when=at=>{const now=Date.now();return utc(at)+(at>now?' · '+t('newsIn',{d:duration(at-now)}):'');};
function fill(){
 const inside=pop.contains(document.activeElement)&&document.activeElement!==pop,scroll=pop.scrollTop;countdowns=[];
 const ids=(open.chip?chip.dataset.eventIds:open.ids).split(',').filter(Boolean),list=events.filter(e=>ids.includes(e.id));
 pop.replaceChildren();pop.setAttribute('aria-label',t('newsDialog'));
 const x=el('button','news-x','×');x.type='button';x.setAttribute('aria-label',t('newsClose'));pop.append(x);
 if(!ids.length)pop.append(el('p','news-why',t('newsNoZone')));
 for(const e of list){
  const art=el('article'),stamp=el('div','news-time mono',when(e.at));
  if(e.at>Date.now())countdowns.push([stamp,e.at]);
  art.append(el('span','news-tag',t('newsChip')),el('h3','',e.title),stamp);
  if(local(e.at))art.append(el('div','news-time news-local mono',local(e.at)));
  const dl=el('dl');
  for(const [k,v] of [['newsForecast',e.forecast],['newsPrevious',e.previous]]){const d=el('div');d.append(el('dt','',t(k)),el('dd','mono',v||'—'));dl.append(d);}
  art.append(dl,el('p','news-why',root.MSASNewsCatalog.explain(e.title,lang()).text));
  pop.append(art);
 }
 const stamp=toEpochMs(feed.fetched_at,null);
 const foot=el('footer',feed.stale?'stale':'',t('newsSource')+' · '+(stamp===null?t('newsNever'):t(feed.stale?'newsStale':'newsUpdated',{age:age(Date.now()-stamp)})));
 pop.append(foot);pop.scrollTop=scroll;if(inside)x.focus({preventScroll:true});keepTime();
}
function position(){
 const a=anchorNode(),box=$('chartBox');if(!a||!box)return;
 const cx=a===chip?chip.offsetLeft+chip.offsetWidth/2:parseFloat(a.style.left),w=pop.offsetWidth;
 pop.style.left=Math.max(8,Math.min(box.clientWidth-w-8,cx-w/2))+'px';
 pop.style.bottom=(box.clientHeight-a.offsetTop+8)+'px';
 pop.style.maxHeight=Math.max(120,a.offsetTop-16)+'px';
}
function close(focus){
 if(!open)return;
 const a=anchorNode();open=null;countdowns=[];pop.hidden=true;line.hidden=true;keepTime();
 if(a){a.setAttribute('aria-expanded','false');if(focus)a.focus();}
}
function toggle(node){
 const same=anchorNode()===node;
 close();if(same)return;
  // C5b: the chip first brings the event into view (studio.js decides whether it is within reach).
 if(node===chip&&root.MSASStudio?.showFuture){
  const e=events.find(x=>x.id===chip.dataset.eventIds.split(',')[0]),slots=e?futureSlots(e.at,info.candles,info.meta):null;
  if(slots!==null)root.MSASStudio.showFuture(slots);
 }
 open={ids:node.dataset.eventIds,chip:node===chip};
 node.setAttribute('aria-expanded','true');fill();pop.hidden=false;position();
 if(node!==chip)showLine(node);
 pop.focus({preventScroll:true});
}
/* Window capture: these run before the drawing tools' capture handlers on #chartBox, so a marker stays clickable while a
 * drawing tool is active and a press on a marker never draws, pans or seeks. */
const ours=e=>e.target.closest?.('.news-marker,#newsNext,#newsPopover');
for(const type of ['pointerdown','mousedown','click','dblclick'])root.addEventListener(type,e=>{
 const hit=ours(e);
 if(!hit){if(type==='pointerdown')close();return;}
 e.stopPropagation();
 if(type!=='click')return;
 if(hit!==pop)toggle(hit);else if(e.target.closest('.news-x'))close(true);
},true);
root.addEventListener('keydown',e=>{
 if(!open)return;
 if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close(true);}
 else if(pop.contains(e.target)&&!e.ctrlKey&&!e.metaKey&&!e.altKey)e.stopPropagation();   // Space and the arrows scroll the text, they do not drive the replay behind it
},true);

/* ---- draw hook -------------------------------------------------------- */
function render(g,i){
 if(!g||!i?.candles?.length||!ensureDom())return;
 geo=g;info=i;
 const shown=on&&available&&events.length>0;
 // Runs every frame: do nothing unless something that decides a position or a label changed.
 const next=[shown,rev,lang(),g.first,g.count,g.step,g.left,g.innerW,g.bottom,g.w,i.current,i.candles.length,i.live,i.meta?.timezone,i.meta?.interval_seconds,
  i.candles[0].time,i.candles[i.current]?.time,Math.floor(Date.now()/60000)].join('|');
 if(next===key)return;
 key=next;
 if(!shown){clearMarkers();updateChip();close();return;}
 paint();updateChip();
 if(open){
  const a=anchorNode();
  if(!a||a.hidden)close();else{a.setAttribute('aria-expanded','true');fill();position();showLine(open.chip?null:a);}
 }
}

/* ---- data ------------------------------------------------------------- */
async function load(){
 loadedAt=Date.now();
 try{
  const r=await fetch('/api/news',{credentials:'same-origin',cache:'no-store'});
  if(!r.ok)return;
  const body=await r.json();
  events=clean(body.events);feed={fetched_at:body.fetched_at,stale:!!body.stale};
  available=body.enabled===true||events.length>0;
  rev++;ensureToggle();redraw();
 }catch(_){ /* keep the last events; the popover shows their age */ }
}
// The single-file offline build has no server and no network (C8).
if(!root.MSASOfflineAPI&&/^https?:$/.test(location.protocol)){
 load();
 setInterval(()=>{if(!document.hidden)load();},POLL);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-loadedAt>POLL)load();});
}
root.MSASNews={render,reload:load,core,state:()=>({on,available,count:events.length,open:open?open.ids:null})};
})(typeof window!=='undefined'?window:globalThis);
