/* MSAS display settings + live status badge (V7 G4A, V7.1 G6).
 *
 * Presentation only: preferences decide what the chart DRAWS (or which panel is
 * visible). They are never read by the engines, never change an analysis object,
 * the notification feed content or any alert subscription.
 *
 * ONE exception, kept apart on purpose (Feedback 3): the MSS pullback filter (delta min / max, %) CHANGES the structure
 * calculation. It is not a preference: it lives under its OWN key `msas.structure.v1` ({v:1,minPct,maxPct}), is never part of
 * `msas.prefs.v1`, is not touched by 'Reset display settings' (it has its own reset), and is handed to the engines as an explicit
 * policy by studio.js. Invalid or corrupt stored values fall back to 20 / 40; an invalid entry is refused and never stored.
 *
 * Preferences persist in localStorage `msas.prefs.v1` as {v:3,layers:{...}} and are
 * read synchronously at load (before studio.js draws). A tiny inline script in
 * index.html mirrors the two CSS-driven switches onto <html> before first paint.
 *
 * V7.1 I20 (compact first-install view) and the migration rules:
 *  - v2 stores ONLY the layers the user chose (explicit). Everything else follows DEFAULTS, so a later change of a default
 *    never flips a choice the user made, and never flips one they did not make behind their back either (see legacy).
 *  - v1 ({v:1,layers:{all 14 keys}}) is read as explicit choices on top of LEGACY_DEFAULTS (the view v1 showed), so an
 *    existing user sees exactly what they saw. v1 is converted to v2 only when the user next changes something.
 *  - No prefs and no "seen" stamp but older MSAS traces (feed / language / drawings keys): an upgrade of an install that
 *    never opened Settings. It keeps the view it had (LEGACY_DEFAULTS is stored once). Only a clean browser profile starts compact.
 *  - `sessions` (Feedback 5) is ON in every default, so an existing user gets it too: a stored choice from before has no such key.
 *  - Corrupt / unreadable data falls back to DEFAULTS; the raw text is kept under `msas.prefs.v1.corrupt` (never lost silently).
 *  - Schema 3 (feedback UI-05 / LOG-01): the three reversal layers S+ (`major_reversal`), C (`mss_weak`) and B (`cisd`) are ONE layer,
 *    `reversal` ("Major reversal (MSS/CISD)", default ON). Stored old keys still load and are dropped on the next write: the new layer is
 *    OFF only if the user had hidden BOTH S+ and B (C never owned the on-chart slot); anything else keeps it ON. v2 is read as explicit
 *    choices only (no legacy defaults are merged); v1 keeps the legacy-defaults merge above.
 *  - A newer schema (v > 3) is read best-effort (known boolean keys) and replaced by v3 on the next change.
 * The pure part (MSASPrefsCore) is loadable in Node: tests/test_v71_ui_settings.js.
 */
(function(root,factory){
 const api=factory();
 if(typeof module==='object'&&module.exports)module.exports=api;
 root.MSASPrefsCore=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const KEY='msas.prefs.v1',SEEN='msas.prefs.seen',SCHEMA=3;
// First-install (compact) view: one chart, Main trend + MH/ML, and the ONE active Major reversal (MSS S+ / CISD B) on the closed-bar chart.
// Owner decision (feedback slide 2): one active reversal annotation; C stays in the audit list only. Advanced layers stay opt-in.
const DEFAULTS=Object.freeze({
 mhml:true,internal:false,fvg:false,fvgZones:false,inside:false,raw:false,
 reversal:true,sessions:true,
 volume:false,priceLabels:true,drawTools:false,advancedPanels:false
});
// What V7 (schema 1) showed by default; also the "Full analysis" preset.
const LEGACY_DEFAULTS=Object.freeze({
 mhml:true,internal:true,fvg:true,fvgZones:false,inside:true,raw:false,
 reversal:true,sessions:true,
 volume:false,priceLabels:true,drawTools:true,advancedPanels:true
});
const KEYS=Object.keys(DEFAULTS);
// A stored key outside KEYS (e.g. the removed Structure key `swings`) is ignored here, so it never reaches the live layers and
// is dropped from storage on the next write; every other choice is read as before.
const bools=src=>{const out={};if(src&&typeof src==='object'&&!Array.isArray(src))for(const k of KEYS)if(typeof src[k]==='boolean')out[k]=src[k];return out;};
// Schema 1-2 stored S+/C/B separately: fold them into the single `reversal` layer (see the header).
function foldReversal(src,out){
 if(!src||typeof src!=='object'||Array.isArray(src)||typeof src.reversal==='boolean')return out;
 const s=src.major_reversal,b=src.cisd;
 if(typeof s==='boolean'||typeof b==='boolean')out.reversal=s!==false||b!==false;
 return out;
}
/** raw localStorage text -> {explicit, status:'none'|'ok'|'migrated'|'corrupt'|'newer', version}  ('migrated' = read from schema 1 or 2) */
function parse(raw){
 if(raw===null||raw===undefined||raw==='')return {explicit:{},status:'none',version:0};
 let obj;try{obj=JSON.parse(raw);}catch(_){return {explicit:{},status:'corrupt',version:0};}
 if(!obj||typeof obj!=='object'||Array.isArray(obj)||!obj.layers||typeof obj.layers!=='object'||Array.isArray(obj.layers))
  return {explicit:{},status:'corrupt',version:0};
 const version=Number.isInteger(obj.v)&&obj.v>=1?obj.v:1;
 const mine=foldReversal(obj.layers,bools(obj.layers));
 if(version<2)return {explicit:{...LEGACY_DEFAULTS,...mine},status:'migrated',version};
 if(version<SCHEMA)return {explicit:mine,status:'migrated',version};
 return {explicit:mine,status:version===SCHEMA?'ok':'newer',version};
}
const serialize=explicit=>JSON.stringify({v:SCHEMA,layers:bools(explicit)});
const effective=explicit=>({...DEFAULTS,...bools(explicit)});
// Traces an older MSAS left in this browser profile (all written by V5-V7 on every load).
const LEGACY_TRACES=['msas.feedCollapsed','msas-ui-language'];
function hasLegacyTraces(storage){
 try{
  for(const k of LEGACY_TRACES)if(storage.getItem(k)!==null)return true;
  for(let i=0;i<storage.length;i++)if(String(storage.key(i)).startsWith('msas.drawings.v1:'))return true;
 }catch(_){}
 return false;
}
/** Decide the starting preferences from a Storage-like object. Returns {explicit,status,write} where `write` is the
 *  text to store once (legacy upgrade), or null. */
function load(storage){
 let raw=null,seen=null;
 try{raw=storage.getItem(KEY);seen=storage.getItem(SEEN);}catch(_){return {explicit:{},status:'none',version:0,write:null};}
 const r=parse(raw);
 if(r.status==='none'&&seen===null&&hasLegacyTraces(storage))
  return {explicit:{...LEGACY_DEFAULTS},status:'legacy-kept',version:1,write:serialize(LEGACY_DEFAULTS)};
 return {...r,write:null};
}
const DELAYED_MS=5000;                    // live + age above this => DELAYED (client side)
const STALE_MS=60000;                     // live + age at/above this => STALE (client side)
/* The badge shows what the gateway REALLY reports and never more than it can prove. LIVE needs ALL of: the feed status is exactly
 * `live`, the source age is known and <= DELAYED_MS, the closed history is not a cached copy and has no unresolved hole.
 *   cached                      -> CACHED        (provider unreachable: stored closed history, not live; the detail line keeps the provider error)
 *   live, age unknown           -> AGE UNKNOWN   (status says live but nothing proves it)
 *   live, age >= STALE_MS       -> STALE; age > DELAYED_MS -> DELAYED
 *   live, structure uncertain   -> UNCERTAIN     (the stream is current, the history has a hole: transport and continuity are separate facts)
 *   any other status            -> shown as is (gap, reconnecting, backfilling, stale, error, source_changed, offline, market_closed ...)
 * MARKET CLOSED is shown only when the gateway itself reports `market_closed` (a known calendar); it is never inferred here. */
function classifyLive(view){
 let s=String(view?.status||'offline');
 const f=Number(view?.freshness_ms),known=view?.freshness_ms!=null&&Number.isFinite(f)&&f>=0;
 if(view?.cached)return 'cached';
 if(s==='live'){
  if(!known)return 'unverified';
  if(f>=STALE_MS)return 'stale';
  if(f>DELAYED_MS)return 'delayed';
  if(view.continuity==='uncertain')return 'uncertain';
 }
 return s;
}
/* ---- MSS pullback filter (delta), Feedback 3 ------------------------------------------------------------------------------------------ */
const STRUCT_KEY='msas.structure.v1',STRUCT_DEFAULT=Object.freeze({minPct:20,maxPct:40}),STRUCT_LIMIT=200;
/** Validate a min / max pair (percent). Accepts numbers or numeric text; returns null when valid, else 'required' | 'range' | 'order'. */
function checkStructure(min,max){
 const num=v=>typeof v==='number'?v:typeof v==='string'&&v.trim()!==''?Number(v):NaN;
 const a=num(min),b=num(max);
 if(!Number.isFinite(a)||!Number.isFinite(b))return 'required';
 if(a<0||b<0||a>STRUCT_LIMIT||b>STRUCT_LIMIT)return 'range';
 return a<b?null:'order';
}
const pctToPolicy=(minPct,maxPct)=>({deltaMin:minPct/100,deltaMax:maxPct/100});
/** raw localStorage text -> {minPct,maxPct,status:'none'|'ok'|'corrupt'}; anything unreadable or out of range is the default. */
function parseStructure(raw){
 if(raw===null||raw===undefined||raw==='')return {...STRUCT_DEFAULT,status:'none'};
 let o;try{o=JSON.parse(raw);}catch(_){return {...STRUCT_DEFAULT,status:'corrupt'};}
 if(!o||typeof o!=='object'||Array.isArray(o)||typeof o.minPct!=='number'||typeof o.maxPct!=='number'||checkStructure(o.minPct,o.maxPct)!==null)
  return {...STRUCT_DEFAULT,status:'corrupt'};
 return {minPct:o.minPct,maxPct:o.maxPct,status:'ok'};
}
const serializeStructure=(minPct,maxPct)=>JSON.stringify({v:1,minPct,maxPct});
return {KEY,SEEN,SCHEMA,DEFAULTS,LEGACY_DEFAULTS,KEYS,parse,serialize,effective,load,hasLegacyTraces,DELAYED_MS,STALE_MS,classifyLive,
 STRUCT_KEY,STRUCT_DEFAULT,STRUCT_LIMIT,checkStructure,pctToPolicy,parseStructure,serializeStructure};
});

(function(){
'use strict';
if(typeof document==='undefined')return;     // Node: only MSASPrefsCore is wanted
const Core=window.MSASPrefsCore;
const {KEY,SEEN,DEFAULTS,LEGACY_DEFAULTS,DELAYED_MS,STALE_MS}=Core;
const classify=Core.classifyLive;
const $=id=>document.getElementById(id);
const I=window.MSASI18N,MT=window.MSASMarketTime;
const lang=()=>document.documentElement.lang==='vi'?'vi':'en';
const t=(k,p)=>I.text(k,lang(),p);

let explicit={},prefStatus='none';
try{
 const r=Core.load(localStorage);
 explicit=r.explicit;prefStatus=r.status;
 if(r.write)localStorage.setItem(KEY,r.write);                       // an upgraded install keeps the view it had
 else if(r.status==='corrupt'){const raw=localStorage.getItem(KEY);if(localStorage.getItem(KEY+'.corrupt')===null&&raw!==null)localStorage.setItem(KEY+'.corrupt',raw);}
 if(localStorage.getItem(SEEN)===null)localStorage.setItem(SEEN,String(Core.SCHEMA));
}catch(_){}
const layers=Core.effective(explicit);
const listeners=[];
// MSS pullback filter state (own storage key; see the header).
let struct={minPct:Core.STRUCT_DEFAULT.minPct,maxPct:Core.STRUCT_DEFAULT.maxPct};
try{
 const raw=localStorage.getItem(Core.STRUCT_KEY),r=Core.parseStructure(raw);
 struct={minPct:r.minPct,maxPct:r.maxPct};
 if(r.status==='corrupt'&&raw!==null&&localStorage.getItem(Core.STRUCT_KEY+'.corrupt')===null)localStorage.setItem(Core.STRUCT_KEY+'.corrupt',raw);
}catch(_){}
const structListeners=[];
const structIsDefault=()=>struct.minPct===Core.STRUCT_DEFAULT.minPct&&struct.maxPct===Core.STRUCT_DEFAULT.maxPct;
const structPolicy=()=>Core.pctToPolicy(struct.minPct,struct.maxPct);
/** Apply a pair: refused (returns the error code, nothing stored, nothing recomputed) unless 0 <= min < max <= 200. */
function setStructure(min,max){
 const err=Core.checkStructure(min,max);if(err)return err;
 const a=Number(min),b=Number(max);
 if(a===struct.minPct&&b===struct.maxPct)return null;
 struct={minPct:a,maxPct:b};
 try{if(structIsDefault())localStorage.removeItem(Core.STRUCT_KEY);else localStorage.setItem(Core.STRUCT_KEY,Core.serializeStructure(a,b));}catch(_){}
 for(const f of structListeners)try{f(structPolicy());}catch(e){console.error(e);}
 return null;
}
const resetStructure=()=>setStructure(Core.STRUCT_DEFAULT.minPct,Core.STRUCT_DEFAULT.maxPct);
function persist(){try{localStorage.setItem(KEY,Core.serialize(explicit));}catch(_){}}
function applyDom(){
 const d=document.documentElement;
 syncPresets();
 d.toggleAttribute('data-hide-draw',!layers.drawTools);
 d.toggleAttribute('data-hide-adv',!layers.advancedPanels);
 for(const box of document.querySelectorAll('#settingsDialog [data-pref]'))box.checked=!!layers[box.dataset.pref];
}
function notify(){applyDom();for(const f of listeners)try{f();}catch(e){console.error(e);}}
function set(key,value){
 if(!(key in DEFAULTS))return;
 const v=!!value;if(layers[key]===v&&explicit[key]===v)return;
 const changed=layers[key]!==v;
 layers[key]=v;explicit[key]=v;persist();if(changed)notify();
}
function reset(){explicit={};Object.assign(layers,DEFAULTS);persist();notify();}
// A preset records an explicit choice for every layer.
const PRESETS={compact:DEFAULTS,full:LEGACY_DEFAULTS};
function preset(name){
 const p=PRESETS[name];if(!p)return;
 explicit={...p};Object.assign(layers,p);persist();notify();
}
const presetOf=()=>Object.keys(PRESETS).find(n=>Object.keys(DEFAULTS).every(k=>layers[k]===PRESETS[n][k]))||'';

/* ---- settings drawer --------------------------------------------------- */
const GROUPS=[
 {id:'source',title:'gSource',open:false,build:buildSource},
 {id:'chart',title:'gChart',open:true,pre:buildPresets,rows:[['volume','lyVolume'],['priceLabels','lyPrices'],['inside','lyInside']]},
 {id:'structure',title:'gStructure',open:true,rows:[['mhml','lyMhml'],['internal','lyInternal'],['reversal','lyReversal'],['fvg','lyFvg'],['fvgZones','lyFvgZones']],build:buildStructure},
 {id:'sessions',title:'gSessions',open:false,rows:[['sessions','lySessions']],build:sec=>window.MSASSessions?.settings(sec)},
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
function buildPresets(sec){
 const box=document.createElement('div');box.className='set-row set-presets';box.setAttribute('role','group');box.dataset.i18nAria='viewPreset';box.setAttribute('aria-label',t('viewPreset'));
 for(const [name,key] of [['compact','presetCompact'],['full','presetFull']]){
  const b=document.createElement('button');b.type='button';b.className='upload-btn';b.id='preset_'+name;b.dataset.preset=name;b.dataset.i18n=key;b.textContent=t(key);
  b.addEventListener('click',()=>preset(name));box.append(b);
 }
 sec.append(box,span('presetNote','set-note'));
}
function syncPresets(){for(const b of document.querySelectorAll('#settingsDialog [data-preset]'))b.setAttribute('aria-pressed',String(b.dataset.preset===presetOf()));}
// MSS pullback filter (delta). Both fields are validated together; a valid pair is applied at once, an invalid one only shows the message.
function buildStructure(sec){
 const box=document.createElement('fieldset');box.className='set-struct';box.id='structFilter';
 const lg=document.createElement('legend');lg.dataset.i18n='structTitle';lg.textContent=t('structTitle');
 const mk=(id,key,value)=>{
  const l=document.createElement('label');l.className='set-row set-num';
  const i=document.createElement('input');i.type='number';i.id=id;i.step='any';i.min='0';i.max=String(Core.STRUCT_LIMIT);i.inputMode='decimal';i.value=String(value);
  i.setAttribute('aria-describedby','structMsg');l.append(span(key),i);return [l,i];
 };
 const [lMin,min]=mk('structMin','structMin',struct.minPct),[lMax,max]=mk('structMax','structMax',struct.maxPct);
 const msg=document.createElement('p');msg.id='structMsg';msg.className='set-note set-struct-msg';msg.setAttribute('role','status');msg.setAttribute('aria-live','polite');
 let shown=null;                                   // the error code on display (null = none), kept so a language switch re-renders it
 const paint=()=>{
  box.dataset.invalid=shown?'1':'0';min.setAttribute('aria-invalid',String(!!shown));max.setAttribute('aria-invalid',String(!!shown));
  msg.textContent=shown?t('structErr_'+shown):'';
 };
 const commit=()=>{shown=Core.checkStructure(min.value,max.value);if(!shown)shown=setStructure(min.value,max.value);paint();};
 for(const i of [min,max]){i.addEventListener('input',()=>{shown=Core.checkStructure(min.value,max.value);paint();});i.addEventListener('change',commit);
  i.addEventListener('keydown',e=>{if(e.key==='Enter')commit();});}
 const reset=document.createElement('button');reset.type='button';reset.id='structReset';reset.className='upload-btn';reset.dataset.i18n='structReset';reset.textContent=t('structReset');
 reset.addEventListener('click',()=>{resetStructure();syncStructure();});
 box.append(lg,lMin,lMax,msg,span('structExplain','set-note'),span('structServerNote','set-note'),reset);sec.append(box);
 syncStructure=()=>{min.value=String(struct.minPct);max.value=String(struct.maxPct);shown=null;paint();};
 relabelStructure=paint;
}
let syncStructure=()=>{},relabelStructure=()=>{};
function buildSource(sec){
 const dl=document.createElement('dl');dl.className='set-info';
 for(const [id,key] of [['dataset','srcDataset'],['provider','srcProvider'],['symbol','srcSymbol'],['timeframe','srcTimeframe'],['zone','srcZone'],['transport','srcTransport'],['status','srcStatus'],['fresh','srcFresh'],['continuity','srcContinuity']]){
  const dt=document.createElement('dt');dt.dataset.i18n=key;dt.textContent=t(key);
  const dd=document.createElement('dd');dd.id='srcInfo_'+id;dd.className='mono';dd.textContent='—';dl.append(dt,dd);
 }
 sec.append(dl);
 // A dataset without a time zone: the user may name it (kept per dataset); it is never guessed.
 const l=document.createElement('label');l.className='set-row';l.id='zoneRow';
 const sel=document.createElement('select');sel.id='dataZone';sel.append(new Option(t('zoneNone'),''));sel.options[0].dataset.i18n='zoneNone';
 for(const z of MT.ZONES)sel.append(new Option(z==='NY'?'New York':z,z));
 sel.addEventListener('change',()=>{const info=window.MSASStudio?.sourceInfo();if(info?.zoneOpen)MT.setZone(info.base,sel.value||null);});
 l.append(span('zoneRow'),sel);const note=span('zoneNote','set-note');note.id='zoneNote';sec.append(l,note);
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
 const about=document.createElement('p');about.id='settingsAbout';about.className='set-about mono';
 const body=document.createElement('div');body.className='set-body';
 for(const g of GROUPS){
  const d=document.createElement('details');d.className='set-group';d.dataset.group=g.id;d.open=g.open;
  const sum=document.createElement('summary');sum.dataset.i18n=g.title;sum.textContent=t(g.title);d.append(sum);
  g.pre?.(d);
  for(const [p,k] of g.rows||[])d.append(row(p,k));
  if(g.note)d.append(span(g.note,'set-note'));
  g.build?.(d);body.append(d);
 }
 const foot=document.createElement('div');foot.className='set-foot';
 const r=document.createElement('button');r.type='button';r.id='settingsReset';r.className='upload-btn';r.dataset.i18n='settingsReset';r.textContent=t('settingsReset');r.addEventListener('click',reset);
 const c=document.createElement('button');c.type='button';c.id='settingsDone';c.className='modal-primary';c.dataset.i18n='settingsClose';c.textContent=t('settingsClose');c.addEventListener('click',close);
 foot.append(r,c);
 dialog.append(head,note,about,body,foot);document.body.append(dialog);
 // Backdrop click closes; Esc closes natively. Focus returns to the opener.
 dialog.addEventListener('click',e=>{if(e.target===dialog)close();});
 dialog.addEventListener('close',()=>{opener?.focus?.();opener=null;});
 $('openSettings')?.addEventListener('click',open);
}
// About / build line: version from /api/health (the VERSION file); `build` ({commit, arch, built}) is shown when the server sends it.
let health=null,healthAt=0;
function aboutParts(){
 const meta=document.querySelector('meta[name="msas-version"]')?.content||'';
 return {version:health?.version||meta||'',schema:health?.schema_version||'',
  mode:window.MSASOfflineAPI?'aboutStandalone':window.MSASNativeBridge?'aboutDesktop':'aboutServer',build:health&&typeof health.build==='object'?health.build:null};
}
function renderAbout(){
 const e=$('settingsAbout');if(!e)return;
 const a=aboutParts(),bits=[t('aboutApp',{version:a.version||t('aboutUnknown')}),t(a.mode)];
 if(a.schema)bits.push(t('aboutSchema',{schema:a.schema}));
 if(a.build?.commit)bits.push(t('aboutCommit',{commit:String(a.build.commit).slice(0,12)}));
 if(a.build?.arch)bits.push(String(a.build.arch));
 e.textContent=bits.join(' · ');e.dataset.version=a.version;e.title=a.build?JSON.stringify(a.build):'';
}
async function loadHealth(){
 if(window.MSASOfflineAPI||(health&&Date.now()-healthAt<60000))return;
 healthAt=Date.now();
 try{const r=await fetch('/api/health',{cache:'no-store'});if(r.ok)health=await r.json();}catch(_){}
 renderAbout();
}
function open(){
 if(dialog.open)return;
 opener=document.activeElement instanceof HTMLElement?document.activeElement:$('openSettings');
 applyDom();syncExternal();syncStructure();refreshSource();renderAbout();loadHealth();dialog.showModal();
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
 relabelStructure();window.MSASSessions?.relabel();
 for(const e of dialog.querySelectorAll('[data-i18n-aria]'))e.setAttribute('aria-label',t(e.dataset.i18nAria));
 $('settingsClose').setAttribute('aria-label',t('settingsClose'));
 syncExternal();refreshSource();renderBadge();renderAbout();
}

/* ---- live status badge ------------------------------------------------ */
let injected=null;                         // test hook / explicit view: {status,transport,freshness_ms,detail}
let server=null,serverAt=0,fetchedKey='',inflight=false,tick=0;
const POLL_TIMEOUT_MS=3000;
function liveKey(){return window.MSASLive?.status().key||'';}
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
 // The status poll is the fresher source; until it answers (or when it fails) the snapshot flags the controller holds are used.
 const st=server?.structure;
 const uncertain=server?st?.continuity==='uncertain':!!c.uncertain;
 const gaps=server?Number(st?.unresolved_gaps??server.gaps??0):Number(c.gaps||0);
 const cached=server?!!server.cached:!!c.cached;
 // The reported age was true when the poll answered; it keeps growing while no newer poll arrives (a hung server must not read 0.0 s).
  const fresh=server&&server.freshness_ms!=null&&Number.isFinite(Number(server.freshness_ms))?Number(server.freshness_ms)+Math.max(0,performance.now()-serverAt):server?.freshness_ms;
 return {status,transport:server?.transport,freshness_ms:fresh,detail:c.detail||server?.detail||'',
  cached,continuity:uncertain?'uncertain':'continuous',gaps};
}
function contText(view){
 if(view.continuity!=='uncertain')return '';
 return view.gaps>0?t('contGaps',{count:view.gaps}):t('contUncertain');
}
// The chart's last-price line shows the feed state (UI-02): repaint it when that state, or the age of a not-live feed, changes.
let paintedState=null;
function repaintChart(sig){if(sig!==paintedState){paintedState=sig;window.MSASStudio?.redraw?.();}}
function renderBadge(){
 const badge=$('feedState');if(!badge)return;
 const view=currentView();
 badge.hidden=!view;if(!view){repaintChart('');return;}
 const s=classify(view);
 const label=stateLabel(s),age=ageText(view.freshness_ms),tr=view.transport==='ws'?'WS':view.transport==='rest'?'REST':'',cont=contText(view);
 repaintChart(['live','uncertain','unverified'].includes(s)?s:s+'|'+age);
 badge.dataset.status=s;
 badge.dataset.continuity=view.continuity==='uncertain'?'uncertain':'continuous';
 badge.dataset.cached=view.cached?'1':'0';
 badge.querySelector('b').textContent=label;
 badge.querySelector('em').textContent=[age,tr].filter(Boolean).join(' · ');
 const u=badge.querySelector('u');if(u)u.textContent=cont;
 // Three distinct facts in the tooltip: the feed (state, source age, transport), the structure (continuity), the cache.
 badge.title=[label,
  t('tipFeed',{age:age?t('freshAge',{age}):t('freshUnknown'),transport:transportText(view.transport)}),
  t('tipStructure',{state:view.continuity==='uncertain'?t('contUncertainLong',{count:view.gaps||0}):t('contContinuous')}),
  view.cached?t('tipCached'):'',view.detail].filter(Boolean).join('\n');
 badge.dataset.freshness=view.freshness_ms==null?'':String(view.freshness_ms);
 window.MSASLive?.refresh?.();                      // the source-bar pill and the mode badge follow the same truth
}
function liveState(){const v=currentView();return v?classify(v):null;}
function liveLabel(){const s=liveState();return s?stateLabel(s):null;}
// State, localized label and formatted age of the feed behind the chart (null for a replay): read by the last-price line (UI-02).
function liveInfo(){const v=currentView();if(!v)return null;const s=classify(v);return {state:s,label:stateLabel(s),age:ageText(v.freshness_ms)};}
function transportText(v){return v==='ws'?t('transportWs'):v==='rest'?t('transportRest'):t('srcNone');}
function refreshSource(){
 if(!dialog)return;
 const info=window.MSASStudio?.sourceInfo?.()||{},view=currentView(),set=(id,v)=>{const e=$('srcInfo_'+id);if(e)e.textContent=v||t('srcNone');};
 set('dataset',info.name);set('provider',info.provider);set('symbol',info.symbol);set('timeframe',info.timeframe);
 set('zone',info.zoneOpen?t('zoneUnknown'):info.zone);$('zoneRow').hidden=$('zoneNote').hidden=!info.zoneOpen;$('dataZone').value=info.zoneOpen&&MT.zoneOf(info.base)||'';
 set('transport',view?transportText(view.transport):t('transportReplay'));
 set('status',view?stateLabel(classify(view)):t('transportReplay'));
 set('fresh',view&&view.freshness_ms!=null?ageText(view.freshness_ms):'');
 set('continuity',view?(view.continuity==='uncertain'?t('contUncertainLong',{count:view.gaps||0}):t('contContinuous')):'');
}
async function poll(){
 const key=liveKey();
 if(!key||injected||inflight||window.MSASOfflineAPI){if(!key)server=null;return;}
 inflight=true;
 try{
  const ac=new AbortController(),to=setTimeout(()=>ac.abort(),POLL_TIMEOUT_MS);   // a hung request must not freeze the badge
  try{
   const r=await fetch('/api/live/status?subscription_id='+encodeURIComponent(key),{cache:'no-store',signal:ac.signal});
   if(r.ok&&liveKey()===key){server=await r.json();serverAt=performance.now();}else server=null;
  }finally{clearTimeout(to);}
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
// Chart 2 (static/layout.js) shows with the host page's settings; nothing is stored here, the host owns them.
function adopt(l,s){
 let changed=false;for(const k of Object.keys(DEFAULTS))if(typeof l[k]==='boolean'&&layers[k]!==l[k]){layers[k]=l[k];changed=true;}
 if(changed)notify();
 if(s&&!Core.checkStructure(s.minPct,s.maxPct)&&(s.minPct!==struct.minPct||s.maxPct!==struct.maxPct)){struct={minPct:s.minPct,maxPct:s.maxPct};for(const f of structListeners)f(structPolicy());}
}
window.MSASSettings={
 adopt,
 structure:{get:()=>({...struct}),policy:structPolicy,set:setStructure,reset:resetStructure,isDefault:structIsDefault,key:Core.STRUCT_KEY,onChange:f=>structListeners.push(f),sync:()=>syncStructure()},
 version:Core.SCHEMA,key:KEY,defaults:DEFAULTS,legacyDefaults:LEGACY_DEFAULTS,layers,get:k=>layers[k],set,reset,preset,open,close,relabel,
 explicit:()=>({...explicit}),status:()=>prefStatus,view:presetOf,
 onChange:f=>listeners.push(f),setLiveStatus,classify,liveState,liveLabel,liveInfo,delayedMs:DELAYED_MS,staleMs:STALE_MS
};
})();
