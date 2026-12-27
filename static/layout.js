/* MSAS chart layout (Feedback 4 B): one chart, two left/right, or two top/bottom, with TradingView-style sync switches.
 *
 * Chart 2 is this same page in a same-origin <iframe id="pane2"> (`?pane=2`, compact chrome): every chart keeps its own engine, live stream,
 * drawings and replay cursor, and nothing mutable is shared. The two documents talk ONLY through the small postMessage protocol below, which
 * also works for the single-file build on file:// (frames there are opaque origins). The sender window is checked and every field is validated.
 *
 *   hello   pane -> host   listening, send me the config
 *   config  host -> pane   sync switches, language, display settings, the host's series (idempotent)
 *   active  pane -> host   the user is working in chart 2
 *   source  both           what I show now
 *   open    both           show this instrument and / or this timeframe (Symbol / Interval sync)
 *   push    host -> pane   a switch was turned on while chart 2 was active: chart 2 is the one to follow
 *   want    both           tell me your view (after a load; answered with `range`, null = I have no moment to give)
 *   range   both           my visible time span and my replay cursor
 *   cross   both           the instant under my crosshair, or null
 *   list    both           the imported datasets changed (the offline build carries them along: its imports live in one document only)
 *
 * No feedback loops: applying a message never sends the same kind of message. Views are compared with the last one sent OR applied, and a
 * source opened on request is recognised when it loads. Pointer and view messages are limited to one per animation frame.
 * No look-ahead: with Visible range on, a chart never shows a candle that closes after the other chart's cursor candle. A chart in which nothing had
 * closed at that moment is covered, remembers the moment (`early` in studio.js) and never sends a time.
 *
 * MSASLayoutCore (pure part) is loadable in Node: tests/test_fb4_layout_protocol.js.
 */
(function(root,factory){
 const api=factory(typeof module==='object'&&module.exports?require('./resample.js'):root.MSASResample);
 if(typeof module==='object'&&module.exports)module.exports=api;
 root.MSASLayoutCore=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(R){
'use strict';
const KEY='msas.layout.v1',V=1,MIN_RATIO=20,MAX_RATIO=80,MIN_BARS=8,MAX_BARS=1000;   // MAX_BARS: only for a synced view (H4 beside M15); the user's own zoom stops at 200
const LAYOUTS=['1','2v','2h'],SYNC=['symbol','interval','crosshair','range'];
const isObj=x=>!!x&&typeof x==='object'&&!Array.isArray(x),num=x=>typeof x==='number'&&Number.isFinite(x);
const clampRatio=r=>num(r)?Math.round(Math.max(MIN_RATIO,Math.min(MAX_RATIO,r))*10)/10:50;
const idOk=x=>typeof x==='string'&&/^[A-Za-z0-9_.:-]{1,120}$/.test(x)&&(!x.startsWith('live:')||/^live:[a-z0-9_-]{1,40}:[A-Z0-9._-]{1,30}$/.test(x));
const tfOk=x=>typeof x==='string'&&/^(OHLC|(M|H|D|W|MN)\d{1,5})$/.test(x);
const source=x=>isObj(x)&&idOk(x.id)?{id:x.id,tf:tfOk(x.tf)?x.tf:null}:null;
const switches=x=>Object.fromEntries(SYNC.map(k=>[k,isObj(x)&&x[k]===true]));
/** Stored layout text -> a valid state. Anything unreadable or out of range falls back field by field; never throws. */
function parseState(raw){
 let o=null;try{o=JSON.parse(raw);}catch(_){}
 if(!isObj(o))o={};
 return {layout:LAYOUTS.includes(o.layout)?o.layout:'1',ratio:clampRatio(o.ratio),sync:switches(o.sync),pane1:source(o.pane1),pane2:source(o.pane2)};
}
const serialize=s=>JSON.stringify({v:V,layout:s.layout,ratio:s.ratio,sync:s.sync,pane1:s.pane1,pane2:s.pane2});
/* ---- messages: every field is copied out by type, so nothing unknown gets through ------------------------------------------------------- */
const clock=x=>idOk(x.base)&&typeof x.known==='boolean'?{base:x.base,known:x.known}:null;
function view(x){
 if(!isObj(x)||!clock(x)||!['from','to','cursor','slots','step'].every(k=>num(x[k])))return null;
 const slots=Math.round(x.slots);
 const ahead=x.ahead??0;
 if(!(x.from<=x.to)||slots<1||slots>10*MAX_BARS||x.step<0||!Number.isInteger(ahead)||ahead<0||ahead>10*MAX_BARS)return null;
 return {from:x.from,to:x.to,cursor:x.cursor,slots,step:x.step,ahead,live:x.live===true,...clock(x)};
}
const READ={
 hello:()=>({}),active:()=>({}),want:()=>({}),
 config:m=>({sync:switches(m.sync),lang:m.lang==='vi'?'vi':'en',series:String(m.series||'').slice(0,200),
  layers:isObj(m.layers)?Object.fromEntries(Object.entries(m.layers).filter(([k,v])=>/^[A-Za-z]{1,40}$/.test(k)&&typeof v==='boolean')):{},
  ...(isObj(m.sess)?{sess:m.sess}:{}),...(isObj(m.zones)?{zones:m.zones}:{}),
  struct:isObj(m.struct)&&num(m.struct.minPct)&&num(m.struct.maxPct)?{minPct:m.struct.minPct,maxPct:m.struct.maxPct}:null}),
 source:m=>source(m)&&clock(m)?{...source(m),...clock(m),zone:typeof m.zone==='string'?m.zone.slice(0,40):null,fallback:m.fallback===true}:null,
 open:m=>{const id=m.id===null?null:idOk(m.id)?m.id:undefined,tf=m.tf===null?null:tfOk(m.tf)?m.tf:undefined;
  return id===undefined||tf===undefined||(id===null&&tf===null)?null:{id,tf,from:tfOk(m.from)?m.from:null};},
 push:m=>SYNC.includes(m.key)?{key:m.key}:null,
 range:m=>m.view===null?{view:null}:view(m.view)?{view:view(m.view)}:null,
 cross:m=>m.t===null?{t:null}:num(m.t)&&clock(m)?{t:m.t,...clock(m)}:null,
 list:m=>m.data===null?{data:null}:Array.isArray(m.data)&&m.data.length<=200&&m.data.every(isObj)?{data:m.data}:null
};
/** Raw postMessage data -> {type, ...validated fields} or null. */
function parseMessage(d){
 if(!isObj(d)||d.msas!=='pane'||d.v!==V||typeof d.type!=='string'||!Object.prototype.hasOwnProperty.call(READ,d.type))return null;
 const m=READ[d.type](d);return m&&{type:d.type,...m};
}
/* ---- time ------------------------------------------------------------------------------------------------------------------------------ */
/** How two charts may be aligned: 'absolute' (both carry a UTC offset), 'same' (same dataset), 'clock' (both files have no zone: their written
 *  clocks are compared, and the panel says so), or null (one is known, the other is not: any alignment would be a guess). */
function clocks(a,b){return a.base===b.base?'same':a.known&&b.known?'absolute':!a.known&&!b.known?'clock':null;}
/** What a chart with candles `t` ({open[],close[]}, interval `step`) shows for the other chart's view `v` (from / to = the edges of its window as
 *  instants; `to` is later than `cursor` when there is empty space right of its newest candle, and `right` is then past this chart's cursor too):
 *  {cursor, right, count, limited} or {none:true} when no candle of it had closed by then. The cursor is the last candle CLOSED at or before
 *  the source cursor's close. `candles` (those of `t`) give the time axis right of the cursor, which skips weekends. `limited` = its data or the zoom limits do not cover the whole span. */
function planRange(v,t,step,candles=null){
 const n=t.open.length,cursor=R.lastAtOrBefore(t.close,v.cursor);
 if(cursor<0)return {none:true};
 const right=Math.max(0,R.lastAtOrBefore(t.close,v.to,cursor)),edge=Math.min(v.to,v.cursor);
 const late=cursor===n-1&&edge-t.close[n-1]>=(step||1);                   // this data ends earlier: its last candle stays at the edge
 // `v.to` past the cursor: `right` is this chart's cursor candle, and slot 1 of its axis begins where that candle ends.
 const slots=()=>candles?R.future(candles,step,right).slot(v.to-t.open[right])-1:(v.to-t.close[right])/step;
 const after=!late&&v.to>v.cursor&&step>0?Math.round(slots()):0;
 let left=R.lastAtOrBefore(t.open,v.from),before=0;
 if(left<0){left=0;before=step>0?(t.open[0]-v.from)/step:0;}
 else if(t.close[left]<=v.from)left++;                                    // the span starts in a gap of this series
 const bars=Math.round(Math.max(1,right-left+1)+before+after),count=Math.max(MIN_BARS,Math.min(MAX_BARS,bars));
 return {cursor,right:right+after,count,limited:bars!==count||before>=1||late};
}
/** Index of the candle whose interval contains the instant, at most `cursor`; -1 = none. */
function candleAt(t,instant,cursor){const i=R.lastAtOrBefore(t.open,instant,cursor);return i>=0&&instant<t.close[i]?i:-1;}
return {KEY,V,LAYOUTS,SYNC,MIN_RATIO,MAX_RATIO,MIN_BARS,MAX_BARS,clampRatio,parseState,serialize,parseMessage,clocks,planRange,candleAt};
});

(function(){
'use strict';
if(typeof document==='undefined')return;     // Node: only MSASLayoutCore is wanted
const C=window.MSASLayoutCore,R=window.MSASResample,I=window.MSASI18N;
const $=id=>document.getElementById(id),html=document.documentElement;
Object.assign(I.UI.en,{
 layoutMenu:'Chart layout',layoutTitle:'LAYOUT',layoutOne:'One chart',layoutSide:'Two charts, left and right',layoutStack:'Two charts, top and bottom',
 syncTitle:'SYNC IN LAYOUT',syncSymbol:'Symbol',syncSymbolHint:'Both charts show the same instrument',syncInterval:'Interval',syncIntervalHint:'Both charts use the same timeframe',
 syncCrosshair:'Crosshair',syncCrosshairHint:'The same moment is marked in both charts',syncRange:'Visible range',syncRangeHint:'Same time span; in replay the other chart only shows candles already closed',
 syncNeedsTwo:'Choose two charts to use the sync switches.',
 clockMixed:'Crosshair and range are not synced: only one of the two charts states its time zone, so their times cannot be compared.',
 clockFile:'Neither file states a time zone. The charts are aligned by the clock written in the files; check that both use the same zone.',
 clockZones:'The files are written in different time zones ({a} / {b}). The charts are aligned by absolute time and both show New York time.',
 paneTitle:'Chart 2',paneDivider:'Resize the two charts (arrow keys, double-click for equal size)',
 rangeLimited:'Range limited by zoom or data',rangeWait:'Waiting for the other chart…',rangeNone:'No closed candle here at the time shown in the other chart.',
 frameLabel:'Timeframe',frameNone:'{tf}: no complete candle in this data',frameFrom:'from {tf}',frameMissing:'{count} missing',
 frameTip:'{tf} candles are built locally from closed {base} candles. Missing {base} candles inside them: {missing} (in {affected}). Incomplete {tf} candles at the ends, not shown: {dropped}.',
 frameAhead:'No {tf} candle had closed yet at that moment: replay moved forward to the first one.',
 openNoFrame:'{tf} is not available for this instrument; showing {now}.',openGone:'The saved instrument of this chart is no longer available.'
});
Object.assign(I.UI.vi,{
 layoutMenu:'Bố cục biểu đồ',layoutTitle:'BỐ CỤC',layoutOne:'Một biểu đồ',layoutSide:'Hai biểu đồ, trái và phải',layoutStack:'Hai biểu đồ, trên và dưới',
 syncTitle:'ĐỒNG BỘ TRONG BỐ CỤC',syncSymbol:'Mã giao dịch',syncSymbolHint:'Hai biểu đồ hiển thị cùng một mã',syncInterval:'Khung thời gian',syncIntervalHint:'Hai biểu đồ dùng cùng khung thời gian',
 syncCrosshair:'Con trỏ chữ thập',syncCrosshairHint:'Đánh dấu cùng thời điểm trên cả hai biểu đồ',syncRange:'Vùng hiển thị',syncRangeHint:'Cùng khoảng thời gian; khi replay, biểu đồ kia chỉ hiện nến đã đóng',
 syncNeedsTwo:'Chọn hai biểu đồ để dùng các công tắc đồng bộ.',
 clockMixed:'Không đồng bộ con trỏ và vùng hiển thị: chỉ một trong hai biểu đồ có múi giờ nên không thể so sánh thời gian.',
 clockFile:'Cả hai file đều không ghi múi giờ. Hai biểu đồ được căn theo giờ ghi trong file; hãy kiểm tra chúng dùng cùng múi giờ.',
 clockZones:'Hai file ghi theo múi giờ khác nhau ({a} / {b}). Hai biểu đồ được căn theo thời gian tuyệt đối và đều hiển thị giờ New York.',
 paneTitle:'Biểu đồ 2',paneDivider:'Đổi kích thước hai biểu đồ (phím mũi tên, nhấp đúp để chia đều)',
 rangeLimited:'Vùng hiển thị bị giới hạn bởi mức zoom hoặc dữ liệu',rangeWait:'Đang chờ biểu đồ kia…',rangeNone:'Chưa có nến nào đóng tại thời điểm đang xem ở biểu đồ kia.',
 frameLabel:'Khung thời gian',frameNone:'{tf}: dữ liệu chưa đủ một nến hoàn chỉnh',frameFrom:'từ {tf}',frameMissing:'thiếu {count}',
 frameTip:'Nến {tf} được ghép tại máy từ các nến {base} đã đóng. Số nến {base} bị thiếu bên trong: {missing} (ở {affected} nến). Số nến {tf} chưa đủ ở hai đầu, không hiển thị: {dropped}.',
 frameAhead:'Tại thời điểm đó chưa có nến {tf} nào đóng: replay đã chuyển tới nến đầu tiên.',
 openNoFrame:'Mã này không có khung {tf}; đang hiển thị {now}.',openGone:'Mã đã lưu của biểu đồ này không còn nữa.'
});
const t=(k,p={})=>I.text(k,html.lang==='vi'?'vi':'en',p);
const PANE2=html.dataset.pane==='2',query=new URLSearchParams(location.search),FILE=location.protocol==='file:';
const S=()=>window.MSASStudio?.pane;
let st=C.parseState(null),store=true;
if(PANE2){const on=(query.get('sync')||'').split(',');for(const k of C.SYNC)st.sync[k]=on.includes(k);}
else try{st=C.parseState(localStorage.getItem(C.KEY));}catch(_){store=false;}
let frame=null,active=1,peer=null,ready=false;       // peer = the other chart's last `source`; ready = it listens
let mine=null,pending=null,wanted=null,waiting=null,owed=false,cover='',lastSig='',mark=null,hostSeries='',listSig=null;
const stats={sent:{},got:{},bad:0};
let listed;const firstList=new Promise(r=>{listed=r;});
const save=()=>{if(!PANE2&&store)try{localStorage.setItem(C.KEY,C.serialize(st));}catch(_){}};
const two=()=>PANE2||st.layout!=='1';

/* ---- transport ------------------------------------------------------------------------------------------------------------------------- */
const other=()=>PANE2?window.parent:frame?.contentWindow;
function post(type,body={}){
 const w=other();if(!w||(!PANE2&&!ready))return;
 stats.sent[type]=(stats.sent[type]||0)+1;
 w.postMessage({msas:'pane',v:C.V,type,...body},FILE?'*':location.origin);
}
window.addEventListener('message',ev=>{
 if(!ev.source||ev.source!==other()||(!FILE&&ev.origin!==location.origin))return;
 const m=C.parseMessage(ev.data);if(!m){stats.bad++;return;}
 stats.got[m.type]=(stats.got[m.type]||0)+1;
 if(PANE2?['hello','active'].includes(m.type):['config','push'].includes(m.type))return;     // one-way messages
 ON[m.type](m);
});
const ON={
 hello(){ready=true;sendConfig();sendList(true);if(mine)post('source',mine);},
 active(){if(document.activeElement===frame)setActive(2);closeMenu(false);},      // a late message never undoes a click on chart 1 that came after it
 config(m){
  const was=st.sync;st.sync=m.sync;hostSeries=m.series;
  if(html.lang!==m.lang){$('languageSelect').value=m.lang;$('languageSelect').dispatchEvent(new Event('change',{bubbles:true}));}
  window.MSASSettings?.adopt?.(m.layers,m.struct);
  if(m.sess)window.MSASSessions?.adopt(m.sess);if(m.zones)window.MSASMarketTime?.adopt(m.zones);       // both check every field themselves
  dropped(was);
 },
 source(m){
  peer=m;if(!PANE2&&!m.fallback){st.pane2={id:m.id,tf:m.tf};save();}
  if(mine&&st.sync.range&&!C.clocks(mine,m)){S().release();setCover('');note(false);}        // nothing can hold this chart any more
  panelState();
 },
 open:m=>void resolve(m),
 push:m=>push(m.key),
 want(){if(mine)answer();else owed=true;},
 range(m){if(st.sync.range||waiting)adopt(m.view);},              // Range sync off: the replay cursors are independent
 cross(m){mark=m.t===null||!mine||!C.clocks(mine,m)?null:m.t;paintMark();},
 list(m){if(m.data)window.MSASOfflineAPI?.adopt?.(m.data);listSig=null;S()?.refreshList().catch(()=>{}).then(()=>{listSig=listNow();listed();});}
};
function sendConfig(){
 if(PANE2)return;
 post('config',{sync:st.sync,lang:html.lang,series:series(),layers:{...window.MSASSettings?.layers},struct:window.MSASSettings?.structure?.get()||null,
  sess:window.MSASSessions?.get()||null,zones:window.MSASMarketTime?.zones()||null});
}
const series=()=>mine?mine.id+'|'+mine.tf:'';
const listNow=()=>[...$('datasetSelect').options].map(o=>o.value).filter(v=>!v.startsWith('live:')).join('|');
function sendList(force){
 const sig=listNow();if(sig===listSig&&!force)return;
 const first=listSig===null;listSig=sig;
 if(!first||force)post('list',{data:window.MSASOfflineAPI?.imported?.()||null});
}

/* ---- source: instrument and timeframe ---------------------------------------------------------------------------------------------------- */
// studio.js calls this after every load (also a live resync of the same series, which changes nothing here).
function loaded(){
 const now=S().info(),old=mine,moved=!old||old.id!==now.id;
 mine=now;syncFrames();sendList(false);
 if(old&&!moved&&old.tf===now.tf)return;
 const by=pending===now.id?'sync':old?'user':'boot';pending=null;
 mark=null;paintMark();note(false);
 const fallback=by==='boot'&&!!wanted?.id.startsWith('live:')&&wanted.id!==now.id;        // the feed is down for now: the saved choice stays
 if(!PANE2){if(!fallback){st.pane1={id:now.id,tf:now.tf};save();}sendConfig();}
 post('source',{...now,fallback});
 if(by==='user'){
  const id=st.sync.symbol&&old.id!==now.id?now.id:null,tf=st.sync.interval&&(old.tf!==now.tf||id)?now.tf:null;
  if(id||tf)post('open',{id,tf,from:now.tf});
 }
 if(owed){owed=false;answer();}
 // Take the time from the other chart. `hard`: its moment counts; `soft`: chart 1 was given other data, which may lie in another period and then
 // leads; `sync`: opened on request, the other one leads; `place`: no range sync, the user gave chart 2 other data: it only starts at the moment of chart 1.
 const how=st.sync.range?by==='sync'?'sync':PANE2||!moved?'hard':'soft':PANE2&&moved&&(by==='user'||by==='boot'&&query.get('fresh')==='1')?'place':null;
 if(two()&&how&&(PANE2||(ready&&by!=='boot'))){
  waiting={how,moved};if(how!=='place')setCover('wait');post('want');
 }else lastSig=sigOf(S().view());
 panelState();
}
// Symbol / Interval sync: open what the other chart asks for, as far as this chart can, and say so when it cannot.
async function resolve(m){
 const s=S();if(!mine)return;
 const cur=mine,id=m.id||cur.id;let tf=m.tf||cur.tf;
 if(id.startsWith('live:')){
  const offered=window.MSASLive?.frames?.(id.split(':')[1])||[];
  tf=[tf,cur.tf,m.from].find(x=>offered.includes(x))||offered[0]||tf;
 }
 if(id===cur.id&&tf===cur.tf){if(m.tf&&m.tf!==tf)refused(m.tf);return;}
 const at=s.view();pending=id;
 try{await s.open(id,tf);if(id!==cur.id&&mine.id===id)startAt(at);}finally{if(pending===id)pending=null;}      // also when the answer was "not possible" and nothing changed here
 if(m.tf&&mine.id===id&&mine.tf!==m.tf)refused(m.tf);
}
const refused=tf=>window.MSASStudio.popupNotice(t('openNoFrame',{tf,now:mine.tf}),'warning');
function push(key){
 if(!mine)return;
 if(key==='symbol')post('open',{id:mine.id,tf:st.sync.interval?mine.tf:null,from:mine.tf});
 else if(key==='interval')post('open',{id:null,tf:mine.tf,from:mine.tf});
 else if(key==='range')answer();
}

/* ---- visible range and replay cursor ------------------------------------------------------------------------------------------------------- */
// A live chart that follows its newest candle is one steady state: each new candle is not a user action and is not sent.
const sigOf=v=>v?(v.live?'live|'+v.slots+'|'+v.ahead:[v.from,v.to,v.cursor,v.slots].join('|')):'';
function answer(){
 if(S().early()!==null||(waiting&&waiting.how!=='soft'))return post('range',{view:null});
 const v=S().view();lastSig=sigOf(v);post('range',{view:v});
}
/** The other chart's replay moment holds this one: a timeframe without a closed candle at that moment is covered, not moved forward. */
const holds=()=>two()&&st.sync.range&&!!mine&&!!peer&&!!C.clocks(mine,peer);
/** Start at the last candle closed at the moment of `v`, or at the last candle when this series does not cover it. */
function startAt(v){
 const s=S();if(mine.live&&(!v||v.live))return;
 const c=s.times().close,i=v&&C.clocks(mine,v)?R.lastAtOrBefore(c,v.cursor):-1;
 s.place(i>=0&&v.cursor<c.at(-1)+(mine.step||1)?i:c.length-1);
}
function drawn(){                                       // studio.js: end of every drawn frame, so at most one message per frame
 paintMark();
 if(!st.sync.range||!two()||waiting||!mine)return;
 if(S().early()!==null){setCover('none');return;}
 const v=S().view(),sig=sigOf(v);if(sig===lastSig)return;
 lastSig=sig;setCover('');note(false);post('range',{view:v});
}
function adopt(v){
 const how=waiting?.how,moved=!!waiting?.moved,s=S();waiting=null;
 if(!mine)return;
 if(how==='place'){startAt(v);lastSig=sigOf(s.view());return;}
 if(!v){                                                 // the other chart has no moment to give: this one keeps its own, and leads if the user acted here
  setCover(s.early()!==null?'none':'');note(false);
  lastSig=how==='sync'?sigOf(s.view()):'';window.MSASStudio.redraw();return;
 }
 if(!C.clocks(mine,v)){s.release();if(PANE2&&how&&moved)startAt(null);setCover('');note(false);lastSig=sigOf(s.view());return;}
 if(v.live&&mine.live){
  const k=v.step&&mine.step?v.step/mine.step:0,slots=Math.round(v.ahead*k);
  s.follow(k?Math.max(C.MIN_BARS,Math.min(C.MAX_BARS,Math.round(v.slots*k))):null,slots);
  setCover('');note(s.view().ahead<slots);
 }else{
  const tm=s.times(),p=C.planRange(v,tm,mine.step,s.candles());
  if(how==='soft'&&(p.none||tm.close.at(-1)<=v.from)){    // the user picked data from another period: that choice stands, the other chart follows it
   setCover('');lastSig='';window.MSASStudio.redraw();return;
  }
  if(p.none){s.seek({cursor:0,right:0,count:null,moment:v.cursor});setCover('none');note(false);lastSig='';return;}
  s.seek(p);setCover('');note(p.limited||(p.right>p.cursor&&s.view().to<s.edge(p.right-p.cursor)));
 }
 lastSig=sigOf(s.view());
}
function setCover(kind){
 if(cover===kind)return;cover=kind;
 if(kind)html.dataset.cover=kind;else delete html.dataset.cover;
 let el=$('rangeCover');
 if(!el){el=document.createElement('div');el.id='rangeCover';el.className='range-cover';el.setAttribute('role','status');$('chartBox').append(el);}
 el.hidden=!kind;const key=kind==='none'?'rangeNone':'rangeWait';el.dataset.i18n=key;el.textContent=kind?t(key):'';
}
function note(on){
 let el=$('rangeNote');if(!el){if(!on)return;el=document.createElement('div');el.id='rangeNote';el.className='range-note';el.dataset.i18n='rangeLimited';$('chartBox').append(el);}
 el.hidden=!on;el.textContent=t('rangeLimited');
}

/* ---- crosshair by time ------------------------------------------------------------------------------------------------------------------------ */
let crossSent=null,crossNext=null,crossFrame=0,aiming=false;       // aiming: the mouse rests or moves over this chart with no button down
function crossMoved(instant){
 if(instant===crossNext&&(crossFrame||instant===crossSent))return;
 crossNext=instant;
 if(!crossFrame)crossFrame=requestAnimationFrame(()=>{crossFrame=0;if(crossNext===crossSent)return;crossSent=crossNext;post('cross',crossSent===null?{t:null}:{t:crossSent,base:mine.base,known:mine.known});});
}
/** studio.js, every drawn frame: the candle now under a resting pointer (null = none), as this chart's own crosshair shows it. */
function hovered(i){if(aiming&&st.sync.crosshair&&two()&&mine)crossMoved(i===null||cover||!crosshairOn()?null:openOf(i));}
const openOf=i=>S().times().open[i]??S().forming()?.open??null;
const crosshairOn=()=>$('toolCrosshair').getAttribute('aria-pressed')==='true';
function watchPointer(){
 const c=$('chart'),aim=ev=>{
  aiming=!ev.buttons;if(!st.sync.crosshair||!two()||!mine)return;
  const g=S().geo(),r=c.getBoundingClientRect(),x=ev.clientX-r.left,y=ev.clientY-r.top;if(!g)return;
  const i=Math.floor((x-g.left)/g.step)+g.first,ok=crosshairOn()&&!cover&&!ev.buttons&&y>=g.top&&y<=g.bottom&&x>=g.left&&i>=g.first&&i<g.first+g.count&&!!S().at(i);
  crossMoved(ok?openOf(i):null);
 };
 c.addEventListener('mousemove',aim);c.addEventListener('mouseup',aim);   // released after a drag: the pointer rests again
 c.addEventListener('mouseleave',()=>{aiming=false;if(crossSent!==null||crossNext!==null)crossMoved(null);});
}
// The mark is one DOM element over the canvas: a synced crosshair never redraws the other chart's candles.
function paintMark(){
 let el=$('syncCross');const s=S(),g=s?.geo();
 let i=-1;if(mark!==null&&st.sync.crosshair&&two()&&g&&!cover&&crosshairOn()){
  i=C.candleAt(s.times(),mark,s.cursor());const f=i<0&&s.forming();if(f&&mark>=f.open&&mark<f.close)i=s.cursor()+1;   // still forming here: what this chart draws now
 }
 if(i<0||i<g.first||i>=g.first+g.count){if(el)el.hidden=true;s?.mark(null);return;}
 if(!el){el=document.createElement('div');el.id='syncCross';el.className='sync-cross';el.setAttribute('aria-hidden','true');el.append(document.createElement('i'),document.createElement('b'));$('chartBox').append(el);}
 el.hidden=false;el.dataset.index=String(i);
 el.style.cssText=`left:${g.xAt(i)-g.step/2}px;width:${g.step}px;top:${g.top}px;height:${g.bottom-g.top}px`;
 el.lastChild.textContent=s.stamp(s.at(i).time);
 s.mark(i);                                                        // the same candle's box and O/H/L/C (studio.js)
}
// Things a switched-off sync leaves behind are removed at once.
function dropped(was){
 if(was.range&&!st.sync.range){waiting=null;setCover('');note(false);S()?.release();}
 if(was.crosshair&&!st.sync.crosshair){mark=null;paintMark();}
}

/* ---- local timeframe of a dataset (B4) ------------------------------------------------------------------------------------------------------ */
function syncFrames(){
 let sel=$('dataTimeframe'),chip=$('frameNote');
 if(!sel){
  sel=document.createElement('select');sel.id='dataTimeframe';sel.className='data-timeframe';sel.dataset.i18nAria='frameLabel';sel.dataset.i18nTitle='frameLabel';
  sel.setAttribute('aria-label',t('frameLabel'));sel.title=t('frameLabel');sel.addEventListener('change',()=>S().openFrame(sel.value));
  chip=document.createElement('span');chip.id='frameNote';chip.className='frame-note mono';
  const no=document.createElement('span');no.className='chart-no';no.setAttribute('aria-hidden','true');
  $('liveSlot').before(...(PANE2?[]:[no]),sel,chip);
  $('languageSelect').addEventListener('change',()=>queueMicrotask(syncFrames));
 }
 const base=S().base(),list=R.frames(base),d=S().derived();
 sel.hidden=!list.length;
 sel.replaceChildren(...[{tf:base?.meta?.timeframe||'',count:1},...list].map(({tf,count})=>{
  const o=new Option(tf,tf);o.disabled=!count;if(!count)o.title=t('frameNone',{tf});return o;}));
 sel.value=S().info().tf;
 chip.hidden=!d;chip.dataset.missing=String(d?.missing||0);
 chip.textContent=d?t('frameFrom',{tf:d.from})+(d.missing?' · '+t('frameMissing',{count:d.missing}):''):'';
 chip.title=d?t('frameTip',{tf:S().info().tf,base:d.from,missing:d.missing,affected:d.affected,dropped:d.dropped}):'';
}

/* ---- active chart (B11): the document that has the keyboard focus -------------------------------------------------------------------------- */
function setActive(n){active=n;if(two()&&!PANE2)html.dataset.active=String(n);else delete html.dataset.active;}
/** Same series in both charts: only chart 1 announces a reversal. */
const muted=()=>PANE2&&!!mine&&series()===hostSeries;

/* ---- host: menu, divider, frame --------------------------------------------------------------------------------------------------------------- */
const stacked=matchMedia('(max-width:900px)');
const vertical=()=>st.layout==='2h'||stacked.matches;       // charts on top of each other: the divider moves up and down
/** Tools and messages belong to one chart: with two charts those of this page move onto chart 1 (chart 2 has its own). */
const home=new Map();
function dock(on){
 const tools=document.querySelector('.chart-tools'),toast=$('importToast');
 for(const node of [tools,toast]){
  if(on===home.has(node))continue;
  if(!on){home.get(node).replaceWith(node);home.delete(node);continue;}
  const mark=document.createComment('');node.before(mark);home.set(node,mark);
  if(node===tools)document.querySelector('.infobar-spacer').before(node);else $('chartBox').append(node);
 }
}
function applyLayout(fresh=false){
 const on=st.layout!=='1',div=$('paneDivider'),box=$('paneFrame');
 if(on)html.dataset.layout=st.layout;else delete html.dataset.layout;
 html.style.setProperty('--pa',st.ratio+'fr');html.style.setProperty('--pb',(100-st.ratio)+'fr');
 div.setAttribute('aria-orientation',vertical()?'horizontal':'vertical');div.setAttribute('aria-valuenow',String(Math.round(st.ratio)));
 if(on&&!frame){
  const p=new URLSearchParams({pane:'2'}),src=st.pane2||(mine&&{id:mine.id,tf:mine.tf});
  if(src){p.set('src',src.id);if(src.tf)p.set('tf',src.tf);}
  if(fresh)p.set('fresh','1');
  p.set('sync',C.SYNC.filter(k=>st.sync[k]).join(','));
  if(query.get('diagnostics')==='1')p.set('diagnostics','1');
  frame=document.createElement('iframe');frame.id='pane2';frame.title=t('paneTitle');frame.dataset.i18nTitle='paneTitle';
  frame.src=location.href.split(/[?#]/)[0]+'?'+p;box.append(frame);
 }else if(!on&&frame){                                       // removing the frame closes its stream and frees its memory
  frame.remove();frame=null;ready=false;peer=null;mark=null;waiting=null;crossSent=crossNext=null;setCover('');note(false);S()?.release();paintMark();
 }
 dock(on);setActive(on?active:1);panelState();window.MSASStudio?.redraw();
}
function setLayout(v){if(!C.LAYOUTS.includes(v)||PANE2||v===st.layout)return;const fresh=st.layout==='1';if(fresh)st.pane2=null;st.layout=v;save();applyLayout(fresh);}   // a new chart 2 starts as a copy of chart 1
function setRatio(r,keep=true){st.ratio=C.clampRatio(r);applyLayout();if(keep)save();}
function setSync(key,on){
 if(!C.SYNC.includes(key)||PANE2||st.sync[key]===!!on)return;
 const was={...st.sync};st.sync[key]=!!on;save();sendConfig();dropped(was);
 if(on&&ready){if(active===2)post('push',{key});else push(key);}
 panelState();
}
const icon=d=>`<svg aria-hidden="true" class="ico" viewBox="0 0 24 24"><rect height="16" rx="2" width="20" x="2" y="4"/><path d="${d}"/></svg>`;
const PICK=[['1','layoutOne',''],['2v','layoutSide','M12 4v16'],['2h','layoutStack','M2 12h20']];
let panel=null;
const el=(tag,props={},...kids)=>{const e=Object.assign(document.createElement(tag),props);e.append(...kids);return e;};
const word=(key,cls='')=>{const e=el('span',{className:cls,textContent:t(key)});e.dataset.i18n=key;return e;};
function buildMenu(){
 const b=$('layoutMenu');b.dataset.i18nTitle=b.dataset.i18nAria='layoutMenu';
 const group=el('div',{className:'lay-pick'});group.setAttribute('role','group');group.dataset.i18nAria='layoutMenu';group.setAttribute('aria-label',t('layoutMenu'));
 for(const [id,key,d] of PICK){
  const x=el('button',{type:'button',className:'tb-icon',innerHTML:icon(d),title:t(key)});x.dataset.layout=id;x.dataset.i18nTitle=x.dataset.i18nAria=key;x.setAttribute('aria-label',t(key));
  x.addEventListener('click',()=>setLayout(id));group.append(x);
 }
 panel=el('div',{id:'layoutPanel',className:'layout-panel',hidden:true},word('layoutTitle','lay-kicker'),group,word('syncTitle','lay-kicker'));
 panel.setAttribute('role','dialog');panel.dataset.i18nAria='layoutMenu';panel.setAttribute('aria-label',t('layoutMenu'));
 for(const k of C.SYNC){
  const name='sync'+k[0].toUpperCase()+k.slice(1),hint=word(name+'Hint','lay-hint');hint.id=name+'Hint';
  const x=el('button',{type:'button',id:name,className:'lay-switch'},el('span',{},word(name,'lay-name'),hint),el('i'));
  x.setAttribute('role','switch');x.dataset.i18nAria=name;x.setAttribute('aria-label',t(name));x.setAttribute('aria-describedby',hint.id);
  x.addEventListener('click',()=>setSync(k,!st.sync[k]));panel.append(x);
 }
 const status=el('p',{id:'syncStatus',className:'lay-status'});status.setAttribute('role','status');panel.append(status);
 document.body.append(panel);
 b.addEventListener('click',()=>panel.hidden?openMenu():closeMenu());
 document.addEventListener('pointerdown',ev=>{if(!panel.hidden&&!own(ev.target))closeMenu(false);},true);
 window.addEventListener('keydown',ev=>{if(ev.key==='Escape'&&!panel.hidden){ev.preventDefault();ev.stopPropagation();closeMenu();}},true);
 window.addEventListener('resize',()=>{if(!panel.hidden)place();});
 $('languageSelect').addEventListener('change',()=>queueMicrotask(()=>{panelState();sendConfig();}));
}
const own=n=>!!n?.closest?.('#layoutMenu,#layoutPanel,#paneDivider');
function place(){
 const r=$('layoutMenu').getBoundingClientRect(),w=panel.offsetWidth;
 panel.style.left=Math.max(8,Math.min(innerWidth-w-8,r.right-w))+'px';panel.style.top=r.bottom+6+'px';panel.style.maxHeight=Math.max(160,innerHeight-r.bottom-14)+'px';
}
function openMenu(){panel.hidden=false;$('layoutMenu').setAttribute('aria-expanded','true');panelState();place();panel.querySelector('[aria-pressed=true]').focus();}
function closeMenu(focus=true){
 if(!panel||panel.hidden)return;
 panel.hidden=true;$('layoutMenu').setAttribute('aria-expanded','false');
 if(!focus)return;
 if(active===2&&frame)frame.contentWindow.focus();else $('layoutMenu').focus();      // the keyboard goes back to the active chart
}
function panelState(){
 if(!panel)return;
 const on=st.layout!=='1';
 for(const b of panel.querySelectorAll('[data-layout]'))b.setAttribute('aria-pressed',String(b.dataset.layout===st.layout));
 for(const k of C.SYNC){const b=$('sync'+k[0].toUpperCase()+k.slice(1));b.setAttribute('aria-checked',String(st.sync[k]));b.disabled=!on;}
 const how=on&&mine&&peer&&(st.sync.crosshair||st.sync.range)?C.clocks(mine,peer):'';
 const text=!on?t('syncNeedsTwo'):how===null?t('clockMixed'):how==='clock'?t('clockFile'):how==='absolute'&&zoneOf(mine)!==zoneOf(peer)?t('clockZones',{a:zoneOf(mine),b:zoneOf(peer)}):'';
 const s=$('syncStatus');if(s.textContent!==text)s.textContent=text;s.dataset.clock=how===null?'mixed':how||'';
}
const zoneOf=x=>String(x.zone||'').replace(/^UTC\+00:00$/,'UTC');
function buildDivider(){
 const d=$('paneDivider'),label=()=>t('paneDivider');d.dataset.i18nAria=d.dataset.i18nTitle='paneDivider';d.setAttribute('aria-label',label());d.title=label();
 let drag=null,next=0,raf=0;
 const box=()=>{const a=document.querySelector('.chart-panel').getBoundingClientRect(),b=$('paneFrame').getBoundingClientRect();return vertical()?{start:a.top,size:a.height+b.height}:{start:a.left,size:a.width+b.width};};
 const end=()=>{if(!drag)return;drag=null;if(raf){cancelAnimationFrame(raf);raf=0;st.ratio=next;applyLayout();}document.body.classList.remove('pane-resizing');save();};
 d.addEventListener('pointerdown',ev=>{
  if(ev.pointerType==='mouse'&&ev.button!==0)return;
  const b=box(),at=vertical()?ev.clientY:ev.clientX;drag={...b,grab:at-(b.start+b.size*st.ratio/100)};
  document.body.classList.add('pane-resizing');try{d.setPointerCapture(ev.pointerId);}catch(_){}     // and the frame ignores the pointer meanwhile (CSS)
 });
 d.addEventListener('pointermove',ev=>{
  if(!drag)return;if(ev.pointerType==='mouse'&&!ev.buttons)return end();
  next=C.clampRatio(((vertical()?ev.clientY:ev.clientX)-drag.grab-drag.start)/drag.size*100);
  if(!raf)raf=requestAnimationFrame(()=>{raf=0;setRatio(next,false);});
 });
 for(const type of ['pointerup','pointercancel','lostpointercapture'])d.addEventListener(type,end);
 d.addEventListener('dblclick',()=>setRatio(50));
 d.addEventListener('keydown',ev=>{
  ev.stopPropagation();                                      // chart shortcuts never fire from here
  const k=vertical()?{ArrowUp:-1,ArrowDown:1}:{ArrowLeft:-1,ArrowRight:1};
  if(k[ev.key]){ev.preventDefault();setRatio(st.ratio+k[ev.key]*(ev.shiftKey?10:2));}
  else if(ev.key==='Home'||ev.key==='End'){ev.preventDefault();setRatio(ev.key==='Home'?C.MIN_RATIO:C.MAX_RATIO);}
 });
}
function startHost(){
 buildMenu();buildDivider();applyLayout();
 stacked.addEventListener('change',()=>applyLayout());
 for(const type of ['pointerdown','focusin'])document.addEventListener(type,ev=>{if(two()&&!own(ev.target)&&ev.target!==frame)setActive(1);},true);
 window.addEventListener('blur',()=>{if(frame&&document.activeElement===frame)setActive(2);});
 window.MSASSettings?.onChange(sendConfig);window.MSASSettings?.structure?.onChange(sendConfig);
 window.MSASSessions?.onChange(sendConfig);window.MSASMarketTime?.onChange(sendConfig);
}
function startPane(){
 $('layoutMenu').remove();$('chartBox').append($('importToast'));
 for(const type of ['pointerdown','focusin'])document.addEventListener(type,()=>post('active'),true);
 window.addEventListener('focus',()=>post('active'));
 post('hello');
}
/** What this chart opens first: chart 2 from its address, chart 1 from the saved two-chart layout; null = the normal start. */
async function boot(){
 if(!PANE2)return wanted=st.layout==='1'?null:st.pane1;
 if(window.MSASOfflineAPI)await Promise.race([firstList,new Promise(r=>setTimeout(r,3000))]);      // offline imports come from chart 1
 return wanted=C.parseState(JSON.stringify({pane2:{id:query.get('src'),tf:query.get('tf')}})).pane2;
}
window.MSASLayout={boot,loaded,drawn,hovered,muted,holds,setLayout,setRatio,setSync,
 state:()=>({layout:st.layout,ratio:st.ratio,sync:{...st.sync},active}),stats:()=>structuredClone(stats)};
document.addEventListener('DOMContentLoaded',()=>{watchPointer();(PANE2?startPane:startHost)();});
})();
