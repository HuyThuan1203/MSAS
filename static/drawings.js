/* MSAS chart drawing tools: presentation only, never an engine input.
 *
 * TradingView-style annotations drawn on the replay/live chart: trend line,
 * ray, horizontal and vertical line, rectangle zone, Fibonacci retracement,
 * price-range measure and text note. Points are stored in DATA coordinates
 * (candle time + fractional bar offset, price), so drawings stay attached to
 * the candles through zoom, pan, auto price-scale, resize and live appends.
 * Saved per dataset in localStorage. studio.js calls render() at the end of
 * draw() and gutter() for the toolbar margin; no market-structure logic here.
 */
(function(){
'use strict';
const I=window.MSASI18N;
const $=id=>document.getElementById(id);
const lang=()=>($('languageSelect')?.value==='vi'?'vi':'en');
const t=k=>I.text(k,lang());
const STORE='msas.drawings.v1:';
const COLORS=['#1f4e8c','#c0392b','#1e8449','#b9770e','#6c3483','#111111'];
const FIB=[0,.236,.382,.5,.618,.786,1];
const TWO=new Set(['trend','ray','rect','fib','measure']);
const TOOLS=[
 ['cursor','drawCursor','M5 3l14 9-6 1.5L10 20z'],
 ['trend','drawTrend','M4 19 20 5M4 19h0M20 5h0'],
 ['ray','drawRay','M4 19 15 8m2-2 3-3'],
 ['hline','drawHLine','M3 12h18'],
 ['vline','drawVLine','M12 3v18'],
 ['rect','drawRect','M4 6h16v12H4z'],
 ['fib','drawFib','M3 5h18M3 9h18M3 13h18M3 19h18'],
 ['measure','drawMeasure','M6 4v16M18 4v16M6 12h12m-3-3 3 3-3 3'],
 ['text','drawText','M5 5h14M12 5v14M9 19h6'],
];
let tool='cursor',items=[],key=null,selected=null,draft=null,drag=null,consume=false;
let color=COLORS[0],magnet=false,hidden=false,undo=[],geo=null,info=null,editor=null,map=null,mapFor=null;

/* ---- coordinates ---------------------------------------------------- */
function indexOfTime(time){
 const c=info.candles;
 if(mapFor!==c||map.size!==c.length){map=new Map(c.map((x,i)=>[x.time,i]));mapFor=c;}
 return map.get(time);
}
function toPx(pt){
 const i=indexOfTime(pt.t);if(i===undefined)return null;
 return {x:geo.xAt(i+pt.d),y:geo.yAt(pt.p)};
}
function toPt(x,y){
 const c=info.candles,fi=(x-geo.left)/geo.step+geo.first-.5;
 const base=Math.max(0,Math.min(c.length-1,Math.round(fi)));
 let d=fi-base,p=geo.max-(y-geo.top)/geo.innerH*(geo.max-geo.min);
 if(magnet&&c[base]&&Math.abs(d)<.5){   // snap to the nearest OHLC of the candle under the cursor
  let best=null;for(const k of ['open','high','low','close']){const dy=Math.abs(geo.yAt(c[base][k])-y);if(dy<16&&(!best||dy<best.dy))best={dy,v:c[base][k]};}
  if(best){p=best.v;d=0;}
 }
 return {t:c[base].time,d,p};
}
function local(evt){const r=$('chart').getBoundingClientRect();return {x:evt.clientX-r.left,y:evt.clientY-r.top};}
const inPlot=pt=>geo&&pt.x>=geo.left&&pt.x<=geo.left+geo.innerW&&pt.y>=geo.top&&pt.y<=geo.bottom;

/* ---- persistence and history ---------------------------------------- */
function save(){try{localStorage.setItem(STORE+key,JSON.stringify(items));}catch(_){}}
function load(k){
 key=k;selected=null;draft=null;undo=[];
 try{items=JSON.parse(localStorage.getItem(STORE+k)||'[]');if(!Array.isArray(items))items=[];}catch(_){items=[];}
 items=items.filter(d=>d&&typeof d.type==='string'&&Array.isArray(d.pts)&&d.pts.every(p=>typeof p.t==='string'&&Number.isFinite(p.d)&&Number.isFinite(p.p)));
 syncToolbar();
}
function remember(){undo.push(JSON.stringify(items));if(undo.length>50)undo.shift();}
function commit(){save();refresh();}
function refresh(){window.MSASStudio?.redraw?.();syncToolbar();}

/* ---- geometry / hit testing ----------------------------------------- */
function segDist(p,a,b){
 const dx=b.x-a.x,dy=b.y-a.y,l=dx*dx+dy*dy;let u=l?((p.x-a.x)*dx+(p.y-a.y)*dy)/l:0;u=Math.max(0,Math.min(1,u));
 return Math.hypot(p.x-a.x-u*dx,p.y-a.y-u*dy);
}
function rayEnd(a,b){const dx=b.x-a.x,dy=b.y-a.y,n=Math.hypot(dx,dy)||1,far=4*(geo.w+geo.h);return {x:a.x+dx/n*far,y:a.y+dy/n*far};}
function points(d){const ps=d.pts.map(toPx);return ps.some(p=>!p)?null:ps;}
function fibY(a,b,lv){return b.y+(a.y-b.y)*lv;}   // TradingView: level 0 at the second point, 1 at the first
function hit(d,p){
 const ps=points(d);if(!ps)return false;const [a,b]=ps,tol=6;
 if(d.type==='trend')return segDist(p,a,b)<tol;
 if(d.type==='ray')return segDist(p,a,rayEnd(a,b))<tol;
 if(d.type==='hline')return Math.abs(p.y-a.y)<tol;
 if(d.type==='vline')return Math.abs(p.x-a.x)<tol;
 if(d.type==='text')return p.x>=a.x-4&&p.x<=a.x+(d.w||60)+4&&p.y>=a.y-16&&p.y<=a.y+6;
 const x1=Math.min(a.x,b.x),x2=Math.max(a.x,b.x),y1=Math.min(a.y,b.y),y2=Math.max(a.y,b.y);
 if(d.type==='fib')return p.x>=x1-tol&&p.x<=x2+tol&&FIB.some(lv=>Math.abs(p.y-fibY(a,b,lv))<tol);
 return p.x>=x1-tol&&p.x<=x2+tol&&p.y>=y1-tol&&p.y<=y2+tol;   // rect, measure
}
function handleAt(d,p){const ps=points(d);if(!ps)return -1;return ps.findIndex(q=>Math.hypot(q.x-p.x,q.y-p.y)<8);}

/* ---- rendering ------------------------------------------------------ */
const fmt=v=>Math.abs(v)>=1000?v.toLocaleString('en-US',{maximumFractionDigits:2}):v.toLocaleString('en-US',{maximumFractionDigits:6});
function rgba(hex,a){const n=parseInt(hex.slice(1),16);return `rgba(${n>>16&255},${n>>8&255},${n&255},${a})`;}
function axisPill(ctx,y,label,col){
 ctx.save();ctx.font='bold 10px ui-monospace,monospace';ctx.fillStyle=col;
 const x=geo.left+geo.innerW+3,w=Math.max(40,ctx.measureText(label).width+10);
 ctx.beginPath();ctx.roundRect(x,y-9,w,18,4);ctx.fill();ctx.fillStyle='#fff';ctx.textAlign='left';ctx.fillText(label,x+5,y+3.5);ctx.restore();
}
function paint(ctx,d,isSel){
 const ps=points(d);if(!ps)return;const [a,b]=ps,col=d.color||COLORS[0];
 ctx.strokeStyle=col;ctx.fillStyle=col;ctx.lineWidth=isSel?2.2:1.6;ctx.setLineDash([]);
 const L=geo.left,R=geo.left+geo.innerW;
 if(d.type==='trend'||d.type==='ray'){const e=d.type==='ray'?rayEnd(a,b):b;ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(e.x,e.y);ctx.stroke();}
 else if(d.type==='hline'){ctx.beginPath();ctx.moveTo(L,a.y);ctx.lineTo(R,a.y);ctx.stroke();}
 else if(d.type==='vline'){ctx.beginPath();ctx.moveTo(a.x,geo.top);ctx.lineTo(a.x,geo.bottom);ctx.stroke();}
 else if(d.type==='rect'){ctx.fillStyle=rgba(col,.14);ctx.fillRect(Math.min(a.x,b.x),Math.min(a.y,b.y),Math.abs(b.x-a.x),Math.abs(b.y-a.y));ctx.strokeRect(Math.min(a.x,b.x),Math.min(a.y,b.y),Math.abs(b.x-a.x),Math.abs(b.y-a.y));}
 else if(d.type==='fib'){
  const x1=Math.min(a.x,b.x),x2=Math.max(a.x,b.x),hi=d.pts[0].p,lo=d.pts[1].p;
  ctx.font='10px ui-monospace,monospace';ctx.textAlign='left';
  FIB.forEach((lv,n)=>{const y=fibY(a,b,lv);
   if(n){ctx.fillStyle=rgba(col,n%2?.07:.12);const yp=fibY(a,b,FIB[n-1]);ctx.fillRect(x1,Math.min(y,yp),x2-x1,Math.abs(y-yp));}
   ctx.strokeStyle=col;ctx.lineWidth=lv===.5||lv===.618?1.6:1;ctx.beginPath();ctx.moveTo(x1,y);ctx.lineTo(x2,y);ctx.stroke();
   ctx.fillStyle=col;ctx.fillText(`${lv} (${fmt(lo+(hi-lo)*lv)})`,x1+3,y-3);});
 }
 else if(d.type==='measure'){
  const dp=d.pts[1].p-d.pts[0].p,pct=d.pts[0].p?dp/d.pts[0].p*100:0,bars=Math.round((indexOfTime(d.pts[1].t)+d.pts[1].d)-(indexOfTime(d.pts[0].t)+d.pts[0].d));
  const c=dp>=0?'#1e6fb8':'#b03a3a';ctx.fillStyle=rgba(c,.16);ctx.strokeStyle=c;
  ctx.fillRect(Math.min(a.x,b.x),Math.min(a.y,b.y),Math.abs(b.x-a.x),Math.abs(b.y-a.y));
  ctx.beginPath();ctx.moveTo((a.x+b.x)/2,a.y);ctx.lineTo((a.x+b.x)/2,b.y);ctx.stroke();
  const label=`${dp>=0?'+':''}${fmt(dp)} (${pct>=0?'+':''}${pct.toFixed(2)}%) · ${bars} ${t('drawBars')}`;
  ctx.font='bold 11px ui-monospace,monospace';const w=ctx.measureText(label).width+12,lx=(a.x+b.x)/2-w/2,ly=dp>=0?Math.min(a.y,b.y)-24:Math.max(a.y,b.y)+6;
  ctx.fillStyle=c;ctx.beginPath();ctx.roundRect(lx,ly,w,18,4);ctx.fill();ctx.fillStyle='#fff';ctx.textAlign='left';ctx.fillText(label,lx+6,ly+13);
 }
 else if(d.type==='text'){
  ctx.font='bold 12px system-ui,sans-serif';const w=ctx.measureText(d.text||'').width;d.w=w;
  ctx.fillStyle='rgba(255,255,255,.75)';ctx.fillRect(a.x-3,a.y-14,w+6,18);ctx.fillStyle=col;ctx.textAlign='left';ctx.fillText(d.text||'',a.x,a.y);
 }
 if(isSel){ctx.fillStyle='#fff';ctx.strokeStyle=col;ctx.lineWidth=1.5;for(const q of ps){ctx.beginPath();ctx.arc(q.x,q.y,4.5,0,Math.PI*2);ctx.fill();ctx.stroke();}}
}
function render(ctx,g,ctxInfo){
 geo=g;info=ctxInfo;
 if(ctxInfo.key!==key)load(ctxInfo.key);
 if(!info.candles.length)return;
 ctx.save();ctx.beginPath();ctx.rect(g.left,g.top,g.innerW,g.innerH);ctx.clip();
 const list=hidden?[]:items;
 for(const d of list)paint(ctx,d,d.id===selected);
 if(draft)paint(ctx,draft,true);
 ctx.restore();
 for(const d of list){   // price labels on the axis for horizontal levels
  if(d.type!=='hline')continue;const p=toPx(d.pts[0]);if(p&&p.y>=g.top&&p.y<=g.bottom)axisPill(ctx,p.y,fmt(d.pts[0].p),d.color||COLORS[0]);
 }
}

/* ---- interaction ---------------------------------------------------- */
function newDrawing(type,pt){return {id:'d'+Date.now().toString(36)+Math.random().toString(36).slice(2,6),type,color,pts:TWO.has(type)?[pt,{...pt}]:[pt]};}
function setTool(next){
 tool=next;draft=null;closeEditor();if(next!=='cursor')selected=null;
 document.body.classList.toggle('drawing-active',next!=='cursor');refresh();
}
function finish(){
 remember();items.push(draft);selected=draft.id;draft=null;tool='cursor';
 document.body.classList.remove('drawing-active');commit();
}
function openEditor(pt,existing){
 closeEditor();const p=toPx(pt);if(!p)return;
 editor=document.createElement('input');editor.id='drawTextInput';editor.className='draw-text-input';editor.maxLength=80;
 editor.placeholder=t('drawTextPrompt');editor.value=existing?.text||'';
 editor.style.left=Math.round(p.x)+'px';editor.style.top=Math.round(p.y-16)+'px';
 $('chartBox').appendChild(editor);editor.focus();
 const done=ok=>{
  const value=editor?.value.trim();closeEditor();
  if(!ok||!value)return refresh();
  remember();
  if(existing)existing.text=value;else{const d=newDrawing('text',pt);d.text=value;items.push(d);selected=d.id;}
  tool='cursor';document.body.classList.remove('drawing-active');commit();
 };
 editor.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Enter')done(true);else if(e.key==='Escape')done(false);});
 editor.addEventListener('blur',()=>done(true));
}
function closeEditor(){const e=editor;editor=null;e?.remove();}
function onDown(evt){
 consume=false;
 if(evt.target.closest?.('.draw-tools,.draw-text-input'))return;
 if(!geo||evt.button!==0||!info?.candles.length)return;
 const p=local(evt);
 if(tool!=='cursor'){
  consume=true;evt.preventDefault();evt.stopPropagation();
  if(!inPlot(p))return;
  const pt=toPt(p.x,p.y);
  if(tool==='text')return openEditor(pt);
  if(!TWO.has(tool)){draft=newDrawing(tool,pt);return finish();}
  if(draft){draft.pts[1]=pt;return finish();}
  draft=newDrawing(tool,pt);drag={mode:'create',x:p.x,y:p.y};refresh();return;
 }
 const sel=items.find(d=>d.id===selected);
 const h=sel&&!hidden?handleAt(sel,p):-1;
 const target=h>=0?sel:hidden?null:[...items].reverse().find(d=>hit(d,p));
 if(!target){if(selected){selected=null;refresh();}return;}   // empty chart: normal pan / click
 consume=true;evt.preventDefault();evt.stopPropagation();
 selected=target.id;remember();
 if(target.type==='text'&&evt.detail>=2)return openEditor(target.pts[0],target);
 drag={mode:h>=0?'handle':'move',handle:h,start:p,orig:JSON.parse(JSON.stringify(target.pts)),id:target.id,moved:false};refresh();
}
function onMove(evt){
 if(!geo||!info)return;
 const p=local(evt);
 if(draft&&TWO.has(draft.type)){draft.pts[1]=toPt(p.x,p.y);if(drag?.mode==='create'&&Math.hypot(p.x-drag.x,p.y-drag.y)>6)drag.moved=true;refresh();return;}
 if(!drag||drag.mode==='create')return;
 const d=items.find(x=>x.id===drag.id);if(!d)return;
 drag.moved=true;evt.stopPropagation();
 if(drag.mode==='handle'){d.pts[drag.handle]=toPt(p.x,p.y);}
 else{
  const dx=(p.x-drag.start.x)/geo.step,dp=-(p.y-drag.start.y)/geo.innerH*(geo.max-geo.min);
  d.pts=drag.orig.map(q=>{const i=indexOfTime(q.t)+q.d+dx,c=info.candles,base=Math.max(0,Math.min(c.length-1,Math.round(i)));return {t:c[base].time,d:i-base,p:q.p+dp};});
 }
 refresh();
}
function onUp(){
 if(drag?.mode==='create'){if(drag.moved&&draft)finish();drag=null;return;}   // click-click also works: draft waits
 if(drag){if(!drag.moved)undo.pop();else commit();drag=null;}
}
function block(evt){if(consume||tool!=='cursor'){evt.stopPropagation();evt.preventDefault?.();if(evt.type==='click')consume=false;}}
function onKey(evt){
 if(['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName))return;
 const k=evt.key;
 if(k==='Escape'&&(tool!=='cursor'||selected||draft)){setTool('cursor');selected=null;refresh();return;}
 if((k==='Delete'||k==='Backspace')&&selected){evt.preventDefault();remember();items=items.filter(d=>d.id!==selected);selected=null;commit();return;}
 if((evt.ctrlKey||evt.metaKey)&&k.toLowerCase()==='z'&&undo.length){evt.preventDefault();items=JSON.parse(undo.pop());selected=null;commit();return;}
 if(evt.altKey&&!evt.ctrlKey){const m={t:'trend',r:'ray',h:'hline',v:'vline',f:'fib',m:'measure',b:'rect'}[k.toLowerCase()];if(m){evt.preventDefault();setTool(m);}}
}

/* ---- toolbar -------------------------------------------------------- */
function icon(path){return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;}
function buildToolbar(){
 const box=$('chartBox');if(!box||$('drawTools'))return;
 const bar=document.createElement('div');bar.id='drawTools';bar.className='draw-tools';bar.setAttribute('role','toolbar');
 for(const [id,label,path] of TOOLS){
  const b=document.createElement('button');b.type='button';b.className='draw-btn';b.dataset.tool=id;b.dataset.label=label;b.innerHTML=icon(path);
  b.addEventListener('click',()=>setTool(tool===id&&id!=='cursor'?'cursor':id));bar.appendChild(b);
 }
 bar.appendChild(Object.assign(document.createElement('span'),{className:'draw-sep'}));
 const extra=(id,label,path,fn)=>{const b=document.createElement('button');b.type='button';b.className='draw-btn';b.id=id;b.dataset.label=label;b.innerHTML=icon(path);b.addEventListener('click',fn);bar.appendChild(b);return b;};
 extra('drawMagnet','drawMagnet','M6 3v8a6 6 0 0 0 12 0V3h-4v8a2 2 0 0 1-4 0V3z',()=>{magnet=!magnet;syncToolbar();});
 const sw=extra('drawColor','drawColor','M12 3a9 9 0 1 0 0 18c1 0 2-1 2-2s-1-2 0-3h2a5 5 0 0 0 5-5c0-4-4-8-9-8z',()=>{
  color=COLORS[(COLORS.indexOf(color)+1)%COLORS.length];
  const d=items.find(x=>x.id===selected);if(d){remember();d.color=color;commit();}else syncToolbar();});
 sw.classList.add('draw-swatch');
 extra('drawHide','drawHide','M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zm10-3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',()=>{hidden=!hidden;selected=null;refresh();});
 extra('drawClear','drawClear','M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13',()=>{
  if(!items.length||!window.confirm(t('drawClearConfirm')))return;remember();items=[];selected=null;commit();});
 box.appendChild(bar);
 box.addEventListener('pointerdown',onDown,true);
 window.addEventListener('pointermove',onMove);
 window.addEventListener('pointerup',onUp);
 for(const type of ['mousedown','click','dblclick'])box.addEventListener(type,e=>{if(e.target.closest?.('.draw-tools,.draw-text-input'))return;block(e);},true);
 document.addEventListener('keydown',onKey);
 $('languageSelect')?.addEventListener('change',syncToolbar);
 syncToolbar();
}
function syncToolbar(){
 const bar=$('drawTools');if(!bar)return;
 for(const b of bar.querySelectorAll('.draw-btn')){const label=t(b.dataset.label);b.title=label;b.setAttribute('aria-label',label);}
 for(const b of bar.querySelectorAll('[data-tool]'))b.setAttribute('aria-pressed',String(b.dataset.tool===tool));
 $('drawMagnet').setAttribute('aria-pressed',String(magnet));
 $('drawHide').setAttribute('aria-pressed',String(hidden));
 $('drawColor').style.setProperty('--swatch',color);
 $('drawClear').disabled=!items.length;
 bar.dataset.count=String(items.length);
}
const gutter=w=>w<480?34:42;

window.MSASDraw={render,gutter,
 // Narrow read-only surface for tests and diagnostics.
 state:()=>({tool,selected,count:items.length,hidden,magnet,color,key,items:JSON.parse(JSON.stringify(items))}),
 setTool,
 toCanvas:pt=>geo&&info?toPx(pt):null};
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',buildToolbar);else buildToolbar();
})();

