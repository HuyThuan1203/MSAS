/* MSAS display settings + live status badge (V7 G4A).
 *
 * Presentation only: preferences decide what the chart DRAWS (or which panel is
 * visible). They are never read by the engines, never change an analysis object,
 * the notification feed content or any alert subscription.
 *
 * Preferences persist in localStorage `msas.prefs.v1` ({v:1,layers:{...}}) and are
 * read synchronously at load (before studio.js draws). A tiny inline script in
 * index.html mirrors the two CSS-driven switches onto <html> before first paint.
 */
(function(){
'use strict';
const KEY='msas.prefs.v1';
const DELAYED_MS=5000;                    // live + freshness above this => DELAYED (client side)
const DEFAULTS=Object.freeze({
 mhml:true,internal:true,swings:true,fvg:true,fvgZones:false,inside:true,raw:false,
 major_reversal:true,mss_weak:true,cisd:true,
 volume:false,priceLabels:true,drawTools:true,advancedPanels:true
});
const $=id=>document.getElementById(id);
const I=window.MSASI18N;
const lang=()=>document.documentElement.lang==='vi'?'vi':'en';
const t=(k,p)=>I.text(k,lang(),p);

const layers={...DEFAULTS};
try{
 const saved=(JSON.parse(localStorage.getItem(KEY)||'{}')||{}).layers||{};
 for(const k of Object.keys(DEFAULTS))if(typeof saved[k]==='boolean')layers[k]=saved[k];
}catch(_){}
const listeners=[];
function persist(){try{localStorage.setItem(KEY,JSON.stringify({v:1,layers}));}catch(_){}}
function applyDom(){
 const d=document.documentElement;
 d.toggleAttribute('data-hide-draw',!layers.drawTools);
 d.toggleAttribute('data-hide-adv',!layers.advancedPanels);
 for(const box of document.querySelectorAll('#settingsDialog [data-pref]'))box.checked=!!layers[box.dataset.pref];
}
function notify(){applyDom();for(const f of listeners)try{f();}catch(e){console.error(e);}}
function set(key,value){
 if(!(key in DEFAULTS))return;
 const v=!!value;if(layers[key]===v)return;
 layers[key]=v;persist();notify();
}
function reset(){Object.assign(layers,DEFAULTS);persist();notify();}

/* ---- settings drawer --------------------------------------------------- */
const GROUPS=[
 {id:'source',title:'gSource',open:false,build:buildSource},
 {id:'chart',title:'gChart',open:true,rows:[['volume','lyVolume'],['priceLabels','lyPrices'],['inside','lyInside']]},
 {id:'structure',title:'gStructure',open:true,rows:[['mhml','lyMhml'],['internal','lyInternal'],['swings','lySwings'],['major_reversal','lyS'],['mss_weak','lyC'],['cisd','lyB'],['fvg','lyFvg'],['fvgZones','lyFvgZones']]},
 {id:'drawings',title:'gDrawings',open:false,rows:[['drawTools','lyDrawTools']],note:'lyDrawNote'},
 {id:'appearance',title:'gAppearance',open:false,build:buildAppearance},
 {id:'advanced',title:'gAdvanced',open:false,rows:[['raw','lyCandidates'],['advancedPanels','lyAdvPanels']],build:buildAdvanced}
];
function span(key,cls){const e=document.createElement('span');e.dataset.i18n=key;if(cls)e.className=cls;e.textContent=t(key);return e;}
function row(pref,key){
 const label=document.createElement('label');label.className='set-row';
 const input=document.createElement('input');input.type='checkbox';input.setAttribute('role','switch');input.dataset.pref=pref;input.id='pref_'+pref;
 input.checked=!!layers[pref];input.addEventListener('change',()=>set(pref,input.checked));
 label.append(span(key),input);return label;
}
function buildSource(sec){
 const dl=document.createElement('dl');dl.className='set-info';
 for(const [id,key] of [['dataset','srcDataset'],['provider','srcProvider'],['symbol','srcSymbol'],['timeframe','srcTimeframe'],['transport','srcTransport'],['status','srcStatus'],['fresh','srcFresh']]){
  const dt=document.createElement('dt');dt.dataset.i18n=key;dt.textContent=t(key);
  const dd=document.createElement('dd');dd.id='srcInfo_'+id;dd.className='mono';dd.textContent='—';dl.append(dt,dd);
 }
 sec.append(dl);
}
function buildAppearance(sec){
 const l=document.createElement('label');l.className='set-row';
 const sel=document.createElement('select');sel.id='prefLang';sel.setAttribute('aria-label','Language / Ngôn ngữ');
 sel.innerHTML='<option value="en">EN</option><option value="vi">VI</option>';
 sel.addEventListener('change',()=>{const main=$('languageSelect');main.value=sel.value;main.dispatchEvent(new Event('change',{bubbles:true}));});
 l.append(span('langLabel'),sel);
 const feed=document.createElement('label');feed.className='set-row';
 const box=document.createElement('input');box.type='checkbox';box.setAttribute('role','switch');box.id='prefFeed';
 box.addEventListener('change',()=>{const collapsed=document.body.classList.contains('feed-collapsed');if(collapsed===box.checked)$('feedToggle').click();});
 feed.append(span('lyFeed'),box);
 sec.append(l,feed,span('themeNote','set-note'));
}
function buildAdvanced(sec){
 const diag=document.createElement('div');diag.className='set-row';
 const on=new URLSearchParams(location.search).get('diagnostics')==='1';
 const v=span(on?'lyDiagOn':'lyDiagOff','mono');v.id='diagState';
 diag.append(span('lyDiag'),v);
 const exp=document.createElement('button');exp.type='button';exp.className='upload-btn';exp.id='prefExport';exp.dataset.i18n='exportJson';exp.textContent=t('exportJson');
 exp.addEventListener('click',()=>$('exportAudit').click());
 sec.append(diag,exp);
}
let dialog=null,opener=null;
function build(){
 dialog=document.createElement('dialog');dialog.id='settingsDialog';dialog.className='settings-drawer';dialog.setAttribute('aria-labelledby','settingsTitle');
 const head=document.createElement('div');head.className='set-head';
 const h=document.createElement('h2');h.id='settingsTitle';h.dataset.i18n='settingsTitle';h.textContent=t('settingsTitle');
 const x=document.createElement('button');x.type='button';x.id='settingsClose';x.className='delete-btn';x.textContent='×';x.dataset.i18nAria='settingsClose';x.setAttribute('aria-label',t('settingsClose'));
 x.addEventListener('click',close);head.append(h,x);
 const note=span('settingsNote','set-note');
 const body=document.createElement('div');body.className='set-body';
 for(const g of GROUPS){
  const d=document.createElement('details');d.className='set-group';d.dataset.group=g.id;d.open=g.open;
  const sum=document.createElement('summary');sum.dataset.i18n=g.title;sum.textContent=t(g.title);d.append(sum);
  for(const [p,k] of g.rows||[])d.append(row(p,k));
  if(g.note)d.append(span(g.note,'set-note'));
  g.build?.(d);body.append(d);
 }
 const foot=document.createElement('div');foot.className='set-foot';
 const r=document.createElement('button');r.type='button';r.id='settingsReset';r.className='upload-btn';r.dataset.i18n='settingsReset';r.textContent=t('settingsReset');r.addEventListener('click',reset);
 const c=document.createElement('button');c.type='button';c.id='settingsDone';c.className='modal-primary';c.dataset.i18n='settingsClose';c.textContent=t('settingsClose');c.addEventListener('click',close);
 foot.append(r,c);
 dialog.append(head,note,body,foot);document.body.append(dialog);
 // Backdrop click closes; Esc closes natively. Focus returns to the opener.
 dialog.addEventListener('click',e=>{if(e.target===dialog)close();});
 dialog.addEventListener('close',()=>{opener?.focus?.();opener=null;});
 $('openSettings')?.addEventListener('click',open);
}
function open(){
 if(dialog.open)return;
 opener=document.activeElement instanceof HTMLElement?document.activeElement:$('openSettings');
 applyDom();syncExternal();refreshSource();dialog.showModal();
 dialog.querySelector('#settingsClose').focus();
}
function close(){if(dialog?.open)dialog.close();}
function syncExternal(){
 const sel=$('prefLang');if(sel)sel.value=lang();
 const feed=$('prefFeed');if(feed)feed.checked=!document.body.classList.contains('feed-collapsed');
}
function relabel(){
 if(!dialog)return;
 for(const e of dialog.querySelectorAll('[data-i18n]'))e.textContent=t(e.dataset.i18n);
 $('settingsClose').setAttribute('aria-label',t('settingsClose'));
 syncExternal();refreshSource();renderBadge();
}

/* ---- live status badge ------------------------------------------------ */
let injected=null;                         // test hook / explicit view: {status,transport,freshness_ms,detail}
let server=null,fetchedKey='',inflight=false,tick=0;
function liveKey(){return window.MSASLive?.status().key||'';}
function classify(view){
 let s=String(view?.status||'offline');
 const f=Number(view?.freshness_ms);
 // LIVE only when the feed says live AND data is fresh enough.
 if(s==='live'&&view.freshness_ms!=null&&Number.isFinite(f)&&f>DELAYED_MS)s='delayed';
 return s;
}
function stateLabel(s){
 const key='live_'+s;const v=t(key);
 return v===key?String(s).toUpperCase():v;
}
function ageText(ms){
 const f=Number(ms);if(ms==null||!Number.isFinite(f)||f<0)return '';
 if(f<60000)return (f/1000).toFixed(1)+' s';
 if(f<3600000)return Math.floor(f/60000)+' min';
 return (f/3600000).toFixed(1)+' h';
}
function currentView(){
 if(injected)return injected;
 const key=liveKey();if(!key)return null;
 const c=window.MSASLive.status();
 let status=c.blocked?'gap':c.status;
 // A not-live server state also forbids LIVE.
 if(status==='live'&&server&&server.status&&server.status!=='live')status=server.status;
 return {status,transport:server?.transport,freshness_ms:server?.freshness_ms,detail:c.detail||server?.detail||''};
}
function renderBadge(){
 const badge=$('feedState');if(!badge)return;
 const view=currentView();
 badge.hidden=!view;if(!view)return;
 const s=classify(view);
 const label=stateLabel(s),age=ageText(view.freshness_ms),tr=view.transport==='ws'?'WS':view.transport==='rest'?'REST':'';
 badge.dataset.status=s;
 badge.querySelector('b').textContent=label;
 badge.querySelector('em').textContent=[age,tr].filter(Boolean).join(' · ');
 badge.title=[label,age?t('freshAge',{age}):t('freshUnknown'),view.detail].filter(Boolean).join('\n');
 badge.dataset.freshness=view.freshness_ms==null?'':String(view.freshness_ms);
}
function transportText(v){return v==='ws'?t('transportWs'):v==='rest'?t('transportRest'):t('srcNone');}
function refreshSource(){
 if(!dialog)return;
 const info=window.MSASStudio?.sourceInfo?.()||{},view=currentView(),set=(id,v)=>{const e=$('srcInfo_'+id);if(e)e.textContent=v||t('srcNone');};
 set('dataset',info.name);set('provider',info.provider);set('symbol',info.symbol);set('timeframe',info.timeframe);
 set('transport',view?transportText(view.transport):t('transportReplay'));
 set('status',view?stateLabel(classify(view)):t('transportReplay'));
 set('fresh',view&&view.freshness_ms!=null?ageText(view.freshness_ms):'');
}
async function poll(){
 const key=liveKey();
 if(!key||injected||inflight||window.MSASOfflineAPI){if(!key)server=null;return;}
 inflight=true;
 try{
  const r=await fetch('/api/live/status?subscription_id='+encodeURIComponent(key),{cache:'no-store'});
  if(r.ok&&liveKey()===key)server=await r.json();else server=null;
 }catch(_){server=null;}
 finally{inflight=false;}
}
function setLiveStatus(view){
 injected=view&&typeof view==='object'?{...view}:null;
 renderBadge();refreshSource();
}
setInterval(()=>{
 tick++;if(document.hidden)return;
 if(tick%2===0)poll();
 renderBadge();if(dialog?.open)refreshSource();
},500);

build();applyDom();
window.MSASSettings={
 version:1,key:KEY,defaults:DEFAULTS,layers,get:k=>layers[k],set,reset,open,close,relabel,
 onChange:f=>listeners.push(f),setLiveStatus,classify,delayedMs:DELAYED_MS
};
})();
