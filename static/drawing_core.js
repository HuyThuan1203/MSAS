/* Pure logic of the chart drawing tools (Feedback 4, A1-A13): no DOM, no canvas, no storage access, never an engine input.
 *
 * Magnet  : snapTarget() picks ONE Open/High/Low/Close of a drawn candle (never one right of the cursor `current`) by screen distance.
 *           Enter radius < leave radius, and another target must be clearly nearer than the held one, so the choice never flickers.
 * Shift   : axisLock() + resolvePoint() keep the second anchor exactly horizontal (same price) or vertical (same time and offset).
 * Stored  : everything read from localStorage (drawings, presets, last-used looks) passes normalize*() first. Unknown fields are
 *           dropped, numbers clamped, colours must be #rrggbb, texts and counts are capped. These functions never throw on any input.
 * History : diff() / applyChanges() work per drawing id, so undo and saving never overwrite what another chart pane changed.
 */
(function(root,factory){
 const api=factory();
 if(typeof module==='object'&&module.exports)module.exports=api;
 root.MSASDrawingCore=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const COLORS=['#1f4e8c','#c0392b','#1e8449','#b9770e','#6c3483','#111111'];
const FIELDS=['open','high','low','close'];
const POINTS=new Map([['trend',2],['ray',2],['hline',1],['vline',1],['rect',2],['fib',2],['measure',2],['text',1]]);
const DASHES=['solid','dashed','dotted'];
const LIMITS={items:1000,text:200,lines:6,levels:24,levelText:40,presets:100,name:40};
const MOUSE={enter:12,leave:18},TOUCH={enter:22,leave:32};   // screen pixels
const SWITCH=4;                                              // px a new target must be nearer than the held one (less when both are close together)
const LEVELS=[0,.236,.382,.5,.618,.786,1,1.272,1.618,2.618];

/* ---- validation ------------------------------------------------------ */
const isObj=v=>!!v&&typeof v==='object'&&!Array.isArray(v);
const hex=(v,def)=>typeof v==='string'&&/^#[0-9a-f]{6}$/i.test(v)?v.toLowerCase():def;
const num=(v,min,max,def)=>typeof v==='number'&&Number.isFinite(v)?Math.min(max,Math.max(min,v)):def;
const bool=(v,def)=>typeof v==='boolean'?v:def;
const oneOf=(v,list,def)=>list.includes(v)?v:def;
const isId=v=>typeof v==='string'&&/^[\w-]{1,64}$/.test(v);
function cleanText(v,max=LIMITS.text,lines=1){
 if(typeof v!=='string')return '';
 const s=v.slice(0,max*4).replace(/\r\n?/g,'\n').replace(/[\u0000-\u0009\u000b-\u001f\u007f-\u009f]/g,' ').split('\n').slice(0,lines).join('\n');
 return [...s].slice(0,max).join('').trim();
}
const defaultLevels=()=>LEVELS.map(v=>({v,on:v<=1,color:'',text:''}));
// Every level has an id, so an edit, its undo and another chart pane always mean the same level, whatever its place or value. Levels
// stored without one get it from their place, the same in both panes.
function normalizeLevels(raw){
 const used=new Set();
 return (Array.isArray(raw)?raw:defaultLevels()).slice(0,LIMITS.levels).filter(l=>isObj(l)&&Number.isFinite(l.v)).map((l,i)=>({id:uniqueId(isId(l.id)?l.id:'l'+i,used),v:num(l.v,-100,100,0),on:bool(l.on,true),color:hex(l.color,''),text:cleanText(l.text,LIMITS.levelText)}));
}
/* A look = {color, style}. Colour '' in a style means "same as the line". A drawing saved before Feedback 4 has no style: the
 * defaults here are its old look (A12); defaultLook() is what a new drawing starts with. */
function normalizeLook(type,raw){
 const r=isObj(raw)?raw:{},s=isObj(r.style)?r.style:{},line=type!=='text',box=type==='rect'||type==='fib'||type==='measure';
 const style={};
 if(line){style.width=num(s.width,.5,10,type==='fib'?1:1.6);style.dash=oneOf(s.dash,DASHES,'solid');style.opacity=num(s.opacity,0,1,1);}
 if(box||!line){style.fill=bool(s.fill,true);style.fillOpacity=num(s.fillOpacity,0,1,type==='rect'?.14:type==='fib'?.1:type==='measure'?.16:.75);}
 if(type==='rect'||!line)style.fillColor=hex(s.fillColor,type==='text'?'#ffffff':'');
 if(type==='fib'){style.levels=normalizeLevels(s.levels);style.showValue=bool(s.showValue,true);style.showPrice=bool(s.showPrice,true);}
 if(type!=='measure'){style.textSize=Math.round(num(s.textSize,8,48,12));style.textColor=hex(s.textColor,'');}
 if(line&&type!=='measure'){
  style.textH=oneOf(s.textH,['left','center','right'],type==='vline'?'right':'center');
  style.textV=oneOf(s.textV,['top','middle','bottom'],type==='rect'?'middle':'top');
 }
 return {color:hex(r.color,COLORS[0]),style};
}
function defaultLook(type){return normalizeLook(type,{style:{width:type==='fib'?1:2}});}
function sameLook(a,b){const text=l=>JSON.stringify([l.color,l.style],(k,v)=>k==='id'?undefined:v);return text(a)===text(b);}   // level ids are not a look
const isPoint=p=>isObj(p)&&typeof p.t==='string'&&p.t.length<=40&&Number.isFinite(p.d)&&Math.abs(p.d)<=1e6&&Number.isFinite(p.p)&&Math.abs(p.p)<=1e15;
function normalizeItem(raw,fallbackId){
 if(!isObj(raw)||!POINTS.has(raw.type))return null;
 const n=POINTS.get(raw.type),pts=raw.pts;
 if(!Array.isArray(pts)||pts.length<n||!pts.slice(0,n).every(isPoint))return null;
 const text=cleanText(raw.text,LIMITS.text,LIMITS.lines);
 if(raw.type==='text'&&!text)return null;
 const id=isId(raw.id)?raw.id:fallbackId;
 return {id,type:raw.type,pts:pts.slice(0,n).map(p=>({t:p.t,d:p.d,p:p.p})),...normalizeLook(raw.type,raw),text:raw.type==='measure'?'':text,locked:raw.locked===true};
}
// `id`, or the first free variation of it. Counts up, so it always ends (stored ids are untrusted and may already look like a variation).
function uniqueId(id,used){let out=id;for(let n=1;used.has(out);n++)out=id.slice(0,50)+'_'+n;used.add(out);return out;}
function normalizeItems(raw){
 const out=[],ids=new Set();
 if(!Array.isArray(raw))return out;
 for(let i=0;i<raw.length&&out.length<LIMITS.items;i++){
  let it=null;try{it=normalizeItem(raw[i],'x'+i);}catch(_){}
  if(!it)continue;
  it.id=uniqueId(it.id,ids);out.push(it);   // two drawings must never share an id (selection and undo go by id)
 }
 return out;
}
function parse(text,normalize){let v=null;try{v=JSON.parse(text);}catch(_){}return normalize(v);}

/* ---- coordinates ------------------------------------------------------ */
// q = {candles, current, geo:{left,top,bottom,innerH,step,first,count,min,max,xAt,yAt}}
function freePoint(x,y,q){
 const {geo}=q,fi=(x-geo.left)/geo.step+geo.first-.5,base=Math.max(0,Math.min(q.current,Math.round(fi)));
 return {t:q.candles[base].time,d:fi-base,p:geo.max-(y-geo.top)/geo.innerH*(geo.max-geo.min)};
}
// Horizontal distance to the drawn candle (its body width), so a wide candle does not force the pointer onto its thin centre line.
const outside=(x,xc,geo)=>Math.max(0,Math.abs(x-xc)-geo.step*.4);
/* The O/H/L/C value under the pointer, or null. prev = the target held until now ({i,field}).
 * radius.enter < radius.leave; `only` restricts the search to one candle index with a free x (Shift vertical). */
function snapTarget(x,y,q,prev=null,radius=MOUSE,only=null){
 const {geo,candles,current}=q,lo=Math.max(0,geo.first),hi=Math.min(current,candles.length-1,geo.first+geo.count-1);
 const at=(i,field)=>{
  const xc=geo.xAt(i),v=candles[i][field],py=geo.yAt(v);
  if(!(py>=geo.top&&py<=geo.bottom))return null;   // a price outside a manual range is not on screen: never snap to it
  return {i,field,t:candles[i].time,p:v,x:xc,y:py,dist:Math.hypot(only===null?outside(x,xc,geo):0,py-y),off:Math.abs(x-xc)};
 };
 const span=Math.ceil(radius.enter/geo.step)+1,mid=Math.round((x-geo.left)/geo.step+geo.first-.5);
 const from=only===null?Math.max(lo,mid-span):only,to=only===null?Math.min(hi,mid+span):only;
 let best=null;
 for(let i=from;i<=to;i++){
  if(i<lo||i>hi)continue;
  for(const f of FIELDS){const c=at(i,f);if(c&&c.dist<=radius.enter&&(!best||c.dist<best.dist||c.dist===best.dist&&c.off<best.off))best=c;}
 }
 return keepOrSwitch(prev&&prev.i>=lo&&prev.i<=hi&&(only===null||prev.i===only)&&FIELDS.includes(prev.field)?at(prev.i,prev.field):null,best,radius);
}
function keepOrSwitch(held,best,radius){
 if(!held||held.dist>radius.leave)return best;
 if(!best)return held;
 // Two targets close together on screen need a smaller margin, otherwise the second could never be reached.
 const margin=Math.min(SWITCH,.3*Math.hypot(best.x-held.x,best.y-held.y));
 return best.dist+margin<held.dist?best:held;
}
// 'h' below 40 degrees, 'v' above 50; between them the previous axis stays.
function axisLock(dx,dy,prev=null){
 const ax=Math.abs(dx),ay=Math.abs(dy);
 if(!ax&&!ay)return prev||'h';
 const a=Math.atan2(ay,ax)*180/Math.PI;
 return a<40?'h':a>50?'v':prev||(a<=45?'h':'v');
}
/* Pointer -> data point. q adds {x, y, magnet, radius, prev, anchor, shift, axis}.
 * anchor = the other end of a line; with q.shift its price (h) or its time (v) is copied exactly and wins over the magnet,
 * which then only acts on the free axis. -> {pt, snap, axis}; snap = what the marker shows ({x,y,p,t,field}) or null. */
function resolvePoint(q){
 const {x,y,geo,candles,current,anchor,radius=MOUSE}=q;
 if(q.shift&&anchor){
  const ai=q.indexOf(anchor.t);
  if(ai!==undefined){
   const ax=geo.xAt(ai+anchor.d),ay=geo.yAt(anchor.p),axis=axisLock(x-ax,y-ay,q.axis);
   if(axis==='h'){
    const pt=freePoint(x,y,q);pt.p=anchor.p;let snap=null;
    if(q.magnet){
     const at=i=>({i,field:null,t:candles[i].time,p:pt.p,x:geo.xAt(i),y:ay,dist:outside(x,geo.xAt(i),geo)});
     const near=at(Math.max(0,Math.min(current,Math.round((x-geo.left)/geo.step+geo.first-.5))));
     snap=keepOrSwitch(q.prev&&q.prev.i<=current?at(q.prev.i):null,near.dist<=radius.enter?near:null,radius);
     if(snap){pt.t=snap.t;pt.d=0;}
    }
    return {pt,snap,axis};
   }
   const pt={t:anchor.t,d:anchor.d,p:freePoint(x,y,q).p},i=ai+Math.round(anchor.d);
   const s=q.magnet?snapTarget(x,y,q,q.prev,radius,i):null;
   if(s)pt.p=s.p;
   return {pt,snap:s&&{...s,x:ax},axis};
  }
 }
 const snap=q.magnet?snapTarget(x,y,q,q.prev,radius):null;
 return {pt:snap?{t:snap.t,d:0,p:snap.p}:freePoint(x,y,q),snap,axis:null};
}
// Move a stored point by whole or fractional bars and a price difference; the base candle never lies right of `current`.
function shiftPoint(pt,index,bars,dp,q){
 const i=index+pt.d+bars,base=Math.max(0,Math.min(q.current,Math.round(i)));
 return {t:q.candles[base].time,d:i-base,p:pt.p+dp};
}

/* ---- Fibonacci -------------------------------------------------------- */
// Level 0 at the second point, 1 at the first (TradingView). Enabled levels, ascending.
function fibLevels(item){
 const [a,b]=item.pts;
 return item.style.levels.filter(l=>l.on).map(l=>({...l,color:l.color||item.color,price:l.v===1?a.p:b.p+(a.p-b.p)*l.v})).sort((m,n)=>m.v-n.v);
}
function fibLabel(l,style,fmt){
 const n=String(+l.v.toFixed(4)),price=style.showPrice?fmt(l.price):'';
 return [l.text,style.showValue?n:'',price&&(style.showValue?`(${price})`:price)].filter(Boolean).join(' ');
}

/* ---- history ---------------------------------------------------------- */
function diff(before,after){
 const out=[],a=new Map(before.map((d,i)=>[d.id,i])),b=new Map(after.map((d,i)=>[d.id,i]));
 before.forEach((d,i)=>{if(!b.has(d.id))out.push({id:d.id,at:i,before:d,after:null});});
 after.forEach((d,i)=>{
  if(!a.has(d.id)){out.push({id:d.id,at:i,before:null,after:d});return;}
  const old=before[a.get(d.id)];if(JSON.stringify(old)!==JSON.stringify(d))out.push({id:d.id,at:a.get(d.id),before:old,after:d});
 });
 return JSON.parse(JSON.stringify(out));
}
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
// Fields of `cur` that differ between `from` and `to`, taken from `to`. `mineOnly`: except where `cur` no longer holds the value of `from`.
function mergeFields(cur,from,to,mineOnly){
 const out={...cur};
 for(const k of Object.keys(to))if(!same(from[k],to[k])&&!(mineOnly&&!same(cur[k],from[k])))out[k]=to[k];
 return out;
}
/* The same for the level list, by level id: changed levels per field; a removed level goes, whoever edited it since; an added one is put
 * after the level it followed (never above the limit); a change of a level that is gone is dropped; levels added elsewhere stay. */
function mergeLevels(cur,from,to,mineOnly){
 if(same(cur,from))return to;
 const old=new Map(from.map(l=>[l.id,l])),kept=new Set(to.map(l=>l.id)),out=cur.filter(l=>kept.has(l.id)||!old.has(l.id));
 to.forEach((l,n)=>{
  const i=out.findIndex(x=>x.id===l.id),was=old.get(l.id);
  if(was){if(i>=0)out[i]=mergeFields(out[i],was,l,mineOnly);else if(!cur.some(x=>x.id===l.id))return;}
  else if(i<0&&out.length<LIMITS.levels){
   let at=0;for(let k=n-1;k>=0&&!at;k--)at=out.findIndex(x=>x.id===to[k].id)+1;
   out.splice(at,0,l);
  }
 });
 return out;
}
/* `cur` with what changed between `from` and `to`: per field, per style key and per Fibonacci level; the anchors are one field. So an edit,
 * its undo and a preview never carry along what another pane changed on the same drawing. `mineOnly` (undo / redo) also leaves a field alone
 * that the other pane set to something else in the meantime; a new edit always wins. */
function merge(cur,from,to,mineOnly=false){
 const {style,...rest}=to,out=mergeFields(cur,from,rest,mineOnly),{levels,...plain}=style;
 out.style=mergeFields(cur.style,from.style,plain,mineOnly);
 if(levels)out.style.levels=mergeLevels(cur.style.levels,from.style.levels,levels,mineOnly);
 return JSON.parse(JSON.stringify(out));
}
// side 'after' = do / redo, 'before' = undo; mineOnly: see merge(). Only the listed drawings change; an edit of a drawing deleted meanwhile is dropped.
function applyChanges(list,changes,side,mineOnly=false){
 const out=list.slice();
 for(const c of changes){
  const i=out.findIndex(d=>d.id===c.id),target=c[side]&&JSON.parse(JSON.stringify(c[side]));
  if(!target){if(i>=0)out.splice(i,1);}
  else if(i>=0)out[i]=c.before&&c.after?merge(out[i],c[side==='after'?'before':'after'],target,mineOnly):target;
  else if(!c.before||!c.after)out.splice(Math.min(c.at,out.length),0,target);
 }
 return out;
}

/* ---- presets and last-used looks -------------------------------------- */
function normalizePresets(raw){
 const out=[],seen=new Set(),def=new Set(),ids=new Set(),list=isObj(raw)&&Array.isArray(raw.presets)?raw.presets:[];
 for(let i=0;i<list.length&&out.length<LIMITS.presets;i++){
  const r=list[i];if(!isObj(r)||!POINTS.has(r.tool))continue;
  const name=cleanText(r.name,LIMITS.name),key=r.tool+'\n'+name;if(!name||seen.has(key))continue;
  const id=uniqueId(isId(r.id)?r.id:'p'+i,ids);
  const isDef=r.def===true&&!def.has(r.tool);if(isDef)def.add(r.tool);
  seen.add(key);out.push({id,tool:r.tool,name,def:isDef,...normalizeLook(r.tool,r)});
 }
 return {v:1,presets:out};
}
// Every operation returns {store, id?, error?} and leaves its input unchanged.
function savePreset(store,tool,rawName,look,newId){
 const name=cleanText(rawName,LIMITS.name);
 if(!POINTS.has(tool)||!name)return {store,error:'name'};
 const old=store.presets.find(p=>p.tool===tool&&p.name===name),l=normalizeLook(tool,look);
 if(old)return {store:{v:1,presets:store.presets.map(p=>p===old?{...p,...l}:p)},id:old.id};
 if(store.presets.length>=LIMITS.presets)return {store,error:'full'};
 return {store:{v:1,presets:[...store.presets,{id:newId,tool,name,def:false,...l}]},id:newId};
}
function renamePreset(store,id,rawName){
 const name=cleanText(rawName,LIMITS.name),p=store.presets.find(x=>x.id===id);
 if(!p||!name)return {store,error:'name'};
 if(store.presets.some(x=>x!==p&&x.tool===p.tool&&x.name===name))return {store,error:'exists'};
 return {store:{v:1,presets:store.presets.map(x=>x===p?{...p,name}:x)},id};
}
function deletePreset(store,id){return {store:{v:1,presets:store.presets.filter(p=>p.id!==id)}};}
function setDefaultPreset(store,id,on){
 const p=store.presets.find(x=>x.id===id);if(!p)return {store};
 return {store:{v:1,presets:store.presets.map(x=>x.tool===p.tool?{...x,def:!!on&&x===p}:x)},id};
}
const defaultPreset=(store,tool)=>store.presets.find(p=>p.tool===tool&&p.def)||null;
function normalizePrefs(raw){
 const r=isObj(raw)?raw:{},last={};
 for(const type of POINTS.keys())if(isObj(r.last)&&Object.prototype.hasOwnProperty.call(r.last,type)&&isObj(r.last[type]))last[type]=normalizeLook(type,r.last[type]);
 return {v:1,magnet:r.magnet===true,last};
}

/* ---- floating toolbar -------------------------------------------------- */
// Top-left corner for a w x h bar next to `box` without touching it: above, below, right, left; if none fits, `dock` (outside the plot).
function barPosition(box,w,h,area,dock,gap=14){
 const clamp=(v,a,b)=>Math.max(a,Math.min(b,v)),cx=clamp((box.x1+box.x2)/2-w/2,area.left,Math.max(area.left,area.right-w)),cy=clamp((box.y1+box.y2)/2-h/2,area.top,Math.max(area.top,area.bottom-h));
 const x1=clamp(box.x1,area.left,area.right),x2=clamp(box.x2,area.left,area.right),y1=clamp(box.y1,area.top,area.bottom),y2=clamp(box.y2,area.top,area.bottom);
 for(const p of [{x:cx,y:y1-gap-h},{x:cx,y:y2+gap},{x:x2+gap,y:cy},{x:x1-gap-w,y:cy}])
  if(p.x>=area.left&&p.x+w<=area.right&&p.y>=area.top&&p.y+h<=area.bottom)return p;
 return {x:dock.x,y:dock.y};
}
return {COLORS,FIELDS,POINTS,DASHES,LIMITS,MOUSE,TOUCH,LEVELS,hex,cleanText,normalizeLook,defaultLook,sameLook,normalizeItem,normalizeItems,parse,
 freePoint,snapTarget,axisLock,resolvePoint,shiftPoint,fibLevels,fibLabel,diff,merge,applyChanges,
 normalizePresets,savePreset,renamePreset,deletePreset,setDefaultPreset,defaultPreset,normalizePrefs,barPosition};
});
