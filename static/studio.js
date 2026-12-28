(function(){
'use strict';
const E=window.MarketStructureEngine;
const ADV=window.AdvancedStructureEngine;
const I=window.MSASI18N;
const THEME=window.MSASChartTheme;
const PROJ=window.MsasReversalProjection;   // ONE active Major reversal (feedback LOG-01): static/reversal_projection.js
const FVGP=window.MsasFvgProjection;        // FVG display eligibility (Feedback 2 slide 5): static/fvg_projection.js
const MT=window.MSASMarketTime;               // New York clock (Feedback 5 F4a): static/market_time.js. Display only: candles keep their source time
const LBL=window.MsasChartLabels;           // badge stacking on the price axis (feedback UI-05 / T29): static/chart_labels.js
if(!I||!THEME||!PROJ||!FVGP||!LBL||!MT)throw Error('Missing MSAS UI localization, chart theme, reversal/FVG projection, label or market time module.');
const $=id=>document.getElementById(id);
// Data is imported using the local MSAS API; offline standalone installs a same-origin browser adapter.
let datasetId='btcusd-sample', datasetDetails=null, fileWaiting=null;
// toLocaleString looks the locale up on every call; one kept formatter gives the same text about 50 times faster.
const fixedFormat=(min,max)=>{const f=new Intl.NumberFormat('en-US',{minimumFractionDigits:min,maximumFractionDigits:max});return n=>f.format(Number(n));};
const volumeText=fixedFormat(2,2),pivotPrice=fixedFormat(2,8);
// Write a text only when it changed: an unchanged element costs no style, layout or screen-reader work.
const putText=(id,text)=>{const el=$(id);if(el.textContent!==text)el.textContent=text;};
// Every time on the page goes through the clock of the dataset: New York time, or the date of a daily candle, or the written clock when the zone is unknown.
let clockKept=null;
function clock(){
 const chosen=MT.zoneOf(baseId());
 if(clockKept?.of!==datasetDetails||clockKept.chosen!==chosen){
  const c=MT.clock(datasetDetails?.meta,datasetDetails?.candles?.[0]?.time,chosen),meta=datasetDetails?.meta;
  clockKept={of:datasetDetails,chosen,c,meta:meta&&c.known&&c.zone!=='file'?{...meta,timezone:c.zone}:meta};
 }
 return clockKept.c;
}
const time=t=>clock().time(t),stamp=t=>clock().stamp(t);   // short label (HH:MM, or MM-DD for a daily candle) / full
const escaped=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const PALETTE={up:THEME.candles.up.body,down:THEME.candles.down.body,line:'#285ba6',mother:'#9e7134',raw:'#475d70'};
let lang='en';
const PANE2=document.documentElement.dataset.pane==='2';   // chart 2 of the two-chart layout (static/layout.js): never writes the page's own preferences
try{if(localStorage.getItem('msas-ui-language')==='vi')lang='vi';}catch(_){}
const t=(key,params={})=>I.text(key,lang,params);
// Kept per event object: the engine never changes an event, and a correction or a new policy makes new objects.
let eventTexts=new WeakMap();
const eventText=(ev,opts)=>{let m=eventTexts.get(ev);if(!m)eventTexts.set(ev,m={});
 return m[lang+(opts?.primary?':primary':'')]||=I.eventText(ev,lang,{timeOf:stampOf,...opts});};   // opts.primary: no raw-FVG sentence (only projected-eligible FVG may appear on primary surfaces)
const eventLabel=kind=>I.eventLabel(kind,lang);
function refreshStaticLocale(){
 document.documentElement.lang=lang;
 for(const el of document.querySelectorAll('[data-i18n]'))el.textContent=t(el.dataset.i18n);
 for(const el of document.querySelectorAll('[data-i18n-title]'))el.title=t(el.dataset.i18nTitle);
 for(const el of document.querySelectorAll('[data-i18n-aria]'))el.setAttribute('aria-label',t(el.dataset.i18nAria));
 $('languageSelect').value=lang;
 $('chartBox').dataset.dropHint=t('dragHint');
 if(datasetDetails)$('canvasTimeframe').textContent=inferFrame()+' / '+t('closed');
 $('playText').textContent=t(playing?'pause':'play');
 $('play').setAttribute('aria-label',t(playing?'pause':'play'));
 if(datasetDetails){updateTop();updateFeed(false);}
 if(hover!==null)$('tooltip').classList.add('hidden');
 P.relabel?.();
 schedule();
}
function setLanguage(value){
 if(value!=='en'&&value!=='vi')return;
 lang=value;if(!PANE2)try{localStorage.setItem('msas-ui-language',value);}catch(_){}
 refreshStaticLocale();
 const select=$('datasetSelect');for(const option of select.options){
  option.textContent=option.dataset.rawName?.replace(/\(mẫu\)/i,lang==='en'?'(sample)':'(mẫu)')||option.textContent;
 }
}
// Notifications intentionally show only material structural decisions and
// user-defined confirmation signals. Raw local pivots and Inside Bars remain
// available on the chart/JSON audit; they do not flood the event feed.
const IMPORTANT_KINDS=new Set(['major_reversal','major_continuation','major_established']);
const PRIORITY={major_reversal:100,mss_weak:90,cisd:80,major_updated:65,
  major_continuation:55,internal_reversal:48,internal_confirmed:42,
  major_established:35,internal_established:0};
const PLAY_ICON='<path d="m8 5 11 7-11 7z"/>';
const PAUSE_ICON='<rect x="6.5" y="5" width="3.5" height="14" rx="1"/><rect x="14" y="5" width="3.5" height="14" rx="1"/>';
const reduced=window.matchMedia&&window.matchMedia('(prefers-reduced-motion:reduce)').matches;
let candles=[],analysis=null,current=0,playing=false,source='',speed=1,acc=0,lastFrame=0,request=null;
let cache=new Map(),hover=null,geo=null,transition=null,fvgDrawn=[];
let ann=null,lastBadges=null;     // what the last frame drew for the active reversal / the badge stack (diagnostics + tests)
// Display preferences live in static/settings.js (localStorage msas.prefs.v1). They only change drawing.
// Fallback keeps the page working if settings.js is not shipped (e.g. an older staged payload).
const P=window.MSASSettings||(()=>{const l={mhml:true,internal:true,fvg:true,fvgZones:false,inside:true,raw:false,reversal:true,volume:false,priceLabels:true,drawTools:true,advancedPanels:true},cbs=[];
 return {layers:l,onChange:f=>cbs.push(f),set(k,v){l[k]=!!v;cbs.forEach(f=>f());},relabel(){},setLiveStatus(){}};})();
// Feedback 3: the MSS pullback filter (delta) is the one setting that changes the CALCULATION. undefined = the engine default (20 / 40 %).
const structPolicy=()=>P.structure?P.structure.policy():undefined;
const layers=P.layers;
// Fixed-candle replay viewport. Mouse wheel zooms, drag pans; a click moves nothing.
let zoomF=40,visibleBars=40,viewRight=null,ahead=0,gesture=null;   // ahead: empty future slots right of the newest candle (Feedback 4, C5)
// Price viewport (UI-03): null = automatic scale (rangeFor); {min,max} = manual price range, kept inside one data context.
let yManual=null,yContext='';
const pointers=new Map();
let feedSignature='',sourceMetaLine='';
// Live mode: `candles` holds CLOSED candles only (engine input). The forming
// candle lives in `livePartial` and is drawn like any other; it is never analysed.
let liveMode=false,livePartial=null,revisions=0;   // revisions: corrected candles so far (a candle was replaced in place)
const ease=x=>1-Math.pow(1-Math.max(0,Math.min(1,x)),3);
const lerp=(a,b,t)=>a+(b-a)*t;
function severity(ev){
 if(ev.kind==='swing'&&ev.severity==='error')return '#f87988';
 if(ev.kind==='swing'&&ev.severity==='neutral')return '#9cabb8';
 if(ev.kind==='major_reversal')return ev.data?.direction==='up'?'#55e4be':'#fa7989';
 if(ev.kind==='mss_weak'||ev.kind==='mss_pending')return '#ecc17f';
 if(ev.kind==='mss_cancelled')return '#9cabb8';
 if(ev.kind==='cisd')return '#9bb6ff';
 if(ev.kind.startsWith('major_'))return '#80b7ff';
 if(ev.kind.startsWith('internal_'))return '#e8bc82';
 if(ev.kind==='trend')return ev.data?.direction==='down'?'#f87988':ev.data?.direction==='up'?'#46e2bd':'#a7b4d6';
 if(ev.kind==='inside'||ev.kind==='replace'||ev.kind==='breakout')return '#edc185';
 if(ev.kind==='pair'||ev.kind==='classification')return '#55dfc3';
 if(ev.kind==='swing')return '#95b5ff';
 return '#95afc0';
}
function materialEvents(){
 return analysis?.advanced?.events.filter(ev=>IMPORTANT_KINDS.has(ev.kind))||[];
}
function currentEventList(){
 return analysis.advanced.events.filter(ev=>ev.at===current&&IMPORTANT_KINDS.has(ev.kind))
   .sort((a,b)=>(PRIORITY[b.kind]||0)-(PRIORITY[a.kind]||0));
}
// Keep the mutable head separate from immutable historical prefix analyses.
let stream=null,headAnalysis=null,replay=null;
const diagnostics=new URLSearchParams(location.search).get('diagnostics')==='1';
const trace=[];
// Diagnostics only: per-frame draw cost and input-to-draw latency (event timestamp -> end of the frame that drew it).
const perf=[];let inputTs=0;
const noteInput=evt=>{if(diagnostics&&!inputTs)inputTs=evt.timeStamp;};
function rebuildHead(){
 stream=null;headAnalysis=null;replay=null;
 if(!liveMode)return;
 stream=ADV.createStream(structPolicy());
 for(const candle of candles)stream.append(candle);
 headAnalysis=stream.current();
}
// A running candle is taken only when it is whole and newer than the newest closed one, and never older than the one on screen: a late packet moves nothing
// back. The same open time again is an update. Instants are compared, not texts.
const instant=c=>RS.parseTime(c.time)?.ms??NaN;
const runs=(c,shown)=>instant(c)>instant(candles.at(-1))&&!(shown&&instant(c)<instant(shown))&&['open','high','low','close'].every(k=>Number.isFinite(c[k]));
// From here to setError the desktop build puts its own bridge to the native engine (scripts/build_desktop_windows.py): nothing else may be defined here.
function getAnalysis(i){
 if(headAnalysis&&i===candles.length-1)return headAnalysis;
 if(cache.has(i))return cache.get(i);
 if(!replay){replay=createReplay(ADV.createStream(structPolicy()));warmReplay(replay);}
 while(replay.size()<=i)replay.append(candles[replay.size()]);
 const result=replay.view(i);
 cache.set(i,result);if(cache.size>8)cache.delete(cache.keys().next().value);
 return result;
}
// Replay at any index from ONE causal pass (Feedback 4, D1). The engine's stream only appends to its lists, except for four fields it completes
// later: `last` / `brokenAt` / `breakDirection` of the newest zone and `structStatus` / `supersededAt` of the newest accepted pivot. So each index
// records its small state and the list lengths, and view(i) cuts the lists back to that candle. A view equals E.analyzePrefix +
// ADV.analyzeAdvancedPrefix at i, and a later append never changes it (tests/test_fb4_replay_parity.js compares every field).
function createReplay(source){
 const marks=[];let head=null;
 return {size:()=>marks.length,
  append(candle){
   head=source.append(candle);
   const a=head.advanced,s=a._state;
   marks.push({base:{...head,summary:{...head.summary}},adv:{...a,external:{...a.external},internal:{...a.internal}},
    state:{...s,mss:{...s.mss},cisd:{...s.cisd}},events:head.events.length,accepted:head.accepted.length,
    advEvents:a.events.length,roles:a.roleChanges.length,fvgs:a.fvgs.length,cisd:s.cisd.emitted.length});
  },
  view(i){
   const m=marks[i],a=head.advanced,copies=new Map(),newest=head.accepted[m.accepted-1];
   const pivot=p=>{
    if(p!==newest&&!(p.supersededAt>i))return p;
    if(!copies.has(p))copies.set(p,p.supersededAt>i?{...p,structStatus:'confirmed',supersededAt:null}:{...p});
    return copies.get(p);
   };
   const accepted=head.accepted.slice(0,m.accepted).map(pivot),path=accepted.filter(p=>p.supersededAt===null);
   const zones=head.zones.filter(z=>z.first<=i),z=zones.at(-1);
   if(z&&!(z.brokenAt!==null&&z.brokenAt<=i))zones[zones.length-1]={...z,last:Math.min(z.last,i),brokenAt:null,breakDirection:null};
   const {external,internal}=m.adv,events=a.events.slice(0,m.advEvents),roleChanges=a.roleChanges.slice(0,m.roles),fvgs=a.fvgs.slice(0,m.fvgs);
   // The page itself never reads _state, candles and insideByIndex of a view: they are built when asked for, from lists that only grow.
   const state=()=>({...m.state,external,internal,events,roleChanges,fvgs,closed:a._state.closed.slice(0,i+1),
    history:path.map(p=>({id:p.id,index:p.index,type:p.type,price:p.price,structConfirmedAt:p.structConfirmedAt})),
    cisd:{...m.state.cisd,emitted:a._state.cisd.emitted.slice(0,m.cisd)}});
   return {...m.base,get candles(){return head.candles.slice(0,i+1);},zones,get insideByIndex(){return head.insideByIndex.slice(0,i+1);},
    swings:head.swings.filter(p=>p.confirmedAt<=i).map(pivot),path,confirmed:path,accepted,events:head.events.slice(0,m.events),
    advanced:{...m.adv,external,internal,events,roleChanges,fvgs,get _state(){return state();}}};
  }};
}
// Finish the pass in idle time, so the first far seek does not pay for it. Stops when the series or the policy changed.
function warmReplay(own){
 const idle=window.requestIdleCallback||(f=>setTimeout(()=>{const end=performance.now()+8;f({timeRemaining:()=>end-performance.now()});},30));   // Safari: slices of 8 ms
 idle(left=>{
  if(replay!==own)return;
  while(own.size()<candles.length&&left.timeRemaining()>1)own.append(candles[own.size()]);
  if(own.size()<candles.length)warmReplay(own);
 });
}
function setError(message){$('errorbox').textContent=message||'';$('errorbox').classList.toggle('show',!!message);}
function inferFrame(){return datasetDetails?.meta?.timeframe||'OHLC';}
// The visible window: a constant number of slots (fixed candle width per zoom level), right edge = the newest
// revealed candle unless the user panned (viewRight). One definition shared by draw() and the price scale.
function viewSpan(index){
 const count=Math.max(1,visibleBars);
 const rightIndex=Math.min(index,viewRight===null?index:viewRight);
 // Following the newest closed candle in live mode: keep one slot for the forming candle.
 const ghost=liveMode&&!!livePartial&&index===candles.length-1&&rightIndex===index;
 return {count,rightIndex,ghost,first:Math.max(0,rightIndex-count+1+Math.max(ghost?1:0,index===current&&rightIndex===index?ahead:0))};
}
// The right edge in slots. The user moves it past the cursor ONLY when the cursor is on the newest candle (a replay never hints at what follows);
// `synced`: the empty time the other chart shows, after any cursor. Nothing is ever drawn there, and some candles always stay in view.
const rightEdge=()=>viewRight===null?current+ahead:viewRight;
const reach=()=>Math.max(0,visibleBars-Math.min(5,candles.length));
function setEdge(right,synced=false){
 right=Math.max(Math.min(visibleBars-1,current),right);
 viewRight=right<current?right:null;
 ahead=right>current?Math.min(reach(),right-current,synced||current===candles.length-1?Infinity:ahead):0;
 if(current-visibleBars+1+ahead<=0)ahead=0;                          // a short series: that side of the window is empty anyway
}
// Price scale: the visible candles, and at least the 80 candles before the right edge (the long-standing scale),
// so panning or zooming out never leaves candles outside the plot.
function rangeFor(index){
 const sp=viewSpan(index),from=Math.max(0,Math.min(sp.first,sp.rightIndex-79));
 let lo=Infinity,hi=-Infinity;
 for(let i=from;i<=sp.rightIndex;i++){lo=Math.min(lo,candles[i].low);hi=Math.max(hi,candles[i].high);}
 if(sp.ghost){lo=Math.min(lo,livePartial.low);hi=Math.max(hi,livePartial.high);}
 const s=hi>lo?hi-lo:Math.abs(hi)*.001||1;return {min:lo-s*.14,max:hi+s*.14};   // the span of the prices themselves: a pair quoted at 0.00001 fills the plot too
}
function scaleAt(now){if(yManual)return yManual;if(!transition)return rangeFor(current);const f=reduced?1:ease((now-transition.started)/transition.duration);return {min:lerp(transition.from.min,transition.to.min,f),max:lerp(transition.from.max,transition.to.max,f)};}
// `dirty`: something on the canvas changed. While a replay waits for its next candle only the scan line moves, and that is an element.
let dirty=true,playShown='';
function frame(){if(request===null)request=requestAnimationFrame(tick);}
function schedule(){dirty=true;frame();}
function setPlaying(value){
 playing=!!value;lastFrame=0;acc=0;if(playing)schedule();else paintScan();
 if(playShown===lang+playing)return;
 playShown=lang+playing;$('play').classList.toggle('running',playing);$('playText').textContent=t(playing?'pause':'play');$('playIcon').innerHTML=playing?PAUSE_ICON:PLAY_ICON;$('play').setAttribute('aria-label',t(playing?'pause':'play'));$('livePulse').classList.toggle('running',playing);
}
function stop(){setPlaying(false);}
function stepTo(index,{animate=true,flash=false,next=false,keepPointer=false}={}){   // next: one step on, by the user or by playback; keepPointer: not the user's own step
 if(!candles.length)return;
 if(early!==null){if(index<current)return;if(next)index=current;early=null;}   // out of `early`: nothing lies before it, and one step on shows the first closed candle
 index=Math.max(0,Math.min(candles.length-1,Math.round(index)));held=false;if(index<candles.length-1)ahead=0;
 const changed=index!==current;
 const now=performance.now();
 const oldScale=scaleAt(now);
 const oldConfirmed=animate?new Set(analysis?.confirmed.map(p=>p.id)||[]):null;
 const previous=current;
 current=index;analysis=getAnalysis(current);
 if(!keepPointer)leaveChart();
 const per=1200/speed;
 const d=animate&&!reduced?Math.min(480,Math.max(68,per*.52)):0;
 transition=changed&&d>0?{
  started:now,duration:d,from:oldScale,to:rangeFor(current),
  added:new Set(analysis.confirmed.filter(p=>!oldConfirmed.has(p.id)).map(p=>p.id)),
  newest:current,previous,flash
 }:null;
 $('scrubber').value=String(current);
 $('scrubber').style.setProperty('--pct',((candles.length>1?current/(candles.length-1):1)*100)+'%');
 updateTop();updateFeed(changed&&flash);
 schedule();
}
function structureDirection(trend,phase){
 let label=t(trend==='up'?'metaUp':trend==='down'?'metaDown':'metaUnknown');
 // `awaiting_major_*` only means the NEW MH/ML are not known yet; the direction itself was confirmed by the Close that broke the
 // old level (LOG-02), so it is never labelled pending. Only an unconfirmed Internal direction keeps the wording.
 if(phase==='pending_confirmation')label+=' · '+t('metaPending');
 return label;
}
function pivotValue(p){return p?pivotPrice(p.price):t('notConfirmed');}
function pivotWithTime(p){
 if(!p)return t('notConfirmed');
 const raw=candles[p.index]?.time;
 return pivotPrice(p.price)+(raw?' · '+(stamp(raw)+' '+clock().abbr(raw)).trim():'');
}
const stampOf=i=>candles[i]?stamp(candles[i].time):'#'+i;
// Feedback 3: the delta of the CURRENT Major pair (external.pullback) and the pending MSS (mss.pending), both from the analysis at the cursor.
// Pending is a status only: it never reaches the reversal slot, the banner, the primary notification or the chart's MSS line.
let pullbackShown=null;
function renderPullback(pb){
 if(pullbackShown&&pullbackShown.pb===pb&&pullbackShown.lang===lang)return;
 pullbackShown={pb,lang};
 const el=$('feedPullback'),line=pb?I.pullbackText(pb,lang,{timeOf:stampOf}):'';
 el.hidden=!line;el.textContent=line;el.title=pb?I.pullbackTip(pb,lang):'';el.dataset.verdict=line?pb.verdict:'';
}
function renderPullbackAndPending(a){
 renderPullback(a.external.pullback);
 const p=a.mss&&a.mss.pending,box=$('mssPending'),chip=$('mssPendingChip');
 box.hidden=chip.hidden=!p;
 if(!p){if(chip.textContent){box.dataset.direction=chip.dataset.direction='';$('mssPendingText').textContent=$('mssPendingDetail').textContent=chip.textContent='';}return;}
 const down=p.direction==='down',level=I.num(p.edge);
 box.dataset.direction=chip.dataset.direction=p.direction;
 $('mssPendingText').textContent=t(down?'pendingBelow':'pendingAbove',{level});
 $('mssPendingDetail').textContent=t('pendingDetail',{which:t(down?'pendingLow':'pendingHigh'),major:I.num(p.majorLevel),main:t(a.external.trend==='up'?'metaUp':'metaDown'),level});
 chip.textContent=t('pendingChip',{arrow:revArrow(p.direction),level});chip.title=$('mssPendingText').textContent;
}
function updateStructureSnapshot(){
 const a=analysis?.advanced;if(!a)return;
 const e=a.external,n=a.internal;
 renderPullbackAndPending(a);
 for(const [name,obj,phase] of [['major',e,e.phase],['internal',n,n.phase]]){
  const strip=$(name+'Strip');strip.dataset.trend=obj.trend;
  putText(name+'Direction',structureDirection(obj.trend,phase));
  const feed=name==='major'?'feedMajorTrend':'feedInternalTrend';
  putText(feed,structureDirection(obj.trend,phase));
  $(feed).dataset.trend=obj.trend;
 }
 putText('majorHighValue',pivotValue(e.majorHigh));
 putText('majorLowValue',pivotValue(e.majorLow));
 putText('internalHighValue',pivotValue(n.internalHigh));
 putText('internalLowValue',pivotValue(n.internalLow));
 putText('feedMajorHigh',pivotWithTime(e.majorHigh));
 putText('feedMajorLow',pivotWithTime(e.majorLow));
 putText('feedInternalHigh',pivotWithTime(n.internalHigh));
 putText('feedInternalLow',pivotWithTime(n.internalLow));
}
// The O/H/L/C readout: the candle under the pointer, else the cursor candle. With the crosshair it is all a pointer move updates.
function updateInspected(){
 const inspected=candleOf(pointer?hover:synced)||candles[current];
 for(const [id,k] of [['openVal','open'],['highVal','high'],['lowVal','low'],['closeVal','close']])putText(id,dataPrice(inspected[k]));
}
function updateTop(){
 const replay=current<candles.length-1;
 const provider=datasetDetails.meta?.provider||'';
 putText('modeBadge',liveMode?[(provider==='simulated'?'SIMULATED FEED':provider),replay?t('replay'):(window.MSASSettings?.liveLabel?.()||t('live_'+(window.MSASLive?.status().status||'offline')))].join(' · '):'OFFLINE REPLAY');
 window.MSASLive?.view(liveMode&&replay);
 const c=candles[current],delta=c.close-c.open,pct=c.open?delta/c.open*100:0;
 putText('lastClose',dataPrice(c.close));putText('lastDelta',(pct>=0?'+':'')+pct.toFixed(2)+'%');$('lastDelta').classList.toggle('negative',pct<0);
 updateInspected();
 const sourceLine=t('metaCandles',{count:candles.length.toLocaleString('en-US')})+' · '+inferFrame()+' · '+(clock().known?'New York · '+MT.abbr(clock().instant(c.time)):t('zoneUnknown'))+(datasetDetails?.meta?.gaps?' · '+t('metaGap',{count:datasetDetails.meta.gaps}):'');
 putText('dataDetails',sourceLine);
 updateStructureSnapshot();
 putText('progressCount',(current+1)+' / '+candles.length);
 syncShell();
 putText('timeLabel',time(c.time));putText('feedTime',stamp(c.time));
}
// ---- the ONE active Major reversal (MSS S+ / CISD B), derived by MsasReversalProjection from the visible closed events -------------------
// Never a second source of truth: the projection only SELECTS from the append-only event list the engines already emit. The chart line, the
// banner, the rail card and the primary notification all read this one result, so rewind / replay / live / reconnect cannot disagree.
const REV_COLOR={up:'#047760',down:'#b73c52'};            // green / red role colours of the design; kind is carried by the word + arrow, not by colour alone
const revWord=label=>label==='S+'?'MSS':'CISD';
const revArrow=d=>d==='up'?'↑':'↓';
function scopeOf(){const m=datasetDetails?.meta||{};return {symbol:m.symbol||'',timeframe:m.timeframe||'',dataset:datasetId,venue:m.provider||'',lineage:m.series_key||m.lineage_id||''};}
let projMemo=null;
function reversalProjection(){
 if(!analysis?.advanced)return null;
 const evs=analysis.advanced.events,scope=PROJ.scopeKey(scopeOf());
 if(projMemo&&projMemo.evs===evs&&projMemo.len===evs.length&&projMemo.current===current&&projMemo.scope===scope)return projMemo.proj;
 const proj=PROJ.selectActiveReversal(evs,current+1,{scope:scopeOf(),candles});
 projMemo={evs,len:evs.length,current,scope,proj};return proj;
}
// Text of the on-chart badge / banner: 'MSS ↓ 45,205.00' (+ ' · FVG+' when the FVG layer is on and the event carries one).
function reversalText(a,{withPrice=true,fvg=true}={}){
 const f=fvg&&layers.fvg?currentFvg(a):null;
 return revWord(a.label)+' '+revArrow(a.direction)+(withPrice&&layers.priceLabels&&a.level!==null?' '+pivotPrice(a.level):'')+(f?' · FVG+':'');
}
// ---- FVG: ONE display projection (MsasFvgProjection) over the raw ledger; chart zones, the S+ badge, the panel and the in-app notice all read it.
// Raw `advanced.fvgs` stays the audit truth. Viewport / zoom / pan / layer toggles are applied AFTER eligibility and never change it.
let fvgMemo=null;
function fvgProjection(){
 const adv=analysis?.advanced;if(!adv)return null;
 const scope=PROJ.scopeKey(scopeOf());
 if(fvgMemo&&fvgMemo.adv===adv&&fvgMemo.len===adv.fvgs.length&&fvgMemo.current===current&&fvgMemo.scope===scope&&fvgMemo.rc===adv.roleChanges.length)return fvgMemo.proj;
 const proj=FVGP.projectVisibleFvgs({fvgs:adv.fvgs,candles,external:adv.external,cursor:current,roleChanges:adv.roleChanges,scopeKey:scope});
 fvgMemo={adv,len:adv.fvgs.length,current,scope,rc:adv.roleChanges.length,proj};return proj;
}
// The FVG that supports the ACTIVE S+ (raw `data.fvg`, REV2 strength support) is shown only if that exact zone is projected-eligible.
function currentFvg(a){
 const act=reversalProjection()?.active;if(!act||act.at!==a.at)return null;
 const raw=analysis.advanced.events.find(e=>e.id===act.id)?.data?.fvg;if(!raw)return null;
 return fvgProjection()?.visible.find(z=>z.at===raw.at&&z.direction===raw.direction)||null;
}
function fvgFacts(z){
 const m=z.metrics,pct=x=>x===null||x===undefined?'n/a':(x*100).toFixed(2),pol=fvgProjection().policy,dir=z.direction==='up';
 return {dir:revArrow(z.direction),gap:pivotPrice(m.gap),gapRange2:pct(m.gapRange2),min:pct(pol.minGapRange2).replace(/\.00$/,''),body2:pivotPrice(m.body2),body3:pivotPrice(m.body3),
  body3Ratio:pct(m.body3Ratio),minBody:pct(pol.minBodyRatio3).replace(/\.00$/,''),upper:pct(m.upperWick3Ratio),lower:pct(m.lowerWick3Ratio),leg:dir?'ML → MH':'MH → ML',time:time(candles[z.at].time)};
}
const fvgExplain=z=>t('fvgExplain',fvgFacts(z));
// ---- Event Rail: the Major event stream -------------------------------------------------------------------------------------------------
// One pinned card (the ACTIVE reversal, the same event the chart draws), the earlier slot occupants tagged "superseded on chart", the
// Major continuation / established steps, then a collapsed append-only audit with EVERY event (weak C and internal ones included).
// Every row is derived from the closed-candle event list at the cursor, so a rewind or a reconnect rebuilds the identical view.
const AUDIT_CAP=400;
let notifyState={},notifyLast=null,notifyCount=0,auditKey='';
function railEvents(proj){
 const evs=analysis.advanced.events,sup=new Set(proj?proj.superseded:[]),act=proj?.active?.id;
 return evs.filter(ev=>ev.at<=current&&ev.id!==act&&(sup.has(ev.id)||ev.kind==='major_continuation'||ev.kind==='major_established'))
   .sort((a,b)=>b.at-a.at||(PRIORITY[b.kind]||0)-(PRIORITY[a.kind]||0)||(b.id<a.id?-1:1));
}
function announce(ev){
 const d=ev.data.direction,txt=t('announceReversal',{word:revWord('S+')   /* only a qualified S+ is ever announced */,dir:revArrow(d)+' '+t(d==='up'?'metaUp':'metaDown'),time:time(candles[ev.at].time)});
notifyCount++;
 return txt;
}
let fvgNotifyState={},fvgNoticeCount=0;
// Both notices need a +1 step inside the same scope: opening a chart, seeking, rewinding, switching context or reconnecting never announces.
function notifyReversal(proj){
 const scope=proj?.scopeKey??'',stepped=notifyLast!==null&&notifyLast.scope===scope&&current===notifyLast.cur+1;
 const res=PROJ.primaryNotification(proj,notifyState);notifyState=res.state;
 const fv=fvgProjection(),fr=fv?FVGP.newlyEligible(fv,fvgNotifyState):{fresh:[],state:fvgNotifyState};fvgNotifyState=fr.state;
 const parts=[];
 if(res.notify&&stepped&&layers.reversal)parts.push(announce(res.event));
 if(fr.fresh.length&&stepped&&(layers.fvg||layers.fvgZones)){
  parts.push(fvgExplain(fr.fresh[0])+(fr.fresh.length>1?' '+t('fvgMore',{count:fr.fresh.length-1}):''));fvgNoticeCount++;
 }
 if(parts.length&&!window.MSASLayout?.muted())$('railLive').textContent=parts.join(' · ');
 notifyLast={scope,cur:current};
}
function renderFvgPanel(){
 const fv=fvgProjection(),sec=$('fvgSection');if(!fv||!sec)return;
 sec.dataset.count=String(fv.visible.length);$('fvgCount').textContent=String(fv.visible.length);
 const hidden=Object.entries(fv.counts).filter(([k])=>!['raw','visible','hidden'].includes(k)).map(([k,n])=>t('fvgReason_'+k)+' '+n).join(' · ');
 const key=[fv.visible.map(z=>z.id).join(','),fv.counts.raw,hidden,lang,current].join('|');
 if(!sec.open||key===sec.dataset.key)return;sec.dataset.key=key;
 $('fvgList').innerHTML='<p class="audit-cap">'+escaped(t('fvgSummary',{raw:fv.counts.raw,shown:fv.counts.visible,hidden:fv.counts.hidden})+(hidden?' ('+hidden+')':''))+'</p>'+
  (fv.visible.length?fv.visible.slice().reverse().map(z=>'<button type="button" class="audit-row" data-candle="'+z.at+'" data-kind="fvg" data-fvg="'+escaped(z.id)+'" title="'+escaped(t('jumpTo',{time:time(candles[z.at].time)}))+'"><time class="mono">'+escaped(time(candles[z.at].time))+'</time><span class="ak">FVG+ '+revArrow(z.direction)+' · '+escaped(t('fvgKnown',{time:time(candles[z.eligibleAt].time)}))+'</span><span class="at">'+escaped(fvgExplain(z))+'</span></button>').join(''):'<p class="audit-cap">'+escaped(t('fvgEmpty'))+'</p>');
}
function pinnedAlerts(){
 const out=[],err=$('errorbox');
 if(err.classList.contains('show')&&err.textContent.trim())out.push({kind:'error',text:err.textContent.trim()});
 const fs=$('feedState');
 if(fs&&!fs.hidden&&['error','gap','reconnecting','stale','offline','delayed','cached','uncertain','unverified'].includes(fs.dataset.status)&&(liveMode||fs.dataset.status!=='offline'))
  out.push({kind:fs.dataset.status,text:(fs.querySelector('b')?.textContent||'')+(fs.querySelector('em')?.textContent?' · '+fs.querySelector('em').textContent:'')});
 return out;
}
function syncPinned(){
 const box=$('railPinned'),list=pinnedAlerts(),sig=list.map(a=>a.kind+a.text).join('|');
 if(box.dataset.sig===sig)return;box.dataset.sig=sig;
 box.hidden=!list.length;
 box.innerHTML=list.map(a=>'<div class="pin" data-kind="'+escaped(a.kind)+'"><svg aria-hidden="true" class="ico"><use href="#i-alert"/></svg><span><b>'+escaped(t('alertLabel'))+'</b> '+escaped(a.text)+'</span></div>').join('');
}
function renderAudit(evs){
 const sec=$('auditSection'),list=evs.filter(ev=>ev.at<=current);
 $('auditCount').textContent=String(list.length);
 sec.dataset.count=String(list.length);
 if(!sec.open)return;
 const key=list.length+'|'+current+'|'+lang+'|'+(list.at(-1)?.id||'');
 if(key===auditKey)return;auditKey=key;
 const shown=list.slice().sort((a,b)=>b.at-a.at||(b.id<a.id?-1:1)).slice(0,AUDIT_CAP);
 $('auditList').innerHTML=(list.length>shown.length?'<p class="audit-cap">'+escaped(t('auditCap',{shown:shown.length,count:list.length}))+'</p>':'')+
  (shown.length?shown.map(ev=>{const loc=eventText(ev);
   return '<button type="button" class="audit-row" data-candle="'+ev.at+'" data-kind="'+escaped(ev.kind)+'" data-layer="'+escaped(ev.layer||'')+'" style="--accent:'+severity(ev)+'" title="'+escaped(t('jumpTo',{time:time(candles[ev.at].time)}))+'"><time class="mono">'+escaped(time(candles[ev.at].time))+'</time><span class="ak">'+escaped(eventLabel(ev.kind))+'</span><span class="at">'+escaped(loc.title)+'</span></button>';}).join(''):'<p class="audit-cap">'+escaped(t('auditEmpty'))+'</p>');
}
let feedHtml=null;
function updateFeed(animate){
 const proj=reversalProjection(),active=proj?.active||null;
 // The banner (UI: the signal is also stated INSIDE the chart) appears only on the closed candle that produced the active reversal.
 const act=proj?.anchor&&proj.active.at===current&&layers.reversal?proj.anchor:null;
 const banner=$('chartSignal');
 if(act){
  banner.classList.remove('hidden');banner.dataset.kind=proj.active.kind;banner.dataset.direction=act.direction;
  banner.textContent=reversalText(act);
 }else{banner.classList.add('hidden');banner.textContent='';banner.dataset.kind='none';delete banner.dataset.direction;}
 notifyReversal(proj);
 const her=$('hero'),key=(active?active.id:'none')+'|'+(active&&active.at===current?'now':'old');
 if(key!==feedSignature){
  feedSignature=key;her.classList.remove('event-in');if(animate){void her.offsetWidth;her.classList.add('event-in');}   // offsetWidth restarts the animation (a forced layout)
 }
 her.style.setProperty('--accent',active?severity(active):'#8fa7b5');her.dataset.state=active?'active':'none';
 if(active){
  const loc=eventText(active,{primary:true});
  $('heroCategory').innerHTML=escaped(eventLabel(active.kind))+' <b>'+escaped(t('activeBadge'))+'</b>'+(active.at===current?' <b class="now">'+escaped(t('thisCandle'))+'</b>':'');
  putText('heroTitle',loc.title);putText('heroDetail',loc.detail);
  putText('heroMeta',t('closeMeta',{time:time(candles[active.at].time)}));
 }else{
  $('heroCategory').innerHTML=escaped(t('noneCategory'));
  putText('heroTitle',t('noActiveTitle'));putText('heroDetail',t('noActiveDetail'));
  putText('heroMeta',t('closeMeta',{time:time(candles[current].time)}));
 }
 const rows=railEvents(proj),count=rows.length+(active?1:0);
 putText('eventCount',t('eventCount',{count}));
 feedBadge(count);
 const root=$('events'),sup=new Set(proj?proj.superseded:[]);
 const html=rows.length?rows.slice(0,6).map(ev=>{
  const loc=eventText(ev,{primary:true});
  return '<button type="button" class="signal-row" data-candle="'+ev.at+'" data-kind="'+escaped(ev.kind)+'" style="--accent:'+severity(ev)+'" title="'+escaped(t('jumpTo',{time:time(candles[ev.at].time)}))+'">'+
   '<span class="mark"></span><span class="rowbody"><span class="minor"><span>'+escaped(eventLabel(ev.kind))+(sup.has(ev.id)?' <em class="sup">'+escaped(t('supersededBadge'))+'</em>':'')+'</span><time class="mono">'+escaped(time(candles[ev.at].time))+'</time></span>'+
   '<h4>'+escaped(loc.title)+'</h4><p>'+escaped(loc.detail)+'</p></span></button>';
 }).join(''):'<div class="empty">'+escaped(t('emptyEvents'))+'</div>';
 if(html!==feedHtml){feedHtml=html;root.innerHTML=html;}
 renderAudit(analysis.advanced.events);
 renderFvgPanel();
 syncPinned();
}
// The audit and FVG lists are keyed by ids, which do not change when a price does: new candles or a new policy draw them again.
function resetLists(){auditKey='';$('fvgSection').dataset.key='';}
// A change of the pullback filter re-analyses the WHOLE series from candle 0 (every cached prefix, the live head and both projection memos are
// dropped) while the cursor, zoom, pan, price range and drawings stay where they are. It is a recompute, not news: the notification high-water
// marks restart from what the new analysis already shows, so no old MSS / FVG is announced again.
function applyStructure(){
 if(!candles.length)return;
 cache=new Map();rebuildHead();projMemo=null;fvgMemo=null;resetLists();
 notifyState={};fvgNotifyState={};notifyLast=null;transition=null;
 analysis=getAnalysis(current);
 updateTop();updateFeed(false);schedule();
}
if(P.structure)P.structure.onChange(applyStructure);
function measure(){
 const canvas=$('chart'),r=canvas.getBoundingClientRect(),dpr=Math.min(devicePixelRatio||1,2),w=Math.max(0,r.width),h=Math.max(0,r.height);
 if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);}
 const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);return {ctx,w,h,dpr};
}
// The quote behind the last-price line. LIVE at the head: the forming candle's latest price (display only, never analysed and never
// part of `candles`), falling back to the last closed Close; REPLAY (or a live series viewed behind its head): the Close of the
// cursor candle, never a later one. A feed that is delayed, stale, gapped or offline is flagged STALE with its state and age; 'unverified' (age unknown) keeps the normal line and says AGE UNKNOWN in the badge; an error shows no line.
function lastQuote(){
 if(!candles.length)return null;
 const c=candles[current];
 let price=c.close,positive=c.close>=c.open,stale=null;
 if(liveMode&&current===candles.length-1){
  if(livePartial){price=livePartial.close;positive=livePartial.close>=livePartial.open;}
  const info=P.liveInfo?.();
  if(info){
   if(info.state==='error')return null;
   if(!['live','uncertain','unverified'].includes(info.state))stale={label:info.label,age:info.age};
  }
 }
 return {price,positive,stale};
}
const decimalsOf=v=>{const [n,e=0]=String(Number(Number(v).toPrecision(12))).split('e'),i=n.indexOf('.');return Math.max(0,Math.min(8,(i<0?0:n.length-i-1)-e));};
// Label precision follows the data (at least 2 decimals, at most 8): 107.36 is never shown as 107.4, nor 0.00001234 as 0.00.
const priceFormats={};
function closeDecimals(){let d=2;for(let i=Math.max(0,current-49);i<=current;i++)d=Math.max(d,decimalsOf(candles[i].close));return d;}
function priceLabel(price,d=Math.max(decimalsOf(price),axisDecimals)){return (priceFormats[d]||=fixedFormat(d,d))(price);}
const dataPrice=price=>priceLabel(price,Math.max(2,decimalsOf(price)));
// Candle geometry in DEVICE pixels: integer body width (same parity as the wick), a gap of at least one device pixel
// once a slot is wide enough, and a wick that is the same on every candle at one zoom level (stable width and spacing).
function candleGrid(step,dpr){
 const slot=step*dpr,wick=Math.max(1,Math.round(dpr));
 let body=Math.max(1,Math.round(slot*.8));
 if(slot>=4)body=Math.min(body,Math.floor(slot)-1);
 if(body<=wick)body=wick;else if((body-wick)%2)body-=1;
 return {bodyDev:body,wickDev:wick};
}
// Wicks are drawn only OUTSIDE the body (upper and lower segment, opaque), so the body's own opacity can never show a
// wick through it; then the body, then a border one CSS pixel wide (Feedback 5, F3), thinner only where it would leave no body
// colour inside. Every edge is on a whole device pixel and no pixel is painted twice.
function drawCandle(ctx,dpr,cg,x,yHigh,yTop,yBottom,yLow,style){
 const left=Math.round(x*dpr-cg.bodyDev/2),wl=left+(cg.bodyDev-cg.wickDev)/2;
 const yt=Math.round(yTop*dpr),bh=Math.max(1,Math.round(yBottom*dpr)-yt),yh=Math.round(yHigh*dpr),yl=Math.round(yLow*dpr);
 const R=(a,b,c,d)=>ctx.fillRect(a/dpr,b/dpr,c/dpr,d/dpr);
 const paint=(color,alpha,fn)=>{ctx.save();ctx.globalAlpha*=alpha;ctx.fillStyle=color;fn();ctx.restore();};
 paint(style.wick,style.wickOpacity,()=>{if(yh<yt)R(wl,yh,cg.wickDev,yt-yh);if(yl>yt+bh)R(wl,yt+bh,cg.wickDev,yl-yt-bh);});
 paint(style.body,style.bodyOpacity,()=>R(left,yt,cg.bodyDev,bh));
 const want=Math.max(1,Math.round(dpr)),fit=size=>Math.max(1,Math.min(want,Math.floor((size-1)/2))),bx=fit(cg.bodyDev),by=fit(bh);
 paint(style.border,style.borderOpacity,()=>{
  const bottom=Math.min(by,bh-by),right=Math.min(bx,cg.bodyDev-bx),side=bh-2*by;
  R(left,yt,cg.bodyDev,Math.min(by,bh));
  if(bottom>0)R(left,yt+bh-bottom,cg.bodyDev,bottom);
  if(side>0){R(left,yt+by,Math.min(bx,cg.bodyDev),side);if(right>0)R(left+cg.bodyDev-right,yt+by,right,side);}
 });
}
// Clip to the plot rectangle on whole device pixels: a manual price range can put wicks and zones outside it.
function clipPlot(ctx,left,top,innerW,innerH,dpr){
 const a=Math.round(left*dpr)/dpr,b=Math.round(top*dpr)/dpr,c=Math.round((left+innerW)*dpr)/dpr,d=Math.round((top+innerH)*dpr)/dpr;
 ctx.beginPath();ctx.rect(a,b,c-a,d-b);ctx.clip();
}
/* ---- the price axis (Feedback 6, A) ----------------------------------------------------------------------------------------------------------------
 * ONE rule for every width and for both charts: the plot ends where the axis begins, and the axis is exactly as wide as the longest text it shows (there
 * is no badge strip and no width breakpoint). Texts are measured before the geometry of the frame is built, and there is always room for ten characters
 * (100,000.00): two charts of one size have equal axes, and no pan, tick or feed state moves the plot unless a price really is longer. Columns: gap 6 (leaders) | pad 4 | text | pad 4 | end 4. */
const MONO='ui-monospace, monospace',AXIS={gap:6,pad:4,end:4},LINE_H=12;
const axisFont=(ctx,size=11,bold=true)=>{ctx.font=(bold?'bold ':'')+size+'px '+MONO;},AXIS_FONT='bold 11px '+MONO,TIME_FONT='10px '+MONO;
const textWidths={};   // digits of a monospace font are equally wide: one measurement per font and shape (0000.00), not one per frame
const textW=(ctx,s,font=AXIS_FONT)=>{const shape=s.replace(/\d/g,'0');return textWidths[font+shape]??=(ctx.font=font,ctx.measureText(shape).width);};
function axisWidth(ctx,texts){
 let w=0;
 for(const s of texts)w=Math.max(w,textW(ctx,s));
 return Math.ceil(w)+AXIS.gap+2*AXIS.pad+AXIS.end;
}
/** The state of a late quote in rows that fit the axis as it is: a feed that goes stale and recovers must not move the plot. */
function wrapState(ctx,label,age,room){
 const rows=[];
 for(const word of label.split(' ')){const last=rows.at(-1),both=last&&last+' '+word;if(both&&textW(ctx,both)<=room)rows[rows.length-1]=both;else rows.push(word);}
 if(age)rows.push(age);
 return rows.map(r=>[r,'left',textW(ctx,r)<=room?11:9]);
}
/** One label on the axis: `lines` = [text, side?, size?] top down; prices stand right, words left. */
function axisPill(ctx,cy,lines,color,radius=4){
 const {x,w}=geo.axis,h=pillHeight(lines.length),y=cy-h/2;
 ctx.fillStyle=color;ctx.beginPath();ctx.roundRect(x,y,w,h,Math.min(radius,h/2));ctx.fill();
 ctx.fillStyle='#ffffff';
 lines.forEach(([text,side='right',size=11],i)=>{axisFont(ctx,size);ctx.textAlign=side;ctx.fillText(text,side==='left'?x+AXIS.pad:x+w-AXIS.pad,y+13+i*LINE_H);});
 return {x,y,w,h};
}
const pillHeight=n=>5+n*LINE_H;
const badgeLines=b=>[[b.head,'left'],...(b.price?[[b.price]]:[]),...(b.sub?[[b.sub,'left']]:[])];
// Badges: priority-first stacking (static/chart_labels.js) around the last-price label. The LINE of a level is never moved; only its badge steps aside,
// joined to the line by an oblique leader. Where not every badge fits, levels show their name only; if that is not enough the lowest priorities are
// dropped (reported in lastBadges.hidden; the panel below the chart names every level).
function placeBadges(badges,avoid){
 const {top,bottom}=geo,stack=()=>LBL.stackBadges(badges.map(b=>({id:b.id,y:b.y,h:pillHeight(badgeLines(b).length),prio:b.prio})),{top,bottom,gap:5,avoid});
 let res=stack();
 if(res.hidden.length){for(const b of badges)if(b.kind==='level')b.price='';res=stack();}
 return res;
}
function drawBadges(ctx,badges,res){
 lastBadges={placed:[],hidden:res.hidden};
 const lineEnd=geo.left+geo.innerW;
 ctx.save();
 for(const p of res.placed){
  const b=badges.find(x=>x.id===p.id),leader=p.leader&&!b.pinned;
  if(leader){ctx.strokeStyle=b.color;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(lineEnd,p.anchorY);ctx.lineTo(geo.axis.x,p.cy);ctx.stroke();}
  const r=axisPill(ctx,p.cy,badgeLines(b),b.color,b.radius);
  lastBadges.placed.push({id:p.id,kind:b.kind,text:b.head+(b.price?' '+b.price:''),sub:b.sub||'',...r,cy:p.cy,anchorY:p.anchorY,leader,pinned:!!b.pinned});
 }
 ctx.restore();
 if(!ann)return;
 const r=lastBadges.placed.find(x=>x.id==='REV');
 if(r){ann.badge={...r};ann.leader=r.leader?{x1:lineEnd,y1:r.anchorY,x2:r.x,y2:r.cy}:null;}
 else if(ann.state==='drawn'){ann.state='hidden';ann.reason='no_room_on_axis';}
}
// The crosshair is a few elements above the canvas, so a pointer move never redraws a candle (Feedback 4, D2): a vertical line through the slot
// and a horizontal line at the pointer's height, with the price on the price axis and the candle's time on the time axis.
const overlay=(id,css)=>{const e=document.createElement('div');e.id=id;e.hidden=true;e.setAttribute('aria-hidden','true');e.style.cssText='position:absolute;left:0;top:0;pointer-events:none;'+css;$('chartBox').appendChild(e);return e;};
const TAG='z-index:7;height:18px;box-sizing:border-box;border:1px solid #9fb6c6;border-radius:4px;background:#14222e;color:#fff;font:bold 11px/16px ui-monospace,monospace;white-space:nowrap;overflow:hidden;';
const crosshair=overlay('crosshair','width:1px;z-index:1;opacity:.8;background:repeating-linear-gradient(#506b7f 0 3px,transparent 3px 8px)');
const crossLine=overlay('crossLine','height:1px;z-index:1;opacity:.8;background:repeating-linear-gradient(90deg,#506b7f 0 3px,transparent 3px 8px)');
const crossPrice=overlay('crossPrice',TAG+'padding:0 3px;text-align:right'),crossTime=overlay('crossTime',TAG+'padding:0 5px');
const setStyle=(e,k,v)=>{if(e.style[k]!==v)e.style[k]=v;},moveTo=(e,x,y)=>setStyle(e,'transform','translate('+x+'px,'+y+'px)'),show=(e,on)=>{if(e.hidden===on)e.hidden=!on;};
let pointer=null,axisDecimals=2;   // pointer = where the mouse rests on the canvas ({x,y}), null = no crosshair
// The time a slot stands for, as a source time text for `time` / `stamp`; for an empty future slot the timeframe's own next opens ('' = unknown).
function slotTime(i){
 if(i<=current)return candles[i]?.time||'';
 const c=candles[current],step=(c.close_ms-c.open_ms)||(datasetDetails?.meta?.interval_seconds||0)*1000,from=clock().daily?null:clock().instant(c.time);   // a date moves by days on its own calendar
 const at=(from??Date.parse(String(c.time).slice(0,19).replace(' ','T')+'Z'))+RS.future(candles,step,current).open(i-current);
 return Number.isFinite(at)?new Date(at).toISOString().slice(0,from===null?19:24):'';
}
function paintCrosshair(){
 let at='';
 const g=geo,p=pointer,on=!!g&&!!p&&crosshairOn&&!document.documentElement.dataset.cover&&p.x>=g.left&&p.x<g.left+g.innerW&&p.y>=g.top&&p.y<=g.bottom;
 if(on){
  const slot=Math.min(g.count-1,Math.floor((p.x-g.left)/g.step)),x=Math.round(g.left+(slot+.5)*g.step-.5),y=Math.round(p.y-.5);
  setStyle(crosshair,'height',g.innerH+'px');moveTo(crosshair,x,g.top);
  setStyle(crossLine,'width',g.innerW+'px');moveTo(crossLine,g.left,y);
  setStyle(crossPrice,'width',g.axis.w+'px');moveTo(crossPrice,g.axis.x,y-8);
  const price=priceLabel(g.max-(p.y-g.top)/g.innerH*(g.max-g.min),axisDecimals);if(crossPrice.textContent!==price)crossPrice.textContent=price;
  at=g.first+slot<=current?hover===null?'':candles[hover].time:slotTime(g.first+slot);
  if(at){
   at=stamp(at);if(crossTime.textContent!==at)crossTime.textContent=at;
   moveTo(crossTime,Math.max(2,Math.min(g.w-112,x-54.5)),g.bottom+12);setStyle(crossTime,'width','110px');setStyle(crossTime,'textAlign','center');
  }
 }
 show(crosshair,on);show(crossLine,on);show(crossPrice,on);show(crossTime,on&&!!at);
}
function draw(now=performance.now()){
 if(!candles.length||!analysis)return;
 const {ctx,w,h,dpr}=measure();if(w<80)return;
 if(h<60){ctx.fillStyle=THEME.background;ctx.fillRect(0,0,w,h);return;}   // no room for a chart: never the stretched picture of another size
 const {min,max}=scaleAt(now),quote=lastQuote(),priceShown=layers.priceLabels&&quote,seen=v=>v>=min&&v<=max;
 axisDecimals=closeDecimals();
 // What the axis will say: every text that can stand on it decides its width.
 const ex=analysis.advanced?.external,inn=analysis.advanced?.internal,priceText=v=>layers.priceLabels?pivotPrice(v):'';
 const marked=!ex?[]:[
  ...(layers.mhml?[{p:ex.majorHigh,label:'MH',color:'#1c529a',dash:[7,4],alpha:.95,major:true},
   {p:ex.majorLow,label:'ML',color:'#00745a',dash:[7,4],alpha:.95,major:true}]:[]),
  ...(layers.internal?[{p:inn.protectedHigh||inn.internalHigh,label:'iSH',color:'#926029',dash:[3,7],alpha:.69},
   {p:inn.protectedLow||inn.internalLow,label:'iSL',color:'#926029',dash:[3,7],alpha:.69}]:[])
 ].filter(m=>m.p&&seen(m.p.price));
 const proj=layers.reversal?reversalProjection():null,rev=proj?.anchor,revHead=rev?reversalText(rev,{withPrice:false,fvg:false}):'',revFvg=!!rev&&layers.fvg&&!!currentFvg(rev);
 const zoneText=clock().daily?'':clock().known?'NY · '+clock().abbr(candles[current].time):t('zoneShort');
 const right=axisWidth(ctx,['0'.repeat(layers.priceLabels?10:8),...(layers.priceLabels?[priceLabel(min,axisDecimals),priceLabel(max,axisDecimals)]:[]),...(priceShown?[priceLabel(quote.price)]:[]),
  ...marked.flatMap(m=>[m.label,priceText(m.p.price)]),...(rev?['▲ '+revHead,rev.level===null?'':priceText(rev.level),revFvg?'· FVG+':'']:[])]);
 const left=12+(window.MSASDraw?.gutter()||0),top=Math.max(8,Math.min(37,h*.2)),bottom=h-Math.max(34,Math.min(52,h*.28)),   // a low chart keeps its plot
  innerW=w-left-right,innerH=bottom-top;
 const badges=[];
 // The slot count only depends on the zoom level: the candle width never changes while history grows or is short.
 const {count,ghost,first}=viewSpan(current);
 const step=innerW/count,cg=candleGrid(step,dpr),barWidth=cg.bodyDev/dpr;
 const xAt=i=>left+(i-first+.5)*step;
 const yAt=v=>top+(max-v)/(max-min)*innerH;
 const tr=transition,p=tr?Math.max(0,Math.min(1,(now-tr.started)/tr.duration)):1,k=ease(p);
 geo={left,right,top,bottom,w,h,innerW,innerH,step,first,count,xAt,yAt,min,max,tip:tipAt,axis:{x:w-right+AXIS.gap,w:right-AXIS.gap-AXIS.end},pill:axisPill,taken:[]};
 ctx.fillStyle=THEME.background;ctx.fillRect(0,0,w,h);
 const ticks=Math.max(1,Math.ceil(85/Math.max(step,1)));
 ctx.font=TIME_FONT;
 const zoneW=textW(ctx,zoneText,TIME_FONT);
 const lastShown=viewRight===null&&(ahead||current===candles.length-1)?first+count-1:current;
 for(let i=first;i<first+count&&i<=lastShown;i+=ticks){
  // Empty future slots carry the timeframe's own clock, in the clock of the candle labels.
  const label=slotTime(i);
  if(!label)break;
  ctx.fillStyle=i<=current?'#385064':'#6d8191';ctx.textAlign='center';
  const day=clock().daily||i===first||ticks*RS.stepOf(datasetDetails)<432e5?'':stamp(label).slice(5,10),was=day&&slotTime(i-ticks);   // labels half a day apart or more repeat their hours: a new day is named
  const text=(was&&stamp(was).slice(5,10)!==day?day+' ':'')+time(label),half=textW(ctx,text,TIME_FONT)/2,x=Math.max(half+2,xAt(i));
  if(x+half+6<w-AXIS.end-AXIS.pad-zoneW)ctx.fillText(text,x,h-27);          // never into the name of the clock
 }
 // The corner under the price axis names the clock of the axis at every window size.
 if(zoneText){ctx.textAlign='right';ctx.fillStyle='#385064';ctx.fillText(zoneText,w-AXIS.end-AXIS.pad,h-27);}
 if(current<candles.length-1){
  const nextX=Math.min(left+innerW,xAt(current)+step*.5),remain=Math.max(0,left+innerW-nextX);
  if(remain>0){
   ctx.fillStyle='rgba(48,73,91,.11)';ctx.fillRect(nextX,top,remain,innerH);
   ctx.strokeStyle='rgba(50,69,81,.5)';ctx.lineWidth=.8;ctx.setLineDash([3,6]);ctx.beginPath();ctx.moveTo(nextX,top);ctx.lineTo(nextX,bottom);ctx.stroke();ctx.setLineDash([]);
  }
 }
 // Zones and volume are clipped to the plot: a manual price range can put them outside it.
 ctx.save();clipPlot(ctx,left,top,innerW,innerH,dpr);
 if(layers.volume){
  let vmax=0;for(let i=first;i<first+count&&i<=current;i++)vmax=Math.max(vmax,Number(candles[i].volume)||0);
  if(vmax>0){
   ctx.save();ctx.fillStyle='rgba(71,93,112,0.32)';const vh=innerH*.16;
   for(let i=first;i<first+count&&i<=current;i++){const v=Number(candles[i].volume)||0;if(v<=0)continue;
    const bh=Math.max(1,v/vmax*vh);ctx.fillRect(xAt(i)-barWidth/2,bottom-bh,barWidth,bh);}
   ctx.restore();
  }
 }
 fvgDrawn=[];
 if(layers.fvgZones&&analysis.advanced?.fvgs){
  for(const f of fvgProjection().visible){   // strong + inside the active Major leg + big enough (Feedback 2); raw ledger is the audit
   if(f.at>current||f.at<first)continue;
   const x1=Math.max(left,xAt(f.at-2)-step*.45),x2=Math.min(left+innerW,xAt(f.at)+step*.45),y1=yAt(Math.max(f.top,f.bottom)),y2=yAt(Math.min(f.top,f.bottom));
   if(x2<=x1||y2<=y1)continue;
   const col=f.direction==='up'?'4,119,96':'183,60,82';
   ctx.save();ctx.fillStyle='rgba('+col+',.17)';ctx.fillRect(x1,y1,x2-x1,y2-y1);
   ctx.strokeStyle='rgba('+col+',.8)';ctx.lineWidth=.9;ctx.strokeRect(x1,y1,x2-x1,y2-y1);
   ctx.font='bold 9px ui-monospace,monospace';ctx.fillStyle='rgba('+col+',1)';ctx.textAlign='left';ctx.fillText('FVG+',x1+3,y1+10);
   fvgDrawn.push({id:f.id,at:f.at,direction:f.direction,x1,y1,x2,y2});
   ctx.restore();
  }
 }
 if(layers.inside){
  for(const z of analysis.zones){if(z.last<first)continue;const mother=candles[z.mother];
   const x1=Math.max(left,xAt(z.mother)-step*.49),x2=Math.min(left+innerW,xAt(z.last)+step*.49);
   const y1=yAt(mother.high),y2=yAt(mother.low);
   if(x2<=x1||y2<=y1)continue;
   ctx.fillStyle='rgba(188,127,55,.12)';ctx.fillRect(x1,y1,x2-x1,y2-y1);
   ctx.strokeStyle='rgba(132,92,49,.7)';ctx.lineWidth=.9;ctx.setLineDash([4,5]);
   for(const y of [y1,y2]){ctx.beginPath();ctx.moveTo(x1,y);ctx.lineTo(x2,y);ctx.stroke();}ctx.setLineDash([]);
   ctx.textAlign='left';ctx.font='bold 10px ui-monospace,monospace';ctx.fillStyle='#6b4c27';ctx.fillText('IB '+time(mother.time),x1+4,Math.max(top+12,y1-7));
  }
 }
 ctx.restore();
 // ---- the ONE active Major reversal (UI-05 / LOG-01): a thin line at EXACTLY the anchor level (data-to-pixel y, never offset), from its
 // start candle (clamped to the left edge) to the end of the candle area; its badge joins the stack on the axis below. Nothing if none is active.
 ann=null;
 if(rev){
  const a=rev,ls=Number.isInteger(a.lineStartIndex)?a.lineStartIndex:a.at,col=REV_COLOR[a.direction];
  ann={id:proj.active.id,kind:proj.active.kind,label:a.label,direction:a.direction,at:a.at,level:a.level,lineStartIndex:ls,color:col,state:'drawn',reason:'',
       y:null,x1:null,x2:left+innerW,clampedLeft:false,pinned:false,badge:null,leader:null};
  if(a.level===null){ann.state='hidden';ann.reason='no_level';}
  else if(ls>first+count-1){ann.state='hidden';ann.reason='start_right_of_view';}   // panned back past the level's start: it does not exist in this window
  else{
   const y=yAt(a.level),on=y>=top&&y<=bottom,sx=xAt(ls);
   ann.y=y;ann.x1=Math.max(left,sx);ann.clampedLeft=sx<left;ann.pinned=!on;
   if(on){
    ctx.save();clipPlot(ctx,left,top,innerW,innerH,dpr);
    ctx.strokeStyle=col;ctx.lineWidth=a.label==='S+'?2:1.5;ctx.beginPath();ctx.moveTo(ann.x1,y);ctx.lineTo(left+innerW,y);ctx.stroke();
    if(!ann.clampedLeft){ctx.fillStyle='#ffffff';ctx.lineWidth=1.6;ctx.beginPath();ctx.arc(ann.x1,y,3.2,0,Math.PI*2);ctx.fill();ctx.stroke();}
    ctx.restore();
   }
   badges.push({id:'REV',kind:'reversal',y,pinned:!on,head:(on?'':y<top?'▲ ':'▼ ')+revHead,price:priceText(a.level),sub:revFvg?'· FVG+':'',color:col,prio:3,radius:a.label==='S+'?4:9});
  }
 }
 // Session lines (Feedback 6, C: solid, 1 px) go over the reversal line (2 px) and under the dashes of MH/ML: on one price each stays visible.
 ctx.save();clipPlot(ctx,left,top,innerW,innerH,dpr);
 window.MSASSessions?.render(ctx,geo,{on:layers.sessions,hidden:early!==null,candles,current,step:RS.stepOf(datasetDetails),clock:clock(),base:basePayload,
  live:liveMode,head:liveMode&&!held&&current===candles.length-1,id:datasetId,meta:datasetDetails.meta,rev:revisions});
 ctx.restore();
 // Structural levels become visible only when the current CLOSED prefix knows them.
 // A horizontal segment starts at its historical pivot, not the chart's left edge.
 {
  const usedY=[];
  for(const m of marked){
   const yy=yAt(m.p.price);
   if(!m.major&&usedY.some(v=>Math.abs(v-yy)<13))continue;
   usedY.push(yy);
   ctx.save();ctx.globalAlpha=m.alpha;ctx.strokeStyle=m.color;ctx.lineWidth=m.major?1.65:1;
   ctx.setLineDash(m.dash);ctx.beginPath();ctx.moveTo(Math.max(left,xAt(m.p.index)),yy);ctx.lineTo(left+innerW,yy);ctx.stroke();ctx.setLineDash([]);
   ctx.restore();
   badges.push({id:m.label,kind:'level',y:yy,head:m.label,price:priceText(m.p.price),color:m.color,prio:m.major?2:1,radius:4});
  }
 }
 ctx.save();clipPlot(ctx,left,top,innerW,innerH,dpr);
 const candle=(c,x)=>drawCandle(ctx,dpr,cg,x,yAt(c.high),yAt(Math.max(c.open,c.close)),yAt(Math.min(c.open,c.close)),yAt(c.low),c.close>=c.open?THEME.candles.up:THEME.candles.down);
 for(let i=first;i<=Math.min(current,first+count-1);i++){
  const newest=tr&&i===tr.newest&&tr.previous!==tr.newest;
  ctx.save();if(newest){ctx.globalAlpha=.18+.82*k;ctx.translate(0,(1-k)*4);}
  candle(candles[i],xAt(i));
  ctx.restore();
 }
 // The candle of the running interval looks like every other one (Feedback 6, D). It is display only: never in `candles`, never analysed or exported.
 if(ghost)candle(livePartial,xAt(current+1));
 ctx.restore();
 if(layers.raw){
  for(const s of analysis.swings){if(s.index<first||s.index>=first+count)continue;
   const x=xAt(s.index),y=yAt(s.price);
   ctx.save();ctx.strokeStyle=s.status==='inside_rejected'?'#ac4b47':PALETTE.raw;ctx.lineWidth=1.15;ctx.beginPath();ctx.arc(x,y,5,0,Math.PI*2);ctx.stroke();if(s.status!=='eligible'){ctx.beginPath();ctx.moveTo(x-3.5,y-3.5);ctx.lineTo(x+3.5,y+3.5);ctx.moveTo(x+3.5,y-3.5);ctx.lineTo(x-3.5,y+3.5);ctx.stroke();}ctx.restore();
  }
 }
 // Anchor labels exactly at the currently active Major pivot candles. A marker
 // can only appear after that pivot has become an accepted Major in this prefix.
 if(layers.mhml&&analysis.advanced){
  for(const item of [{p:ex.majorHigh,color:'#1c529a'},{p:ex.majorLow,color:'#00745a'}]){
   if(!item.p||item.p.index<first||item.p.index>=first+count)continue;
   const xx=xAt(item.p.index),yy=yAt(item.p.price);
   if(yy<top||yy>bottom)continue;
   ctx.save();ctx.lineWidth=2.25;ctx.strokeStyle=item.color;ctx.fillStyle='#fff';
   ctx.beginPath();ctx.arc(xx,yy,5.4,0,Math.PI*2);ctx.fill();ctx.stroke();ctx.restore();   // the badge on the axis names the level: ring only (G5 F1)
  }
 }
 // The axis: the last price keeps its place, the badges stand around it, the scale fills what is left. Quote and dotted line come from one value (UI-02).
 const last=candles[current],bands=geo.taken,stale=priceShown&&quote.stale?wrapState(ctx,quote.stale.label,quote.stale.age,geo.axis.w-2*AXIS.pad):[],free=y=>bands.every(b=>y+7<=b.y0||y-7>=b.y1),keep=(cy,n)=>bands.push({y0:cy-pillHeight(n)/2,y1:cy+pillHeight(n)/2});
 let pillY=0,tagY=0,pill=null;
 if(priceShown){
  const y=yAt(quote.price),on=y>=top&&y<=bottom;
  pill=[...(on?[]:[[y<top?'▲':'▼']]),[priceLabel(quote.price)]];
  const half=pillHeight(pill.length)/2;
  pillY=Math.max(top+half,Math.min(bottom-half,y));keep(pillY,pill.length);
  if(stale.length){const away=half+pillHeight(stale.length)/2+1;tagY=pillY+(pillY+away+pillHeight(stale.length)/2>bottom?-away:away);keep(tagY,stale.length);}
  if(on){
   const ys=(Math.round(y*dpr-.5)+.5)/dpr;
   ctx.save();ctx.strokeStyle=quote.stale?'#9a6d2a':quote.positive?'#285c85':'#2c7b3f';ctx.lineWidth=1.5;ctx.lineCap='round';ctx.setLineDash([.01,4]);   // round dots, one path up to the label
   ctx.beginPath();ctx.moveTo(left,ys);ctx.lineTo(geo.axis.x,ys);ctx.stroke();ctx.restore();
  }
 }
 const stacked=placeBadges(badges,bands.slice());
 for(const p of stacked.placed)bands.push({y0:p.cy-p.h/2,y1:p.cy+p.h/2});
 if(layers.priceLabels){
  const n=Math.max(1,Math.min(5,Math.floor(innerH/18))),size=(max-min)/n,d=Math.max(0,Math.min(8,1-Math.floor(Math.log10(size))));
  ctx.save();axisFont(ctx,11,false);ctx.textAlign='right';ctx.fillStyle='#425669';
  for(let i=0;i<=n;i++){const y=top+innerH*i/n;if(free(y))ctx.fillText(priceLabel(max-size*i,Math.min(d,axisDecimals)),w-AXIS.end-AXIS.pad,y+4);}
  ctx.restore();
 }
 drawBadges(ctx,badges,stacked);
 if(pill){
  ctx.save();axisPill(ctx,pillY,pill,quote.stale?'#7b5a21':quote.positive?'#245779':'#2f7b40');
  if(stale.length)axisPill(ctx,tagY,stale,'#7b5a21');   // not colour alone: the state and the age of the quote are written next to the price
  ctx.restore();
 }
 // Connect the live event to its actual historical pivot; this is a visual pulse only.
 if(tr&&tr.flash&&p<1){
  const ev=currentEventList()[0];
  if(ev&&ev.pivotIndex!==null&&ev.pivotIndex!==undefined&&ev.pivotIndex>=first){
   const focus=analysis.swings.find(s=>s.index===ev.pivotIndex);
   if(focus){ctx.save();ctx.globalAlpha=(1-k)*.8;ctx.strokeStyle=severity(ev);ctx.lineWidth=2;
    ctx.shadowColor=severity(ev);ctx.shadowBlur=15;
    ctx.beginPath();ctx.arc(xAt(focus.index),yAt(focus.price),9+k*22,0,Math.PI*2);ctx.stroke();ctx.restore();}
  }
 }
 if(tr&&tr.flash&&tr.previous!==tr.newest){
  const xnow=xAt(current),glow=1-k;
  ctx.strokeStyle='rgba(26,111,87,'+(glow*.55)+')';ctx.lineWidth=1.6;ctx.beginPath();ctx.arc(xnow,yAt(last.close),7+(1-glow)*17,0,Math.PI*2);ctx.stroke();
 }
 paintScan();
 refreshHover();window.MSASLayout?.hovered(hover);paintCrosshair();
 // User annotations (static/drawings.js): presentation only, drawn last, never analysed.
 window.MSASDraw?.render(ctx,geo,{candles,current,key:datasetId});   // the series on screen, not the one the list already names while it loads
 syncFollow();
 window.MSASNews?.render(geo,{candles,current,live:liveMode,meta:(clock(),clockKept.meta)});
 window.MSASLayout?.drawn();
}
// Time passes continuously between CLOSED bars. The scan line is time-only: no OHLC from the next candle is revealed until that candle closes.
const scanLine=document.createElement('div');
scanLine.id='scanLine';scanLine.hidden=true;scanLine.setAttribute('aria-hidden','true');$('chartBox').appendChild(scanLine);
let scanRun=null,wake=null,asleep=0;
function paintScan(){
 const on=playing&&!!geo&&current<candles.length-1;
 if(scanLine.hidden===on)scanLine.hidden=!on;
 scanRun?.cancel();scanRun=null;
 if(!on)return;
 const period=1200/speed,at=f=>'translate('+(lerp(geo.xAt(current),geo.xAt(current+1),f)-.5).toFixed(2)+'px,'+geo.top+'px)',height=geo.innerH+'px';
 if(scanLine.style.height!==height)scanLine.style.height=height;
 // The browser moves it to the end of the slot by itself: no script and no redraw until the next candle.
 scanRun=scanLine.animate([{transform:at(Math.min(1,acc/period))},{transform:at(1)}],{duration:Math.max(1,period-acc),fill:'forwards'});
}
function tick(now){
 request=null;clearTimeout(wake);if(!lastFrame)lastFrame=now;
 const dt=Math.min(100+asleep,Math.max(0,now-lastFrame));lastFrame=now;asleep=0;   // a hidden or blocked page does not jump ahead
 if(playing){
  acc+=dt;const period=1200/speed;
  let safety=0;
  while(acc>=period&&current<candles.length-1&&safety++<30){acc-=period;stepTo(current+1,{animate:true,flash:true,next:true,keepPointer:true});}
  if(current>=candles.length-1){setPlaying(false);}
 }
 const t0=diagnostics?performance.now():0,full=dirty||!!transition;
 dirty=false;
 if(full)draw(now);
 if(diagnostics&&full){const t1=performance.now();perf.push({at:now,draw:t1-t0,lat:inputTs?t1-inputTs:null});inputTs=0;if(perf.length>2000)perf.shift();}
 const animating=transition&&now<transition.started+transition.duration;
 if(animating){frame();return;}
 transition=null;
 if(playing){asleep=Math.max(0,1200/speed-acc);wake=setTimeout(frame,Math.max(0,asleep-8));}   // wakes one frame early at most
}
function showEnds(){putText('firstTime',time(candles[0].time));putText('lastTime',time(candles.at(-1).time));}
// initialIndex null = the start of a dataset, the newest candle of a live series. moment: see `early`; hold: see `held`.
function loadDataset(payload, initialIndex=null, moment=null, hold=false){
 payload=framed(payload);early=null;
 const data=payload.candles;
 if(!Array.isArray(data)||!data.length)throw Error(t('invalidCandles'));
 for(const c of data){for(const k of ['open','high','low','close']){if(!Number.isFinite(c[k]))throw Error(t('invalidOHLC'));}}
 stop();candles=data;datasetDetails=payload;datasetId=payload.dataset.id;source=payload.dataset.filename;
 liveMode=!!payload.dataset.live;document.body.classList.toggle('is-live',liveMode);livePartial=null;
 // D09: a manual price range lives only inside one data context (dataset, timeframe, symbol, provider, live or replay).
 {const key=contextKey();if(key!==yContext){yContext=key;yManual=null;}}
 {const c=payload.live?.partial;if(liveMode&&c&&runs(c,null))livePartial=c;}
 viewRight=null;ahead=0;rebuildHead();resetLists();
 if(!liveMode)window.MSASLive?.close();
 initialIndex??=liveMode?data.length-1:0;
 cache=new Map();current=0;analysis=getAnalysis(0);transition=null;lastFrame=0;feedSignature='';hover=pointer=null;
 $('scrubber').max=String(candles.length-1);showEnds();
 $('canvasTimeframe').textContent=inferFrame()+' / '+t('closed');
 sourceMetaLine='';
 $('dataDetails').title=(payload.warnings||[]).join('\n');
 $('removeData').hidden=!!payload.dataset.builtin;
 setError('');syncYUi();
 stepTo(Math.min(initialIndex,candles.length-1),{animate:false});early=moment;
 if(hold){held=true;livePartial=null;}
 window.MSASLayout?.loaded();
}
async function apiJSON(path,options){
 const resp=window.MSASOfflineAPI ? await window.MSASOfflineAPI.fetch(path,options) : await fetch(path,options);
 let body;try{body=await resp.json()}catch(e){throw Error(t('invalidServer'));}
 if(!resp.ok){const err=new Error(body.error||t('requestFailed'));err.payload=body;throw err;}
 return body;
}
async function syncDatasetList(selectId){
 const result=await apiJSON('/api/datasets');const selector=$('datasetSelect');
 const chosen=selectId||selector.value||baseId();
 selector.replaceChildren();
 for(const item of result.datasets){const opt=document.createElement('option');opt.value=item.id;opt.dataset.rawName=item.name;opt.textContent=item.name.replace(/\(mẫu\)/i,lang==='en'?'(sample)':'(mẫu)');selector.appendChild(opt);}
 window.MSASLive?.decorate(selector);
 selector.value=chosen;
 return result.datasets;
}
let selection=0;
async function switchDataset(id,initialIndex=0){
 const ticket=++selection;
 stop();setError('');
 if(String(id).startsWith('live:')&&window.MSASLive){
  try{await window.MSASLive.open(String(id).slice(5));if(ticket===selection)$('datasetSelect').value=id;}
  catch(err){if(ticket!==selection)return;setError(t('liveFailed',{message:I.serverError(err,lang)}));$('datasetSelect').value=baseId();}
  return;
 }
 window.MSASLive?.close();
 $('datasetSelect').disabled=true;
 try{
  const payload=await apiJSON('/api/datasets/'+encodeURIComponent(id));
  if(ticket!==selection)return;
  loadDataset(payload,initialIndex);$('datasetSelect').value=id;
 }catch(err){setError(t('loadFailed',{message:I.serverError(err,lang)}));$('datasetSelect').value=baseId();}
 finally{$('datasetSelect').disabled=false;}
}
function popupNotice(message,kind='success'){
 const node=$('importToast');node.textContent=message;node.dataset.kind=kind;node.classList.add('visible');
 clearTimeout(popupNotice.id);popupNotice.id=setTimeout(()=>node.classList.remove('visible'),6500);
}
function mappingDialog(payload){
 const columns=payload.columns||[];
 const guessed=payload.suggested||{};
 const preview=payload.preview||[];
 const dialog=$('columnDialog');
 $('mappingReason').textContent=lang==='vi'?(payload.error||t('mappingHint')):t(payload.code==='DATE_ORDER_REQUIRED'?'errorDate':'mappingHint');
 const fields=['timestamp','open','high','low','close','volume'];
 for(const field of fields){
  const select=$('col_'+field);select.replaceChildren();
  const empty=document.createElement('option');empty.value='';empty.textContent=t(field==='volume'?'noVolume':'chooseColumn');select.appendChild(empty);
  for(let i=0;i<columns.length;i++){
   const opt=document.createElement('option');opt.value=String(i);opt.textContent=(i+1)+'. '+(columns[i]||t('unnamedColumn'));select.appendChild(opt);
  }
  if(field==='timestamp'&&columns.length>5){
   for(let i=0;i<Math.min(3,columns.length-1);i++){
    const opt=document.createElement('option');opt.value=i+'+'+(i+1);opt.textContent=(i+1)+'+'+(i+2)+'. '+t('dateAndTime');select.appendChild(opt);
   }
  }
  if(guessed[field]!==undefined)select.value=String(guessed[field]);
 }
 const th=$('columnPreview');th.replaceChildren();
 const body=document.createElement('tbody');
 for(const row of preview.slice(0,3)){
  const tr=document.createElement('tr');for(const cell of row.slice(0,10)){const td=document.createElement('td');td.textContent=String(cell);tr.appendChild(td);}body.appendChild(tr);
 }
 th.appendChild(body);
 if(payload.code==='DATE_ORDER_REQUIRED'){$('dateOrder').value='DMY';}
 dialog.showModal();
}
async function importFile(file, mapping=null, dateOrder='auto'){
 if(!file)return;
 $('uploadData').disabled=true;
 try{
  const q=new URLSearchParams({filename:file.name, label:file.name.replace(/\.[^.]+$/, ''),date_order:dateOrder});
  if(mapping)q.set('mapping',JSON.stringify(mapping));
  const payload=await apiJSON('/api/import?'+q.toString(),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
  fileWaiting=null;$('columnDialog').open&&$('columnDialog').close();
  await syncDatasetList(payload.dataset.id);
  loadDataset(payload,0);
  popupNotice(t('imported',{name:file.name,count:payload.meta.rows,volume:t(payload.meta.volume_present?'volumeYes':'volumeNo')}));
  if(payload.meta.gaps)popupNotice(t('gapsWarning',{count:payload.meta.rows,gaps:payload.meta.gaps}),'warning');
 }catch(err){
  if(err.payload&&['NEEDS_MAPPING','DATE_ORDER_REQUIRED'].includes(err.payload.code)){
   fileWaiting=file;mappingDialog(err.payload);
  }else{
   const msg=t('uploadFailed',{name:file.name,message:I.serverError(err,lang)});
   setError(msg);
  }
 }finally{$('uploadData').disabled=false;}
}
let tipShown=null,synced=null;   // synced: the candle another chart's crosshair points at (layout.js), shown while no pointer is on this one
const candleUnder=({x,y})=>{const i=Math.floor((x-geo.left)/geo.step)+geo.first;return y<geo.top||y>geo.bottom||i<geo.first||i>=geo.first+geo.count||!candleOf(i)?null:i;};
// The candle in a slot: a closed one up to the cursor, or the forming one the live chart draws after the newest (the values on screen, never analysed).
const ghostShown=()=>candles.length>0&&viewSpan(current).ghost;
const candleOf=i=>i===null?null:i<=current?candles[i]||null:i===current+1&&ghostShown()?livePartial:null;
function leaveChart(){hover=pointer=null;$('tooltip').classList.add('hidden');}
// Every frame: the chart may have moved, or a candle may have been corrected, under a pointer that rests.
function refreshHover(){
 if(!pointer||!geo)return;
 const i=candleUnder(pointer);
 hover=i;updateInspected();                    // also for the same candle: the running one changes with every tick
 updateTooltip();
}
function fillTooltip(i){
 const c=candleOf(i),tip=$('tooltip');
 if(tipShown?.c!==c||tipShown.lang!==lang||tipShown.k!==clock()){tipShown={c,lang,k:clock()};tip.innerHTML='<header class="mono">'+escaped(stamp(c.time))+'</header><div class="tip-rows"><span>'+escaped(t('tooltipOpen'))+'</span><b class="mono">'+dataPrice(c.open)+'</b><span>'+escaped(t('tooltipHigh'))+'</span><b class="mono">'+dataPrice(c.high)+'</b><span>'+escaped(t('tooltipLow'))+'</span><b class="mono">'+dataPrice(c.low)+'</b><span>'+escaped(t('tooltipClose'))+'</span><b class="mono">'+dataPrice(c.close)+'</b>'+(c.volume===null||c.volume===undefined?'':'<span>'+escaped(t('tooltipVolume'))+'</span><b class="mono">'+volumeText(c.volume)+'</b>')+'</div>';}
}
function updateTooltip(){
 const i=pointer?hover:synced;
 if(!geo||!candleOf(i)){$('tooltip').classList.add('hidden');return;}
 const tip=$('tooltip');fillTooltip(i);                            // measured once per candle, not on every move
 tip.classList.toggle('synced',!pointer);
 if(!pointer)return placeSynced(tip,i);
 tip.classList.remove('hidden');if(!tipShown.w){setStyle(tip,'left','0px');tipShown.w=tip.offsetWidth;}
 const at=geo.tip(pointer,tipShown.w||180);setStyle(tip,'left',at.x+'px');setStyle(tip,'top',at.y+'px');
}
// Where the box of the pointer goes (drawings.js asks too): left of the pointer where it would reach the price axis; in a chart too
// narrow for either side, up to the axis.
function tipAt(p,w){
 const end=geo.left+geo.innerW,to=p.x+15,back=p.x-15-w;
 return {x:Math.max(8,to+w<=end?to:back>=8?back:Math.min(to,end-w)),y:Math.max(8,Math.min(geo.h-205,p.y-53))};
}
// The synced box stands beside its candle; in a chart too narrow for that, above or below it. Never outside the chart.
function placeSynced(tip,i){
 setStyle(tip,'left','0px');tip.classList.remove('hidden');     // measured away from the right edge
 const c=candleOf(i),w=tip.offsetWidth,h=tip.offsetHeight,x=geo.xAt(i),gap=geo.step/2+8,clamp=(v,max)=>Math.max(8,Math.min(max-8,v));
 let left=x+gap,top=clamp(geo.yAt(c.high)-20,geo.bottom+8-h);   // above the time tag of the sync line
 if(left+w>geo.left+geo.innerW&&x-gap-w>=8||left+w>geo.w-8)left=x-gap-w;   // level badges and axis prices stay readable
 if(left<8){
  const above=geo.yAt(c.high)-8-h,below=geo.yAt(c.low)+8;
  if(above>=8){left=clamp(x-w/2,geo.w-w);top=above;}
  else if(below+h<=geo.h-8){left=clamp(x-w/2,geo.w-w);top=below;}
  else left=x>geo.w/2?8:geo.w-w-8;
 }
 setStyle(tip,'left',left+'px');setStyle(tip,'top',top+'px');
}
$('play').addEventListener('click',()=>{if(playing){stop();return;}if(current>=candles.length-1)stepTo(0,{animate:false});setPlaying(true);});
$('restart').addEventListener('click',()=>{stop();stepTo(0);});
$('prev').addEventListener('click',()=>{stop();stepTo(current-1);});
$('next').addEventListener('click',()=>{stop();stepTo(current+1,{next:true});});
$('scrubber').addEventListener('input',e=>{stop();stepTo(Number(e.target.value),{animate:true});});
$('speed').addEventListener('change',e=>{speed=Number(e.target.value)||1;acc=0;lastFrame=0;if(playing)schedule();});
const LAYER_BUTTONS=[['toggleInside','inside'],['toggleRaw','raw'],['toggleReversal','reversal']];
function syncLayerButtons(){
 for(const [id,property] of LAYER_BUTTONS)$(id).setAttribute('aria-pressed',String(!!layers[property]));
 if(analysis)updateFeed(false);schedule();
}
for(const [id,property] of LAYER_BUTTONS)$(id).addEventListener('click',()=>P.set(property,!layers[property]));
P.onChange(syncLayerButtons);syncLayerButtons();
$('events').addEventListener('click',event=>{const row=event.target.closest('[data-candle]');if(!row)return;stop();stepTo(Number(row.dataset.candle),{animate:true,flash:true});});
$('csvFile').addEventListener('change',evt=>{
 const file=evt.target.files?.[0];evt.target.value='';if(file)importFile(file);
});
$('uploadData').addEventListener('click',()=>$('csvFile').click());
$('datasetSelect').addEventListener('change',e=>switchDataset(e.target.value));
$('removeData').addEventListener('click',async()=>{
 if(!datasetId||baseId().endsWith('-sample'))return;
 if(!window.confirm(t('confirmRemove')))return;
 try{await apiJSON('/api/datasets/'+encodeURIComponent(baseId()),{method:'DELETE'});await syncDatasetList('btcusd-sample');await switchDataset('btcusd-sample',15);popupNotice(t('importRemoved'));}
 catch(err){setError(err.message);}
});
// Share a point-in-time, closed-candle analysis report. No future candle data.
$('exportAudit').addEventListener('click',()=>{
 if(!candles.length||!analysis)return;
 const a=analysis.advanced,info={
  format:'msas-replay-snapshot-v2', analysis_version:'market_structure_advanced_v1_3',
  exported_at:new Date().toISOString(), offline:!!window.MSASOfflineAPI, market_data_source:source,
  dataset:datasetDetails?.dataset||null, metadata:datasetDetails?.meta||null,
  warnings:datasetDetails?.warnings||[], last_closed_index:current,
  last_closed_time:candles[current].time,
  candles:candles.slice(0,current+1),
  main:a.external, internal:a.internal, mss:a.mss, cisd:a.cisd, roleChanges:a.roleChanges,
  acceptedSwings:analysis.confirmed,events:analysis.events,
  fvgs:a.fvgs,   // RAW ledger (audit); the display decision per zone is in fvg_projection
  fvg_projection:(p=>({version:p.version,policy:p.policy,scopeKey:p.scopeKey,cursor:p.cursor,activeLeg:p.leg,visibleIds:p.visible.map(z=>z.id),counts:p.counts,decisions:p.decisions}))(fvgProjection()),
  reversal_projection:(p=>({version:p.version,policy:p.policy,scopeKey:p.scopeKey,cursor:p.cursor,activeId:p.active?p.active.id:null,anchor:p.anchor,superseded:p.superseded,rejected:p.rejected,counts:p.counts}))(reversalProjection()),
  structure_policy:(c=>({id:'fb3-pullback-delta-v1',deltaMin:c.deltaMin,deltaMax:c.deltaMax,deltaMinPct:P.structure?P.structure.get().minPct:20,deltaMaxPct:P.structure?P.structure.get().maxPct:40,
                         isDefault:P.structure?P.structure.isDefault():true,insideBarGate:'fb3-inside-bar-gate-v1'}))(a.policy),
  pullback:a.external.pullback||null,mss_pending:a.mss.pending||null,
  policy:{source:'ADV S3-14 + REV S3-8',majorSelection:'provisional',mssTolerance:0,noLookahead:true,
          majorSlot:'fb2-major-slot-v1: only confirmed S+; B, C and Internal are audit-only',fvgDisplay:'feedback2_candidate_v1 (PROPOSED, not owner-approved)'},
  note:'Replay pattern assessment. No financial advice; Main/Internal rules are provisional.'
 };
 const blob=new Blob([JSON.stringify(info,null,2)],{type:'application/json;charset=utf-8'});
 const url=URL.createObjectURL(blob);const link=document.createElement('a');
 link.href=url;link.download='MSAS_'+String(datasetId).replace(/[^a-z0-9_-]/gi,'_')+'_bar'+(current+1)+'.json';
 document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
 popupNotice(t('exportDone'));
});
$('helpData').addEventListener('click',()=>{$('helpDialog').showModal();});
$('closeHelp').addEventListener('click',()=>{$('helpDialog').close();});
$('cancelMap').addEventListener('click',()=>{$('columnDialog').close();fileWaiting=null;});
$('mappingForm').addEventListener('submit',event=>{
 event.preventDefault();
 const mapping={};for(const field of ['timestamp','open','high','low','close','volume']){const value=$('col_'+field).value;if(value)mapping[field]=value;}
 if(['timestamp','open','high','low','close'].some(k=>mapping[k]===undefined)){ $('mappingReason').textContent=t('mappingMissing');return; }
 $('columnDialog').close();if(fileWaiting)importFile(fileWaiting,mapping,$('dateOrder').value);
});
const chartBox=$('chartBox');
chartBox.addEventListener('dragover',evt=>{if([...evt.dataTransfer?.types||[]].includes('Files')){evt.preventDefault();chartBox.classList.add('dropping');}});
chartBox.addEventListener('dragleave',()=>chartBox.classList.remove('dropping'));
chartBox.addEventListener('drop',evt=>{evt.preventDefault();chartBox.classList.remove('dropping');const file=evt.dataTransfer?.files?.[0];if(file)importFile(file);});
// Zoom (wheel, pinch, keys) and pan (drag, touch, horizontal wheel). Pointer Events cover mouse, pen and touch.
const MIN_BARS=8,MAX_BARS=200;
const localX=clientX=>clientX-$('chart').getBoundingClientRect().left;
// next = requested bar count (float). With the view panned into history the candle under the cursor stays put
// (TradingView behaviour); otherwise the right edge (newest revealed candle) stays put.
function setZoom(next,anchorX){
 if(!geo||!candles.length)return;
 const old=visibleBars;zoomF=Math.max(MIN_BARS,Math.min(Math.max(MAX_BARS,visibleBars),next));   // a synced view may already be wider than the user's own limit
 const nb=Math.round(zoomF);if(nb===old)return;
 if((viewRight!==null||ahead)&&anchorX!=null){
  const x=Math.max(geo.left,Math.min(geo.left+geo.innerW,anchorX)),c=geo.first+(x-geo.left)/geo.step-.5;
  visibleBars=nb;
  const first=c-(x-geo.left)/(geo.innerW/nb)+.5,right=Math.round(first+nb-1);
  setEdge(liveMode&&viewRight===null?Math.max(current,right):right);
 }else{
  visibleBars=nb;
  setEdge(rightEdge());
 }
 schedule();
}
// Move the right edge by `shift` slots: replay keeps the cursor and only moves the window; a live series moves
// its (replay) cursor, so a pan never reveals candles that are not closed yet. Past the newest candle there is only empty time.
function panTo(right){
 if(liveMode){stop();if(Math.max(0,Math.min(candles.length-1,right))!==current)stepTo(right,{animate:false});right=Math.max(current,right);}
 setEdge(right);
 schedule();
}
$('chart').addEventListener('wheel',evt=>{
 noteInput(evt);if(!candles.length||!geo)return;

 evt.preventDefault();
 const unit=evt.deltaMode===1?16:evt.deltaMode===2?400:1;
 if(inAxis(evt)){   // over the price axis the wheel scales the price range around the price under the pointer
  const py=evt.clientY-$('chart').getBoundingClientRect().top,R=geo.max-geo.min,price=geo.max-(py-geo.top)/geo.innerH*R,frac=(price-geo.min)/R;
  const R2=R*Math.exp(Math.max(-400,Math.min(400,evt.deltaY*unit))*(evt.ctrlKey?.01:.002));
  setYRange(price-frac*R2,price-frac*R2+R2,autoSpan());return;
 }
 if(Math.abs(evt.deltaX)>Math.abs(evt.deltaY)&&!evt.ctrlKey){   // horizontal scroll pans
  panTo(rightEdge()+Math.round(evt.deltaX*unit/geo.step));return;
 }
 const dy=Math.max(-400,Math.min(400,evt.deltaY*unit));
 // Proportional zoom: one mouse notch (100 px) is about 20 %, a trackpad pinch (ctrl+wheel) is finer-grained.
 setZoom(zoomF*Math.exp(dy*(evt.ctrlKey?.01:.002)),localX(evt.clientX));
},{passive:false});
// ---- price viewport: vertical pan, price-axis scaling, reset (UI-03) ---------------------------------------------------------------
// A drag in the plot pans X and Y together, a drag on the price axis (or the wheel over it) scales the price range. Both switch the
// chart to a MANUAL price range that survives live ticks, closed bars, overlay re-renders and resizes. Auto Scale / R / double-click on
// the axis restore the automatic scale ONLY; Go to Live / End restore the time window ONLY. No drag ever moves the replay cursor.
const contextKey=()=>[datasetId,datasetDetails?.meta?.timeframe||'',datasetDetails?.meta?.symbol||'',datasetDetails?.meta?.provider||'',liveMode?'live':'replay'].join('|');
const inAxis=evt=>{const r=$('chart').getBoundingClientRect(),x=evt.clientX-r.left;return !!geo&&x>geo.left+geo.innerW&&x<=r.width;};
const inCandles=x=>!!geo&&x>=geo.left&&x<=geo.left+geo.innerW;
const autoSpan=()=>{const a=rangeFor(current);return Math.max(1e-9,a.max-a.min);};
function setYRange(lo,hi,auto){
 const mid=(lo+hi)/2,span=Math.max(auto/400,Math.min(auto*400,hi-lo));
 yManual={min:mid-span/2,max:mid+span/2};syncYUi();schedule();
}
function resetY(){yManual=null;transition=null;syncYUi();schedule();}
function syncYUi(){$('autoScale').setAttribute('aria-pressed',String(!yManual));}
const panGesture=(x,y)=>({mode:'pan',x,y,right:rightEdge(),min:geo.min,max:geo.max,auto:autoSpan(),shift:0,yOn:false});
function panFrom(g,clientX,clientY){
 if(!geo)return;
 if(Math.abs(clientX-g.x)>4||Math.abs(clientY-g.y)>4)g.moved=true;   // a click that jitters a few pixels moves nothing
 if(!g.moved)return;
 const shift=Math.round((g.x-clientX)/geo.step);
 if(shift!==g.shift){g.shift=shift;panTo(g.right+shift);}          // time only; a pure vertical drag never reaches panTo / stepTo
 if(Math.abs(clientY-g.y)>4)g.yOn=true;                              // latched: the price follows the pointer from the start point
 if(g.yOn){const d=(clientY-g.y)/geo.innerH*(g.max-g.min);setYRange(g.min+d,g.max+d,g.auto);}
}
// Dragging the price axis down stretches the scale (taller candles), up compresses it; the centre price stays put.
function scaleFrom(g,clientY){
 const dy=clientY-g.y;if(!g.engaged&&Math.abs(dy)<1)return;
 g.engaged=true;
 const mid=(g.min+g.max)/2,half=(g.max-g.min)/2*Math.exp(-dy*.006);
 setYRange(mid-half,mid+half,g.auto);
}
function setCursor(evt){const el=$('chart'),c=(gesture?gesture.mode==='yscale':inAxis(evt))?'ns-resize':'';if(el.style.cursor!==c)el.style.cursor=c;}
const pinchPair=()=>{const [a,b]=[...pointers.values()];return {d:Math.hypot(a.x-b.x,a.y-b.y)||1,mid:(a.x+b.x)/2};};
$('chart').addEventListener('pointerdown',evt=>{
 noteInput(evt);
 if(!geo||(evt.pointerType==='mouse'&&evt.button!==0))return;
 if(evt.pointerType!=='mouse'){leaveChart();paintCrosshair();}   // a finger covers what it points at
 pointers.set(evt.pointerId,{x:evt.clientX,y:evt.clientY});
 try{$('chart').setPointerCapture(evt.pointerId);}catch(_){}
 if(pointers.size===1){
  if(inAxis(evt))gesture={mode:'yscale',y:evt.clientY,min:geo.min,max:geo.max,auto:autoSpan(),engaged:false};
  else gesture=panGesture(evt.clientX,evt.clientY);
 }
 else if(pointers.size===2){gesture={mode:'pinch',dist:pinchPair().d,zoom:zoomF};}
 setCursor(evt);
});
$('chart').addEventListener('pointermove',evt=>{
 const p=pointers.get(evt.pointerId);if(!p||!gesture)return;
 if(evt.pointerType==='mouse'&&!evt.buttons){endPointer(evt);return;}   // a lost button-up (released outside the window) must not leave the chart captured
 noteInput(evt);p.x=evt.clientX;p.y=evt.clientY;
 if(gesture.mode==='pinch'&&pointers.size>=2){const q=pinchPair();setZoom(gesture.zoom*gesture.dist/q.d,localX(q.mid));}
 else if(gesture.mode==='pan'&&pointers.size===1)panFrom(gesture,evt.clientX,evt.clientY);
 else if(gesture.mode==='yscale'&&pointers.size===1)scaleFrom(gesture,evt.clientY);
});
function endPointer(evt){
 if(!pointers.delete(evt.pointerId))return;
 if(pointers.size===1){const [p]=[...pointers.values()];gesture={...panGesture(p.x,p.y),moved:true};}   // pinch -> pan without a jump
 else if(!pointers.size){gesture=null;$('chart').style.cursor='';}
}
$('chart').addEventListener('pointerup',endPointer);
$('chart').addEventListener('pointercancel',endPointer);
$('chart').addEventListener('lostpointercapture',endPointer);
window.addEventListener('blur',()=>{pointers.clear();gesture=null;$('chart').style.cursor='';});
function returnLive(){
 viewRight=null;ahead=0;
 if(liveMode){stop();stepTo(candles.length-1,{animate:false});}
 else schedule();
}
$('chart').addEventListener('dblclick',evt=>{if(inAxis(evt))resetY();});   // axis: Auto Scale. A left click in the plot does nothing (Feedback 5, F2)
$('followLive').addEventListener('click',returnLive);
$('autoScale').addEventListener('click',resetY);
$('goLive').addEventListener('click',returnLive);
let followShown=null;
function syncFollow(){
 const away=ahead>0||(viewRight!==null&&viewRight<current)||(liveMode&&current<candles.length-1);
 const label=t(liveMode?'followLive':'followLatest');
 if(away!==followShown||$('followLive').textContent!==label){followShown=away;$('followLive').hidden=!away;$('followLive').textContent=label;$('followLive').title=t('followTitle');}
 const key=liveMode?'goLive':'goLatest',b=$('goLive');
 const lb=b.querySelector('.lbl')||b;if(lb.dataset.i18n!==key){lb.dataset.i18n=key;lb.textContent=t(key);}
 b.setAttribute('aria-pressed',String(!away));
}
$('chart').addEventListener('mousemove',evt=>{
 setCursor(evt);
 if(!geo||!crosshairOn)return;const r=$('chart').getBoundingClientRect();pointer={x:evt.clientX-r.left,y:evt.clientY-r.top};hover=candleUnder(pointer);
 updateTooltip();
 updateInspected();paintCrosshair();
});
$('chart').addEventListener('mouseleave',()=>{if(!gesture)$('chart').style.cursor='';leaveChart();if(candles.length){updateInspected();paintCrosshair();}});
window.addEventListener('resize',schedule);
// The chart box changes size without a window resize (panel collapse, layout breakpoints).
if(window.ResizeObserver)new ResizeObserver(schedule).observe($('chartBox'));
// Collapsible notification panel: the chart takes the freed width; new events while hidden show as a badge.
var feedSeen=null;   // var: updateFeed may run before this line during boot
function feedBadge(count){
 const collapsed=document.body.classList.contains('feed-collapsed'),badge=$('feedBadge');
 if(!collapsed||feedSeen===null||count<=feedSeen){if(!collapsed)feedSeen=count;else if(feedSeen===null||count<feedSeen)feedSeen=count;badge.hidden=true;return;}
 badge.hidden=false;badge.textContent=String(count-feedSeen);badge.title=t('feedNew',{count:count-feedSeen});
}
function setFeedCollapsed(collapsed){
 if(PANE2)collapsed=true;
 document.body.classList.toggle('feed-collapsed',collapsed);
 const b=$('feedToggle'),label=t(collapsed?'feedShow':'feedHide');
 b.setAttribute('aria-expanded',String(!collapsed));b.title=label;b.setAttribute('aria-label',label);
 const rt=$('railToggle');rt.setAttribute('aria-expanded',String(!collapsed));rt.setAttribute('aria-pressed',String(!collapsed));
 if(!collapsed)$('feedBadge').hidden=true;
 if(!PANE2)try{localStorage.setItem('msas.feedCollapsed',collapsed?'1':'0');}catch(_){}
 schedule();
}
$('feedToggle').addEventListener('click',()=>setFeedCollapsed(!document.body.classList.contains('feed-collapsed')));
$('languageSelect').addEventListener('change',()=>queueMicrotask(()=>setFeedCollapsed(document.body.classList.contains('feed-collapsed'))));
try{const stored=localStorage.getItem('msas.feedCollapsed');setFeedCollapsed(stored===null?innerWidth<=840:stored==='1');}catch(_){setFeedCollapsed(false);}
// ---- Slate Atelier shell: mode control, chart tools, layers popover, rail / sheet, replay dock ---------------------------------------------
// Presentation over EXISTING behaviour only (no Historical mode): LIVE = follow the live series (returnLive / open the first live source),
// REPLAY = step back from the live head (offline datasets are always replays). Nothing here analyses or mutates candles.
let crosshairOn=true;
const liveAvailable=()=>!!$('liveProvider')||!!document.querySelector('#datasetSelect option[value^="live:"]');
function syncShell(){
 const atHead=current===candles.length-1,live=liveMode&&atHead,sw=$('modeSwitch');
 const L=$('modeLive'),R=$('modeReplay');
 if(L.getAttribute('aria-pressed')!==String(live)){L.setAttribute('aria-pressed',String(live));R.setAttribute('aria-pressed',String(!live));}
 sw.dataset.mode=live?'live':'replay';
 const canLive=liveMode||liveAvailable();if(L.disabled===canLive)L.disabled=!canLive;
 const dock=$('replayDock'),showDock=!live;if(dock.hidden===showDock)dock.hidden=!showDock;
 document.body.dataset.mode=live?'live':'replay';
 const ds=$('datasetSelect');if(ds.selectedOptions[0]&&ds.title!==ds.selectedOptions[0].textContent)ds.title=ds.selectedOptions[0].textContent;
}
$('modeLive').addEventListener('click',()=>{
 if(liveMode){returnLive();return;}
 const opt=document.querySelector('#datasetSelect option[value^="live:"]');
 if(opt){$('datasetSelect').value=opt.value;$('datasetSelect').dispatchEvent(new Event('change'));}
 else $('liveOpen')?.click();
});
$('modeReplay').addEventListener('click',()=>{if(liveMode&&current===candles.length-1&&current>0){stop();stepTo(current-1,{animate:false});}});
$('toolCrosshair').addEventListener('click',()=>setCrosshair(!crosshairOn));
function setCrosshair(on){
 crosshairOn=on;$('toolCrosshair').setAttribute('aria-pressed',String(on));
 if(!on){leaveChart();updateTop();}schedule();
}
$('toolPan').addEventListener('click',()=>window.MSASDraw?.setTool?.('cursor'));
new MutationObserver(()=>$('toolPan').setAttribute('aria-pressed',String(!document.body.classList.contains('drawing-active')))).observe(document.body,{attributes:true,attributeFilter:['class']});
$('zoomIn').addEventListener('click',()=>setZoom(zoomF/1.25,null));
$('zoomOut').addEventListener('click',()=>setZoom(zoomF*1.25,null));
// Layers: inline on a wide screen, a popover below 840 px (the button is hidden by CSS above that).
function setLayersMenu(open){const b=$('layersMenu');b.setAttribute('aria-expanded',String(open));$('overlaybar').classList.toggle('layers-open',open);}
$('layersMenu').addEventListener('click',e=>{e.stopPropagation();setLayersMenu($('layersMenu').getAttribute('aria-expanded')!=='true');});
document.addEventListener('click',e=>{if($('layersMenu').getAttribute('aria-expanded')==='true'&&!e.target.closest('#layersPanel'))setLayersMenu(false);});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('layersMenu').getAttribute('aria-expanded')==='true'){setLayersMenu(false);$('layersMenu').focus();}});
// Event stream rail: right column on a wide screen, bottom sheet at <=840 px. Expanded state is remembered; a narrow screen starts collapsed.
$('railToggle').addEventListener('click',()=>$('feedToggle').click());
$('auditSection').addEventListener('toggle',()=>{auditKey='';if(analysis)renderAudit(analysis.advanced.events);});
$('fvgSection').addEventListener('toggle',()=>{$('fvgSection').dataset.key='';if(analysis)renderFvgPanel();});
$('fvgList').addEventListener('click',event=>{const row=event.target.closest('[data-candle]');if(!row)return;stop();stepTo(Number(row.dataset.candle),{animate:true,flash:true});});
$('auditList').addEventListener('click',event=>{const row=event.target.closest('[data-candle]');if(!row)return;stop();stepTo(Number(row.dataset.candle),{animate:true,flash:true});});
for(const id of ['errorbox','feedState'])new MutationObserver(syncPinned).observe($(id),{attributes:true,childList:true,characterData:true,subtree:true});
document.addEventListener('visibilitychange',()=>{if(document.hidden&&playing)stop();});
document.addEventListener('keydown',evt=>{
 if(['INPUT','TEXTAREA','SELECT','BUTTON'].includes(document.activeElement?.tagName))return;
 if(evt.ctrlKey||evt.metaKey||evt.altKey){/* browser / tool shortcuts */}
 else if(evt.key==='+'||evt.key==='='){evt.preventDefault();setZoom(zoomF/1.25,null);}
 else if(evt.key==='-'||evt.key==='_'){evt.preventDefault();setZoom(zoomF*1.25,null);}
 else if(evt.key==='End'){evt.preventDefault();returnLive();}
 else if(evt.key==='r'||evt.key==='R'){evt.preventDefault();resetY();}else if(evt.key==='e'||evt.key==='E'){evt.preventDefault();$('feedToggle').click();}else if(evt.key==='c'||evt.key==='C'){evt.preventDefault();setCrosshair(!crosshairOn);}
 else if(evt.key==='ArrowLeft'){evt.preventDefault();stop();stepTo(current-1);}else if(evt.key==='ArrowRight'){evt.preventDefault();stop();stepTo(current+1,{next:true});}else if(evt.key===' '){evt.preventDefault();$('play').click();}else if(evt.key.toLowerCase()==='u'&&!evt.ctrlKey&&!evt.metaKey){$('csvFile').click();}
});
$('languageSelect').addEventListener('change',e=>setLanguage(e.target.value));
// ---- two charts on one screen (static/layout.js) and local higher timeframes (static/resample.js) -----------------------------------------------
// `basePayload` is the dataset as stored; `frameWanted` the higher timeframe the user chose for it. `held`: another chart's replay cursor holds this
// live chart at a moment in the past, so its forming candle and newer closed candles stay out of sight until the user moves it or sync ends.
const RS=window.MSASResample;
// `early`: the replay moment (an instant) while NO candle of this chart had closed yet; layout.js covers the chart then, and it gives no time away.
let basePayload=null,frameWanted=null,held=false,early=null;
const baseId=()=>datasetDetails?.dataset?.base_id||datasetId;
function framed(payload){
 basePayload=payload;if(!frameWanted)return payload;
 const p=RS.resample(payload,frameWanted);if(!p)frameWanted=null;
 return p||payload;
}
// The user named the zone of a dataset that has none (Settings): the same candles, other labels.
MT.onChange(()=>{
 if(!candles.length)return;
 eventTexts=new WeakMap();pullbackShown=null;resetLists();showEnds();updateTop();updateFeed(false);schedule();
});
const paneTimes=()=>RS.times(candles,RS.stepOf(datasetDetails));
const pane={
 /** The forming candle this live chart draws after its newest closed one: {open, close} instants, or null. */
 forming(){const p=ghostShown()&&RS.parseTime(livePartial.time);return p?{open:p.ms,close:p.ms+RS.stepOf(datasetDetails)}:null;},
 at:candleOf,
 mark(i){if(i===null&&synced===null)return;synced=i;updateInspected();updateTooltip();},
 info(){
  const m=datasetDetails.meta||{},tm=paneTimes();
  return {id:liveMode?datasetId.split(':').slice(0,3).join(':'):baseId(),tf:m.interval_seconds===604800?'W1':m.timeframe||'OHLC',
   base:liveMode?'live':baseId(),known:liveMode||tm.offset!==null,zone:m.timezone||null,step:RS.stepOf(datasetDetails),live:liveMode};
 },
 geo:()=>geo,candles:()=>candles,cursor:()=>current,early:()=>early,times:paneTimes,base:()=>basePayload,stamp,derived:()=>datasetDetails.meta?.derived||null,refreshList:()=>syncDatasetList(),
 view(){   // the edges of the window and the replay cursor, as instants; `to` is past the cursor when slots right of it are empty
  if(!candles.length)return null;
  const sp=viewSpan(current),tm=paneTimes(),end=sp.first+sp.count-1,i=pane.info();
  return {from:tm.open[sp.first],to:end>current?pane.edge(end-current):tm.close[end],cursor:early??tm.close[current],slots:sp.count,step:i.step,ahead,base:i.base,known:i.known,
   live:liveMode&&!held&&viewRight===null&&current===candles.length-1};
 },
 /** The instant at which the slot `k` after the cursor candle ends, on the time axis of the empty space (it skips the weekend the series closes on). */
 edge(k){
  const tm=paneTimes(),step=RS.stepOf(datasetDetails);
  return step>0?tm.open[current]+RS.future(candles,step,current).open(k)+step:tm.close[current]+k*(tm.close[current]-tm.open[0])/(current+1);
 },
 seek({cursor,right,count,moment=null}){   // `right` may lie past the cursor (empty future space) or before it (a replay panned back)
  stop();early=null;if(count)visibleBars=zoomF=count;
  if(cursor!==current)stepTo(cursor,{animate:false});
  early=moment;setEdge(right,true);
  if(liveMode){held=true;livePartial=null;}
  updateTop();schedule();
 },
 follow(count,slots=0){if(count)visibleBars=zoomF=count;returnLive();if(slots)setEdge(current+slots,true);},
 place(index){stepTo(index,{animate:false});},
 release(){held=false;if(early!==null){early=null;popupNotice(t('frameAhead',{tf:pane.info().tf}),'warning');}},   // the chart is uncovered: it shows its first candle
 // Same instrument: only the timeframe changes and the replay stays at the last candle closed by the current moment.
 openFrame(tf){
  if(liveMode||!basePayload)return;
  const at=early??paneTimes().close[current],hold=!!window.MSASLayout?.holds();frameWanted=tf;
  const p=framed(basePayload),i=RS.lastAtOrBefore(RS.times(p.candles,RS.stepOf(p)).close,at);
  loadDataset(basePayload,Math.max(0,i),i<0&&hold?at:null);
  if(i<0&&!hold)popupNotice(t('frameAhead',{tf}),'warning');
 },
 async open(id,tf,index=0){
  if(id.startsWith('live:')){window.MSASLive?.add(id.slice(5)+':'+tf);await switchDataset(id+':'+tf);return liveMode&&datasetId===id+':'+tf||!!window.MSASLive?.status().blocked;}
  if(!liveMode&&id===baseId()&&basePayload){pane.openFrame(tf);return true;}
  frameWanted=tf;await switchDataset(id,index);
  return !liveMode&&baseId()===id;
 }
};
// Narrow surface for static/live_controller.js. Live candles enter ONLY via
// appendClosed (one CLOSED candle at a time, exact next index). Cached analyses
// of earlier prefixes are kept untouched: a new candle never changes the past.
window.MSASStudio={
 pane,
 returnLive,resetAutoScale:resetY,
 redraw(){schedule();},
 // Bring the slot `slots` after the newest candle into view. Out of reach (the candles would leave the screen) or in a replay: no move.
 showFuture(slots){
  if(liveMode&&current<candles.length-1)stepTo(candles.length-1,{animate:false});
  if(current<candles.length-1||slots>reach())return false;
  setEdge(current+Math.max(ahead,slots+2));schedule();return true;
 },
 load(payload){
  const same=liveMode&&(datasetDetails.meta.series_key||datasetDetails.meta.lineage_id)===(payload.meta.series_key||payload.meta.lineage_id);
  const oldTime=same&&(held||current<candles.length-1)?candles[current].time:null;
  const space=same&&!oldTime&&viewRight===null?ahead:0;                  // reading the future space at the newest candle
  const hold=oldTime&&held?{at:early??paneTimes().close[current],right:viewRight===null?ahead:viewRight-current}:null;
  // Another timeframe of the instrument that is read in the past: the last candle closed by the same moment, known before the view is given away.
  const name=id=>String(id).split(':').slice(0,3).join(':');
  if(liveMode&&!same&&name(datasetId)===name(payload.dataset.id)&&(held||early!==null||current<candles.length-1)){
   const at=early??paneTimes().close[current],i=RS.lastAtOrBefore(RS.times(payload.candles,RS.stepOf(payload)).close,at),synced=!!window.MSASLayout?.holds();
   loadDataset(payload,Math.max(0,i),i<0&&synced?at:null,synced);
   if(i<0&&!synced)popupNotice(t('frameAhead',{tf:pane.info().tf}),'warning');
   return;
  }
  loadDataset(payload);
  let index=oldTime?candles.findIndex(c=>c.time===oldTime):-1;
  if(hold){                                                              // a reconnect is not a move: the other chart still holds this one
   if(index<0)index=RS.lastAtOrBefore(paneTimes().close,hold.at);
   pane.seek({cursor:Math.max(0,index),right:Math.max(0,index)+hold.right,moment:index<0||hold.at<paneTimes().close[0]?hold.at:null});
  }else if(index>=0)stepTo(index,{animate:false});
  else if(space)setEdge(current+space);
 },
 isLive(){return liveMode;},
 sourceInfo(){
  const m=datasetDetails?.meta||{},k=(window.MSASLive?.status().key||'').split(':'),sel=$('datasetSelect');
  return {live:liveMode,datasetId,name:sel.selectedOptions[0]?.textContent||source||'',provider:m.provider||k[0]||'',symbol:m.symbol||k[1]||'',timeframe:m.timeframe||k[2]||'',rows:candles.length,
   base:baseId(),zone:m.timezone||'',zoneOpen:!!candles.length&&!MT.clock(m,candles[0].time).known};
 },
 datasetId(){return datasetId;},
 t, lang:()=>lang, setError, popupNotice, serverError:err=>I.serverError(err,lang),
 appendClosed(c){
  if(!liveMode)return 'ignored';
  if(!Number.isInteger(c?.index)||c.index<0)return 'resync';
  if(c.index<candles.length)return ['time','open','high','low','close','volume','revision'].every(k=>candles[c.index][k]===c[k])?'duplicate':'resync';
  if(!(c.time>candles.at(-1).time))return 'resync';
  if(c.index>candles.length)return 'resync';
  for(const k of ['open','high','low','close'])if(!Number.isFinite(c[k]))return 'resync';
  const follow=current===candles.length-1&&!held;
  candles.push(c);headAnalysis=stream.append(c);
  if(livePartial&&!runs(livePartial,null))livePartial=null;
  datasetDetails.meta.rows=candles.length;datasetDetails.meta.last_time=c.time;
  $('scrubber').max=String(candles.length-1);$('lastTime').textContent=time(c.time);
  if(follow)stepTo(candles.length-1,{animate:false,flash:true,keepPointer:true});
  else{
   // A held cursor that stood on the newest candle was reading the stream's own lists, which have just grown: give it the view of its candle.
   if(current===candles.length-2){analysis=getAnalysis(current);updateFeed(false);}
   updateTop();schedule();
  }
  return 'ok';
 },
 correct(c){
  if(!liveMode||!Number.isInteger(c?.index)||!candles[c.index]||candles[c.index].time!==c.time||
     !['open','high','low','close'].every(k=>Number.isFinite(c[k])))return 'resync';
  if(c.revision!=null&&c.revision<=candles[c.index].revision)return 'resync';
  candles[c.index]=c;revisions++;
  for(const k of [...cache.keys()])if(k>=c.index)cache.delete(k);
  rebuildHead();resetLists();transition=null;analysis=getAnalysis(current);updateTop();updateFeed(false);schedule();
  return 'ok';
 },
 setPartial(c){
  if(!liveMode||held||c&&!runs(c,livePartial))return;
  livePartial=c;schedule();
 }
};
if(diagnostics){
 window.MSASStudio.snapshot=()=>structuredClone({head:candles.length-1,current,analysis,headAnalysis,candles,trace,layers:{...layers}});
 window.MSASStudio.setLiveStatus=view=>P.setLiveStatus(view);   // test hook: display only
 window.MSASStudio.annotation=()=>ann?structuredClone(ann):null;   // the active reversal as the LAST FRAME drew it (line y, x1/x2, badge rect, leader)
 window.MSASStudio.badges=()=>lastBadges?structuredClone(lastBadges):null;
 window.MSASStudio.projection=()=>structuredClone(reversalProjection());
window.MSASStudio.fvg=()=>structuredClone({projection:fvgProjection(),drawn:fvgDrawn,notices:fvgNoticeCount});   // the FVG zones as the LAST FRAME drew them
 window.MSASStudio.viewport=()=>geo?{first:geo.first,count:geo.count,step:geo.step,left:geo.left,gutter:0,w:geo.w,h:geo.h,top:geo.top,bottom:geo.bottom,innerW:geo.innerW,innerH:geo.innerH,min:geo.min,max:geo.max,
  visibleBars,viewRight,ahead,current,head:candles.length-1,rows:candles.length,live:liveMode,following:viewRight===null&&current===candles.length-1,yManual:!!yManual}:null;
 window.MSASStudio.perf=(reset)=>{const out=perf.slice();if(reset)perf.length=0;return out;};
 window.MSASStudio.record=(ev,ingest)=>{
  const entry={...ev,ingest,analysed:performance.now(),current,head:candles.length-1,
   external:structuredClone(headAnalysis?.advanced.external)};
  trace.push(entry);if(trace.length>256)trace.shift();
  requestAnimationFrame(()=>{entry.frame=performance.now();entry.displayed=current;});
 };
}
refreshStaticLocale();
(async()=>{
 // Real-time server: open the first configured live series. Otherwise (offline
 // HTML, realtime=false, or live failure) the bundled sample replay is shown.
 let liveKey=null;try{liveKey=await window.MSASLive?.ready;}catch(_){liveKey=null;}
 try{
  await syncDatasetList(liveKey?'live:'+liveKey:'btcusd-sample');
  const saved=await window.MSASLayout?.boot();                          // two-chart layout: each chart reopens its own instrument
  if(saved){
   if((!saved.id.startsWith('live:')||window.MSASLive?.enabled())&&await pane.open(saved.id,saved.tf,15)||selection>1)return;
   frameWanted=null;selection=0;setError('');popupNotice(t('openGone'),'warning');
  }
  if(liveKey){await switchDataset('live:'+liveKey);if(liveMode||window.MSASLive.status().blocked||selection>1)return;}
  await switchDataset('btcusd-sample',15);
 }catch(err){setError(t('serverUnavailable',{message:I.serverError(err,lang)}));}
})();
})();

