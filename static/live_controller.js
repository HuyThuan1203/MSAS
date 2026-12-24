/* MSAS live controller: transport + lifecycle only, no market-structure logic.
 *
 * Snapshot (/api/live/history, carries last_event_id) -> studio.load(); then an
 * EventSource opened FROM THAT CURSOR (?after=last_event_id), so no event is lost
 * between snapshot and stream. Reconnect obtains a fresh durable snapshot.
 *   candle.closed     -> studio.appendClosed(candle)   (exact next index only)
 *   candle.partial    -> studio.setPartial(candle|null) (chart ghost, never analysed)
 *   candle.corrected  -> studio.correct(candle)        (recompute from that index)
 *   history.reset / source.changed / resync / lineage mismatch / missed index
 *                     -> reload snapshot and reopen the stream from its cursor
 *   feed.status       -> status pill (separate from structural notifications)
 * Every open/resync carries a generation number; late responses of an older
 * generation are discarded. Offline HTML or realtime=false: `ready` -> null.
 *
 * Stale but correct (V7.1 I07/I08): a snapshot flagged `cached` (provider unreachable, closed history stored
 * earlier) is drawn with an explicit notice instead of a blank chart; while a new lineage (source switch) has not
 * loaded, the previous venue's chart stays with a notice that it is not updating; a history that keeps a hole is
 * labelled structurally uncertain next to it. Transport status (pill) and structure (notice) stay separate.
 */
(function(){
'use strict';
const I=window.MSASI18N;
const S=()=>window.MSASStudio;
const $=id=>document.getElementById(id);
const lang=()=>($('languageSelect')?.value==='vi'?'vi':'en');
const t=(k,p={})=>I.text(k,lang(),p);
let cfg=null,es=null,key=null,lineage=null,boot=null,status='offline',detail='',storage='',gen=0;
const opened=new Set();
let quiet=false;   // programmatic bar sync: refresh the bar without opening another series
let replay=false,blocked=false,warmup=false;
function view(history){
 replay=history;setStatus(status,detail);
}
// While the server repairs a gap the chart stays visible but frozen: candles and labels already drawn are
// kept, nothing new is analysed across the hole, and the notice says why. Gaps the provider has no candle
// for (`gaps_pending` 0) do not block: the series runs on and the notice states how many are missing.
let drawn=null;    // lineage of the data last drawn: a venue fallback keeps the series id
let seen=null,cached=false,uncertain=false;   // newest lineage the server reported; cached snapshot; hole in the history
const LOCAL={
 en:{noticeCached:'Provider unreachable: showing the closed history stored earlier (cached, not live).',
  noticeSwitching:'Data source changed: the chart still shows the previous source and is not updating until the new history loads.',
  noticeUncertain:'Structure next to the gap is uncertain; check signals there by hand.'},
 vi:{noticeCached:'Không kết nối được nguồn dữ liệu: đang hiển thị lịch sử nến đã đóng được lưu trước đó (bộ nhớ đệm, không trực tiếp).',
  noticeSwitching:'Đã đổi nguồn dữ liệu: biểu đồ vẫn là nguồn cũ và không cập nhật cho đến khi lịch sử mới được tải.',
  noticeUncertain:'Cấu trúc cạnh đoạn thiếu nến chưa chắc chắn; hãy kiểm tra tín hiệu ở đó bằng tay.'}
};
const tl=k=>(LOCAL[lang()]||LOCAL.en)[k]||LOCAL.en[k];
const pendingOf=x=>x?.gaps_pending??x?.gaps??0;
let missing=0;
function blockGap(value,gaps=0){
 blocked=value;missing=gaps;
 document.body.classList.toggle('live-gap',blocked);
 $('exportAudit').disabled=blocked;
 notice();
}
function notice(){
 const n=$('liveNotice');if(!n)return;
 // Until the snapshot of the series being opened is drawn, the chart still shows the previous one.
 const shown=!!key&&S()?.datasetId()==='live:'+key;
 const switching=shown&&!!drawn&&!!seen&&seen!==drawn;
 const text=!key?'':!shown?t(status==='error'?'noticeFailed':'noticeLoading',{name:label(key)}):blocked?t('noticeRepair',{gaps:missing||1})
   :cached?tl('noticeCached'):switching?tl('noticeSwitching')
   :missing?t('noticeMissing',{gaps:missing})+(uncertain?' '+tl('noticeUncertain'):''):'';
 n.textContent=text;n.hidden=!text;n.dataset.kind=!key||shown?(blocked||cached||switching?'repair':'missing'):'loading';
 document.body.classList.toggle('live-switching',!!key&&!shown);
}

async function getJSON(path,options){
 const r=await fetch(path,options);let body;try{body=await r.json();}catch(_){throw Error('Invalid server response');}
 if(!r.ok){const e=Error(body.error||('HTTP '+r.status));e.payload=body;throw e;}
 return body;
}
function label(k){
 const [p,sym,tf]=k.split(':');
 const tfl=(cfg?.timeframes||[]).find(x=>x.id===tf)?.label||tf;
 const pn=(cfg?.providers||[]).find(x=>x.id===p)?.name||p;
 return sym+' · '+tfl+' · '+pn+' · LIVE';
}
function configuredKeys(){
 const keys=[];
 for(const s of cfg?.series||[])keys.push(s.subscription_id);
 for(const a of cfg?.autostart||[])for(const tf of a.timeframes||[])keys.push((a.provider||cfg.default_provider)+':'+String(a.symbol).toUpperCase()+':'+tf);
 for(const k of opened)keys.push(k);
 return [...new Set(keys)];
}
function decorate(select){
 select.querySelectorAll('optgroup[data-live]').forEach(g=>g.remove());
 if(!cfg?.enabled)return;
 // One group per venue, in the configured provider order, so each exchange's live series are separate.
 const byVenue=new Map((cfg.providers||[]).map(p=>[p.id,[]]));
 for(const k of configuredKeys()){const p=k.split(':')[0];if(!byVenue.has(p))byVenue.set(p,[]);byVenue.get(p).push(k);}
 const first=select.firstChild;
 for(const [p,keys] of byVenue){
  if(!keys.length)continue;
  const group=document.createElement('optgroup');group.dataset.live=p;
  group.label=t('liveGroup')+' · '+((cfg.providers||[]).find(x=>x.id===p)?.name||p);
  for(const k of keys){const o=document.createElement('option');o.value='live:'+k;o.textContent=label(k);group.appendChild(o);}
  select.insertBefore(group,first);
 }
}
function setStatus(s,d=''){
 status=s||status;detail=d||'';
 notice();
 const pill=$('liveStatus');if(!pill)return;
 const back=$('returnLive');
 if(back)back.hidden=!key||!replay||blocked;
 const display=blocked?'gap':replay&&status==='live'?'replay':status;
 // The words come from the same classification as the badge next to the price (settings.js): never LIVE for a stale,
 // cached, delayed or structurally uncertain stream.
 const truth=display==='replay'?null:window.MSASSettings?.liveState?.();
 pill.hidden=!key;pill.dataset.status=truth||display;
 pill.textContent=(display==='replay'?t('replay'):truth?(window.MSASSettings.liveLabel()):t('live_'+display))+
   (warmup?' · '+t('warmup'):'');
 if(key&&S()?.isLive()){
  const provider=(lineage||key).split(/[|:]/)[0];
  $('modeBadge').textContent=(provider==='simulated'?'SIMULATED FEED':provider)+' · '+(replay?t('replay'):pill.textContent);
  $('modeBadge').title=lineage||key;
 }
 pill.title=[detail,storage?t('liveStorage',{path:storage}):''].filter(Boolean).join('\n');
}
function stopStream(){if(es){es.close();es=null;}}
async function snapshot(k,g){
 // A brand-new subscription first backfills; wait (bounded) for its history.
 for(let i=0;i<60;i++){
  const p=await getJSON('/api/live/history?subscription_id='+encodeURIComponent(k));
  if(g!==gen)return null;
  if((p.live.bootstrapped||p.live.cached)&&p.candles.length>=1)return p;
  seen=p.live.lineage_id||seen;           // a new lineage is loading: the chart behind is the previous source
  setStatus(p.live.status,p.live.detail);
  await new Promise(r=>setTimeout(r,750));
  if(g!==gen)return null;
 }
 throw Error('Timed out waiting for live history');
}
async function sync(k,g){
 stopStream();setStatus('syncing');
 const p=await snapshot(k,g);
 if(!p||g!==gen)return;                         // superseded by a newer open/resync
 lineage=seen=p.live.lineage_id;boot=p.live.boot;storage=p.live.storage||'';
 warmup=!!p.live.warmup;cached=!!p.live.cached;uncertain=p.live.structure?.continuity==='uncertain';
 blockGap(pendingOf(p.live)>0,p.live.gaps);
 // Never a blank chart: a series that is not on screen yet is drawn with what is known.
 if(!blocked||S().datasetId()!==p.dataset.id||drawn!==lineage){S().load(p);drawn=lineage;}
 setStatus(p.live.status,p.live.detail);
 connect(k,g,p.live.last_event_id);
}
function resync(){
 if(!key)return;
 const g=++gen,k=key;
 sync(k,g).catch(err=>{
  if(g!==gen)return;
  if(err.payload?.code==='NO_SUBSCRIPTION'){
   setStatus('reconnecting');
   setTimeout(()=>{if(g===gen)open(k).catch(()=>{});},5000);
   return;
  }
  setStatus('stale',err.message);
  setTimeout(()=>{if(g===gen)resync();},5000);
 });
}
function connect(k,g,after){
 const src=new EventSource('/api/live/events?subscription_id='+encodeURIComponent(k)+'&after='+encodeURIComponent(after));
 es=src;
 // Events of another server process (restart) or lineage never touch this snapshot.
 let cursor=after;
 const on=(type,fn)=>src.addEventListener(type,e=>{
  if(g!==gen||es!==src)return;
  const ingest=performance.now();
  try{
   const ev=JSON.parse(e.data);
   if((ev.boot&&ev.boot!==boot)||(ev.subscription_id&&ev.subscription_id!==k))return resync();
   if(ev.id!=null){
    if(ev.id<=cursor)return;
    if(ev.id!==cursor+1)return resync();
    cursor=ev.id;
   }
   if(type==='source.changed'||type==='history.reset'||type==='resync')return fn(ev);
   if(ev.lineage_id&&ev.lineage_id!==lineage)return resync();
   if(pendingOf(ev)>0){blockGap(true,ev.gaps);setStatus('gap');return;}
   if(blocked)return resync();
   if((ev.gaps||0)!==missing)blockGap(false,ev.gaps||0);
   fn(ev);
   if(g===gen&&['candle.closed','candle.corrected'].includes(type))S().record?.(ev,ingest);
  }catch(_){resync();}
 });
 // A new snapshot also handles process restarts with an empty event ring.
 src.onerror=()=>{
  if(g!==gen||es!==src)return;
  stopStream();setStatus('reconnecting');
  setTimeout(()=>{if(g===gen)resync();},3000);
 };
 on('feed.status',ev=>setStatus(ev.status,ev.detail));
 on('candle.partial',ev=>{if(ev.lineage_id===lineage)S().setPartial(ev.candle||null);});
 on('candle.closed',ev=>{
  if(ev.lineage_id!==lineage||ev.closed!==true)return resync();
  if(S().appendClosed(ev.candle)==='resync')resync();
 });
 on('candle.corrected',ev=>{if(ev.closed!==true||ev.lineage_id!==lineage||S().correct(ev.candle)==='resync')resync();});
 on('gap.detected',()=>{uncertain=true;notice();});
 on('history.reset',()=>resync());
 on('resync',()=>resync());
 on('source.changed',ev=>{S().popupNotice(t('liveSourceChanged'),'warning');setStatus('source_changed',ev.reason||'');resync();});
}
// A browser opens at most six connections to one server for all its tabs. A background tab keeps the stream of chart 1 only; chart 2 catches up
// from a new snapshot when the tab is shown again.
if(new URLSearchParams(location.search).get('pane')==='2'){
 let rest=0;
 document.addEventListener('visibilitychange',()=>{
  clearTimeout(rest);
  if(document.hidden)rest=setTimeout(()=>{if(es){gen++;stopStream();rest=-1;}},4000);
  else{if(rest===-1)resync();rest=0;}
 });
}
function close(){
 gen++;stopStream();
 blockGap(false);warmup=false;replay=false;key=null;lineage=seen=null;cached=uncertain=false;setStatus('offline');
}
async function open(k){
 close();
 key=k;setStatus('syncing');
 const g=gen;
 const [provider,symbol,timeframe]=String(k).split(':');
 try{
 const view=await getJSON('/api/live/subscriptions',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({provider,symbol,timeframe})});
 if(g!==gen)return;
 key=view.subscription_id;opened.add(key);storage=view.storage||'';
 const selected=$('liveProvider');
 if(selected&&[...selected.options].some(o=>o.value===provider)){
  selected.value=provider;
  $('liveSymbol').value=symbol;
  quiet=true;try{selected.dispatchEvent(new Event('change'));}finally{quiet=false;}
  $('liveTimeframe').value=timeframe;
 }
 setStatus(view.status,view.detail);
 await sync(key,g);
 }catch(err){
  if(g!==gen)return;
  setStatus('error',err.message);
  throw err;
 }
}
function buildBar(){
 const anchor=$('datasetSelect');if(!anchor||$('liveBar'))return;
 const bar=document.createElement('span');bar.id='liveBar';bar.className='live-bar';
 const prov=document.createElement('select');prov.id='liveProvider';prov.setAttribute('aria-label','Provider');
 for(const p of cfg.providers){const o=document.createElement('option');o.value=p.id;o.textContent=p.name;prov.appendChild(o);}
 prov.value=cfg.providers.some(p=>p.id===cfg.default_provider)?cfg.default_provider:cfg.providers[0]?.id;
 const sym=document.createElement('input');sym.id='liveSymbol';sym.value=(cfg.autostart?.[0]?.symbol||'BTCUSDT').toUpperCase();
 const list=document.createElement('datalist');list.id='liveSymbols';sym.setAttribute('list',list.id);
 sym.maxLength=20;sym.spellcheck=false;sym.setAttribute('aria-label','Symbol');sym.size=9;
 const tf=document.createElement('select');tf.id='liveTimeframe';tf.setAttribute('aria-label','Timeframe');
 const fillTf=()=>{
  const symbols=cfg.providers.find(p=>p.id===prov.value)?.symbols;
  const offer=symbols?.length?symbols:['BTCUSDT','ETHUSDT','SOLUSDT'];
  list.replaceChildren(...offer.map(s=>Object.assign(document.createElement('option'),{value:s})));
  if(symbols?.length&&!symbols.includes(sym.value)){
   const base=sym.value.replace(/(USDT|USDC|USD)$/,'');
   sym.value=symbols.find(s=>s.replace(/(USDT|USDC|USD)$/,'')===base)||symbols[0];
  }
  const allowed=new Set(cfg.providers.find(p=>p.id===prov.value)?.timeframes||[]);const keep=tf.value||'M15';tf.replaceChildren();
  for(const x of cfg.timeframes)if(allowed.has(x.id)){const o=document.createElement('option');o.value=x.id;o.textContent=x.label;tf.appendChild(o);}
  tf.value=[...tf.options].some(o=>o.value===keep)?keep:(tf.options[0]?.value||'');};
 prov.addEventListener('change',()=>{fillTf();if(!quiet)go.click();});fillTf();
 tf.addEventListener('change',()=>{if(!quiet)go.click();});
 sym.addEventListener('keydown',e=>{if(e.key==='Enter')go.click();});
 const go=document.createElement('button');go.type='button';go.className='upload-btn';go.id='liveOpen';
 go.addEventListener('click',()=>{
  const symbol=sym.value.trim().toUpperCase();
  if(!/^[A-Z0-9]{2,20}$/.test(symbol)){S().setError(t('liveFailed',{message:'symbol'}));return;}
  const k=prov.value+':'+symbol+':'+tf.value;opened.add(k);
  const select=$('datasetSelect');decorate(select);select.value='live:'+k;
  select.dispatchEvent(new Event('change'));
 });
 const pill=document.createElement('span');pill.id='liveStatus';pill.className='live-status mono';pill.hidden=true;pill.setAttribute('role','status');
 const back=document.createElement('button');back.type='button';back.id='returnLive';back.className='upload-btn';
 back.hidden=true;back.addEventListener('click',()=>S().returnLive());
 bar.append(prov,sym,list,tf,go,pill,back);
 const slot=$('liveSlot');if(slot)slot.appendChild(bar);else anchor.insertAdjacentElement('afterend',bar);   // the overlay strip owns the live source controls
 relabel();
 $('languageSelect')?.addEventListener('change',relabel);
}
function relabel(){
 $('returnLive').textContent=t('returnLive');
 const go=$('liveOpen');if(go)go.textContent=t('liveConnect');
 const sel=$('datasetSelect');if(sel&&cfg?.enabled){const v=sel.value;decorate(sel);sel.value=v;}
 setStatus(status,detail);
}
const ready=(async()=>{
 if(window.MSASOfflineAPI)return null;
 try{
  cfg=await getJSON('/api/live/config');
  if(!cfg.enabled)return null;
  buildBar();
  return configuredKeys()[0]||null;
 }catch(_){return null;}
})();
// Two-chart layout: list a series before it is opened by name, and the timeframes a venue offers.
const add=k=>{opened.add(k);const s=$('datasetSelect'),v=s.value;decorate(s);s.value=v;};
const frames=p=>cfg?.providers?.find(x=>x.id===p)?.timeframes||[];
window.MSASLive={enabled:()=>!!cfg?.enabled,add,frames,view,ready,open,close,decorate,refresh:()=>setStatus(status,detail),
 status:()=>({key,lineage,status,detail,generation:gen,blocked,cached,uncertain,gaps:missing,warmup})};
})();
