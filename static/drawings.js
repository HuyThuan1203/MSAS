/* MSAS chart drawing tools: presentation only, never an engine input.
 *
 * TradingView-style annotations drawn on the replay/live chart: trend line,
 * ray, horizontal and vertical line, rectangle zone, Fibonacci retracement,
 * price-range measure and text note. Points are stored in DATA coordinates
 * (candle time + fractional bar offset, price), so drawings stay attached to
 * the candles through zoom, pan, auto price-scale, resize and live appends.
 * Saved per dataset in localStorage. studio.js calls render() at the end of
 * draw() and gutter() for the toolbar margin; no market-structure logic here.
 *
 * Magnet, Shift lock, validation, presets and history are pure functions in
 * drawing_core.js. Resting drawings are painted on the chart canvas by
 * render(); everything that follows the pointer (magnet marker, draft, dragged
 * drawing) is painted on the own transparent canvas #drawLayer, so a pointer
 * move never redraws the candles.
 */
(function(){
'use strict';
const I=window.MSASI18N,C=window.MSASDrawingCore;
const $=id=>document.getElementById(id);
const lang=()=>($('languageSelect')?.value==='vi'?'vi':'en');
const t=k=>I.text(k,lang());
Object.assign(I.UI.en,{
 drawBar:'Drawing options',drawUndo:'Undo (Ctrl+Z)',drawRedo:'Redo (Ctrl+Y)',drawPreset:'Preset',drawPresetNone:'Preset…',drawPresetManage:'Save and manage presets',
 drawPresetName:'Preset name',drawPresetSave:'Save',drawPresetSaveTip:'Save the current look under this name (an existing name is overwritten)',drawPresetRename:'Rename',drawPresetDelete:'Delete',
 drawPresetDefault:'Use for every new drawing of this tool',drawPresetNeedName:'Type a preset name first.',drawPresetExists:'This tool already has a preset with that name.',drawPresetFull:'Too many presets. Delete one first.',drawPresetSaved:'Preset saved.',
 drawLineColor:'Line colour',drawFillColor:'Background colour',drawWidth:'Line width',drawDash:'Line style',drawSolid:'Solid',drawDashed:'Dashed',drawDotted:'Dotted',drawEditText:'Text on the drawing',drawSettings:'Settings',
 drawLock:'Lock',drawUnlock:'Unlock',drawDuplicate:'Duplicate (Ctrl+D)',drawDelete:'Delete (Del)',drawTabStyle:'Style',drawTabText:'Text',drawTabLevels:'Levels',drawBorder:'Border colour',drawOpacity:'Opacity',drawBorderOpacity:'Border opacity',
 drawFill:'Background',drawFillOpacity:'Background opacity',drawTextLabel:'Text',drawTextHint:'Up to 200 characters. Shown on the drawing.',drawTextSize:'Text size',drawTextColor:'Text colour',drawTextPos:'Text position',
 drawLeft:'Left',drawCenter:'Centre',drawRight:'Right',drawTop:'Above',drawMiddle:'Middle',drawBottom:'Below',drawShowValue:'Show level value',drawShowPrice:'Show price',drawLevelOn:'Show level',drawLevelValue:'Level value',drawLevelColor:'Level colour',drawLevelText:'Level text',
 drawLevelAdd:'Add level',drawLevelRemove:'Remove level',drawOneColor:'One colour for all levels',drawReset:'Reset',drawCancel:'Cancel',drawOk:'OK',drawClose:'Close',drawLimit:'Too many drawings on this chart. Delete some first.',
 drawSaveFailed:'Drawings could not be saved in this browser. They stay only until the page is closed.',drawNew:'new drawings'});
Object.assign(I.UI.vi,{
 drawBar:'Tùy chọn hình vẽ',drawUndo:'Hoàn tác (Ctrl+Z)',drawRedo:'Làm lại (Ctrl+Y)',drawPreset:'Mẫu',drawPresetNone:'Mẫu…',drawPresetManage:'Lưu và quản lý mẫu',
 drawPresetName:'Tên mẫu',drawPresetSave:'Lưu',drawPresetSaveTip:'Lưu kiểu hiện tại với tên này (trùng tên thì ghi đè)',drawPresetRename:'Đổi tên',drawPresetDelete:'Xóa',
 drawPresetDefault:'Dùng cho mọi hình vẽ mới của công cụ này',drawPresetNeedName:'Hãy nhập tên mẫu trước.',drawPresetExists:'Công cụ này đã có mẫu trùng tên.',drawPresetFull:'Quá nhiều mẫu. Hãy xóa bớt.',drawPresetSaved:'Đã lưu mẫu.',
 drawLineColor:'Màu đường',drawFillColor:'Màu nền',drawWidth:'Độ dày nét',drawDash:'Kiểu nét',drawSolid:'Liền',drawDashed:'Gạch',drawDotted:'Chấm',drawEditText:'Chữ trên hình vẽ',drawSettings:'Cài đặt',
 drawLock:'Khóa',drawUnlock:'Mở khóa',drawDuplicate:'Nhân bản (Ctrl+D)',drawDelete:'Xóa (Del)',drawTabStyle:'Kiểu',drawTabText:'Chữ',drawTabLevels:'Mức',drawBorder:'Màu viền',drawOpacity:'Độ đậm',drawBorderOpacity:'Độ đậm viền',
 drawFill:'Nền',drawFillOpacity:'Độ đậm nền',drawTextLabel:'Nội dung chữ',drawTextHint:'Tối đa 200 ký tự. Hiển thị trên hình vẽ.',drawTextSize:'Cỡ chữ',drawTextColor:'Màu chữ',drawTextPos:'Vị trí chữ',
 drawLeft:'Trái',drawCenter:'Giữa',drawRight:'Phải',drawTop:'Phía trên',drawMiddle:'Chính giữa',drawBottom:'Phía dưới',drawShowValue:'Hiện giá trị mức',drawShowPrice:'Hiện giá',drawLevelOn:'Hiện mức',drawLevelValue:'Giá trị mức',drawLevelColor:'Màu mức',drawLevelText:'Chữ của mức',
 drawLevelAdd:'Thêm mức',drawLevelRemove:'Bỏ mức',drawOneColor:'Một màu cho mọi mức',drawReset:'Đặt lại',drawCancel:'Hủy',drawOk:'Đồng ý',drawClose:'Đóng',drawLimit:'Biểu đồ có quá nhiều hình vẽ. Hãy xóa bớt.',
 drawSaveFailed:'Không lưu được hình vẽ trong trình duyệt này. Hình vẽ chỉ tồn tại đến khi đóng trang.',drawNew:'hình vẽ mới'});
const STORE='msas.drawings.v1:',PRESETS='msas.drawings.presets.v1',PREFS='msas.drawings.prefs.v1';
const COLORS=C.COLORS;
const TWO=type=>C.POINTS.get(type)===2;
const TOOLS=[
 ['cursor','drawCursor','M5 3l14 9-6 1.5L10 20z'],
 ['trend','drawTrend','M6.5 17.5 17.5 6.5M3 19a2 2 0 1 0 4 0 2 2 0 0 0-4 0zM17 5a2 2 0 1 0 4 0 2 2 0 0 0-4 0z'],
 ['ray','drawRay','M6.5 17.5 20 4M12 4h8v8M3 19a2 2 0 1 0 4 0 2 2 0 0 0-4 0z'],
 ['hline','drawHLine','M3 12h18'],
 ['vline','drawVLine','M12 3v18'],
 ['rect','drawRect','M4 6h16v12H4z'],
 ['fib','drawFib','M3 5h18M3 9h18M3 13h18M3 19h18'],
 ['measure','drawMeasure','M6 4v16M18 4v16M6 12h12m-3-3 3 3-3 3'],
 ['text','drawText','M5 5h14M12 5v14M9 19h6'],
];
const ICON={undo:'M9 7H4V2m0 5a9 9 0 1 1-1 7',redo:'M15 7h5V2m0 5a9 9 0 1 0 1 7',more:'M6 9l6 6 6-6',text:'M5 5h14M12 5v14M9 19h6',
 gear:'M4 7h10m4 0h2M4 17h2m4 0h10M14 7a2 2 0 1 0 4 0 2 2 0 0 0-4 0zM6 17a2 2 0 1 0 4 0 2 2 0 0 0-4 0z',lock:'M6 11h12v9H6zM8 11V8a4 4 0 0 1 8 0v3',copy:'M9 9h11v11H9zM15 9V4H4v11h5',trash:'M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13',x:'M6 6l12 12M18 6 6 18'};
const clone=v=>JSON.parse(JSON.stringify(v));
const newId=()=>'d'+Date.now().toString(36)+Math.random().toString(36).slice(2,6);
let tool='cursor',items=[],base=[],key=null,selected=null,draft=null,drag=null,consume=false,swallow=false,clearing=false,pressed=null;
let hidden=false,undo=[],redo=[],geo=null,info=null,editor=null,map=null,mapFor=null;
let armed=null;                                            // look of the active tool before the first click
let pointer=null,mods={shift:false,invert:false},snap=null,axis=null;   // last pointer position and what the magnet / Shift made of it
let presets=C.normalizePresets(null),prefs=C.normalizePrefs(null),lastType='trend',dlg=null,layer=null;
const chosen=new Map(),textBox=new Map();                  // last picked preset per tool; measured size of text notes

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
const space=()=>({candles:info.candles,current:Math.min(info.current??info.candles.length-1,info.candles.length-1),geo,indexOf:indexOfTime});
// Pointer -> data point through the magnet and the Shift lock. `anchor` = the other end of the line.
function resolve(p,anchor,type){
 const r=C.resolvePoint({...space(),x:p.x,y:p.y,magnet:prefs.magnet!==mods.invert,radius:pointer?.touch?C.TOUCH:C.MOUSE,prev:snap,
  anchor,shift:mods.shift&&(type==='trend'||type==='ray'),axis});
 snap=r.snap;axis=r.axis;return r.pt;
}
function local(evt){const r=$('chart').getBoundingClientRect();return {x:evt.clientX-r.left,y:evt.clientY-r.top};}
const inPlot=pt=>geo&&pt.x>=geo.left&&pt.x<=geo.left+geo.innerW&&pt.y>=geo.top&&pt.y<=geo.bottom;

/* ---- persistence and history ---------------------------------------- */
const notice=(k,kind='warning')=>window.MSASStudio?.popupNotice?.(t(k),kind);
// Edits that are not in localStorage yet (full or blocked) wait per key and are applied again on every read, so a failed save, a
// later successful save of another key or a change in the other pane never loses them.
const waiting=new Map();
function readStore(k,normalize){
 let raw=null;try{raw=localStorage.getItem(k);}catch(_){}   // blocked storage: everything lives in `waiting`
 return (waiting.get(k)||[]).reduce((v,edit)=>edit(v),C.parse(raw,normalize));
}
function updateStore(k,normalize,edit){
 const value=edit(readStore(k,normalize)),list=waiting.get(k)||[];
 try{localStorage.setItem(k,JSON.stringify(value));waiting.delete(k);}
 catch(_){if(!list.length)notice('drawSaveFailed');waiting.set(k,[...list,edit]);}
 return value;
}
function load(k){
 closeSettings(true);closeEditor();   // open edits belong to the dataset that was shown until now
 key=k;selected=null;draft=null;drag=null;snap=null;undo=[];redo=[];
 items=readStore(STORE+k,C.normalizeItems);base=clone(items);
 syncToolbar();
}
const item=id=>items.find(d=>d.id===id);
const chosenItem=()=>selected&&!hidden?item(selected):undefined;
// Store the difference between the last saved state and now. It is applied to what is in storage at this moment, so a second
// chart pane that saved something else in between loses nothing (A13).
function commit(){
 const changes=C.diff(base,items);
 if(changes.length){undo.push(changes);if(undo.length>100)undo.shift();redo=[];persist(changes,'after');}
 else refresh();
}
function persist(changes,side,mineOnly=false){   // mineOnly: undo / redo never replace what the other pane chose since
 items=updateStore(STORE+key,C.normalizeItems,list=>C.applyChanges(list,changes,side,mineOnly));base=clone(items);
 if(selected&&!item(selected))selected=null;
 refresh();
}
function step(back){
 if(draft){draft=null;refresh();return;}   // undo while drawing drops the unfinished drawing
 closeSettings(true);const changes=(back?undo:redo).pop();if(!changes)return;
 (back?redo:undo).push(changes);persist(changes,back?'before':'after',true);
}
function refresh(){window.MSASStudio?.redraw?.();syncToolbar();}
// Presets and last-used looks: re-read, change, write, so both panes keep each other's additions.
function readPrefs(){prefs=readStore(PREFS,C.normalizePrefs);}
function readPresets(){presets=readStore(PRESETS,C.normalizePresets);}
function setPrefs(fn){prefs=updateStore(PREFS,C.normalizePrefs,p=>{fn(p);return p;});}
const lookOf=d=>({color:d.color,style:clone(d.style)});
const lookFor=type=>{const p=C.defaultPreset(presets,type);return p?lookOf(p):prefs.last[type]?lookOf(prefs.last[type]):C.defaultLook(type);};
const rememberLook=d=>{const look=lookOf(d);setPrefs(p=>{p.last[d.type]=clone(look);});};
function changePresets(fn,done){
 readPresets();const r=fn(presets);
 if(r.error){notice({name:'drawPresetNeedName',exists:'drawPresetExists',full:'drawPresetFull'}[r.error]);syncToolbar();return;}
 presets=updateStore(PRESETS,C.normalizePresets,s=>fn(s).store);done?.(r);syncToolbar();
}
function onStorage(e){
 if(e.key===PREFS||e.key===null)readPrefs();
 if(e.key===PRESETS||e.key===null)readPresets();
 if(key&&(e.key===STORE+key||e.key===null)){
  // A drawing being dragged here keeps its new position and takes everything else; a settings preview is not part of `items`.
  const next=readStore(STORE+key,C.normalizeItems),id=drag?.id,mine=id&&item(id),old=base.find(d=>d.id===id);
  base=clone(next);items=mine&&old?C.applyChanges(next,[{id,at:0,before:old,after:mine}],'after'):next;
  if(id&&!item(id))drag=null;
  if(dlg?.id&&!item(dlg.id))closeSettings(false);
  else if(dlg?.id){   // rebase the preview on the new saved state
   const now=shown(item(dlg.id));dlg.from=clone(item(dlg.id));dlg.now=now;
   if(!dlg.box.contains(document.activeElement))renderSettings();
  }
  if(selected&&!item(selected))selected=null;
  refresh();
 }else syncToolbar();
}

/* ---- geometry / hit testing ----------------------------------------- */
function segDist(p,a,b){
 const dx=b.x-a.x,dy=b.y-a.y,l=dx*dx+dy*dy;let u=l?((p.x-a.x)*dx+(p.y-a.y)*dy)/l:0;u=Math.max(0,Math.min(1,u));
 return Math.hypot(p.x-a.x-u*dx,p.y-a.y-u*dy);
}
function rayEnd(a,b){const dx=b.x-a.x,dy=b.y-a.y,n=Math.hypot(dx,dy)||1,far=4*(geo.w+geo.h);return {x:a.x+dx/n*far,y:a.y+dy/n*far};}
function points(d){const ps=d.pts.map(toPx);return ps.some(p=>!p)?null:ps;}
const span=(a,b)=>({x1:Math.min(a.x,b.x),x2:Math.max(a.x,b.x),y1:Math.min(a.y,b.y),y2:Math.max(a.y,b.y)});
const LINE=1.25;                                           // line height of texts
function hit(d,p){
 const ps=points(d);if(!ps)return false;const [a,b]=ps,tol=6;
 if(d.type==='trend')return segDist(p,a,b)<tol;
 if(d.type==='ray')return segDist(p,a,rayEnd(a,b))<tol;
 if(d.type==='hline')return Math.abs(p.y-a.y)<tol;
 if(d.type==='vline')return Math.abs(p.x-a.x)<tol;
 if(d.type==='text'){const s=textBox.get(d.id)||{w:60,h:18};return p.x>=a.x-4&&p.x<=a.x+s.w+4&&p.y>=a.y-d.style.textSize-4&&p.y<=a.y-d.style.textSize+s.h;}
 const {x1,x2,y1,y2}=span(a,b),inX=p.x>=x1-tol&&p.x<=x2+tol;
 if(d.type==='fib')return inX&&C.fibLevels(d).some(l=>Math.abs(p.y-geo.yAt(l.price))<tol)||ps.some(q=>Math.hypot(q.x-p.x,q.y-p.y)<8);
 if(!inX||p.y<y1-tol||p.y>y2+tol)return false;
 return d.type==='measure'||d.style.fill||p.x<x1+tol||p.x>x2-tol||p.y<y1+tol||p.y>y2-tol;   // a box without background is only its border
}
// Handle n < 2 moves point n; the two extra corners of a rectangle move the time of one point and the price of the other.
function handles(d,ps){return d.type==='rect'?[...ps,{x:ps[0].x,y:ps[1].y},{x:ps[1].x,y:ps[0].y}]:ps;}
function handleAt(d,p){const ps=points(d);if(!ps)return -1;return handles(d,ps).findIndex(q=>Math.hypot(q.x-p.x,q.y-p.y)<8);}
function topmost(p){return hidden?undefined:[...items].reverse().find(d=>hit(d,p));}

/* ---- rendering ------------------------------------------------------ */
// Price text: two decimals from 1000 up, below that as many as the candles really have (2 to 6), so a free pointer price or a
// difference never shows digits the instrument does not quote. `at` = the price level that decides, `min` = decimals always shown.
const digits=new WeakMap();
function priceDigits(at){
 if(Math.abs(at)>=1000)return 2;
 const c=info.candles;
 if(!digits.has(c))digits.set(c,Math.max(2,...c.slice(-60).flatMap(x=>[x.high,x.low,x.close]).map(v=>Math.min(6,(String(v).split('.')[1]||'').length))));
 return digits.get(c);
}
const fmt=(v,at=v,min=0)=>v.toLocaleString('en-US',{minimumFractionDigits:min,maximumFractionDigits:priceDigits(at)});
function rgba(hex,a){const n=parseInt(hex.slice(1),16);return `rgba(${n>>16&255},${n>>8&255},${n&255},${a})`;}
function setDash(ctx,s,w){ctx.setLineDash(s==='dashed'?[Math.max(5,w*4),Math.max(4,w*2.5)]:s==='dotted'?[Math.max(1.5,w),Math.max(3,w*2)]:[]);}
const segment=(ctx,x1,y1,x2,y2)=>{ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();};
function axisPill(ctx,y,label,col){
 ctx.save();ctx.font='bold 10px ui-monospace,monospace';ctx.fillStyle=col;
 const x=geo.left+geo.innerW+3,w=Math.max(40,ctx.measureText(label).width+10);
 ctx.beginPath();ctx.roundRect(x,y-9,w,18,4);ctx.fill();ctx.fillStyle='#fff';ctx.textAlign='left';ctx.fillText(label,x+5,y+3.5);ctx.restore();
}
// Text of a line or box. Lines: along the line, above / on / below it. Boxes: left / centre / right, above / inside / below.
function paintText(ctx,d,ps){
 const s=d.style,rows=d.text.split('\n'),size=s.textSize,lh=size*LINE,[a,b]=ps,pad=6;
 let x=0,y=0,h=s.textH,turn=0;
 if(d.type==='trend'||d.type==='ray'||d.type==='hline'){
  let p=a,q=d.type==='hline'?null:b;
  if(!q){p={x:geo.left+pad,y:a.y};q={x:geo.left+geo.innerW-pad,y:a.y};}
  if(q.x<p.x||q.x===p.x&&q.y>p.y)[p,q]=[q,p];   // always readable from the left; a vertical line reads upwards
  const f=h==='left'?0:h==='right'?1:.5;x=p.x+(q.x-p.x)*f;y=p.y+(q.y-p.y)*f;turn=Math.atan2(q.y-p.y,q.x-p.x);
 }else if(d.type==='vline'){
  x=a.x+(h==='left'?-pad:h==='right'?pad:0);h=h==='left'?'right':h==='right'?'left':'center';
  y=s.textV==='top'?geo.top+pad:s.textV==='bottom'?geo.bottom-pad:(geo.top+geo.bottom)/2;
 }else{
  const r=span(a,b);x=h==='left'?r.x1+pad:h==='right'?r.x2-pad:(r.x1+r.x2)/2;y=s.textV==='top'?r.y1:s.textV==='bottom'?r.y2:(r.y1+r.y2)/2;
 }
 const tall=rows.length*lh,below=d.type==='vline'?s.textV==='top':s.textV==='bottom';
 const top=s.textV==='middle'?-tall/2:below?pad-1:-tall-pad+2;
 ctx.save();ctx.translate(x,y);ctx.rotate(turn);ctx.font=`bold ${size}px system-ui,sans-serif`;ctx.textAlign=h;ctx.setLineDash([]);ctx.globalAlpha=1;
 ctx.lineWidth=3;ctx.lineJoin='round';ctx.strokeStyle='rgba(198,210,223,.85)';ctx.fillStyle=s.textColor||d.color;
 rows.forEach((row,i)=>{const yy=top+i*lh+size*.95;ctx.strokeText(row,0,yy);ctx.fillText(row,0,yy);});
 ctx.restore();
}
function paint(ctx,d,isSel){
 const ps=points(d);if(!ps)return;const [a,b]=ps,col=d.color,s=d.style,w=(s.width||1)+(isSel?.6:0);
 ctx.save();ctx.strokeStyle=col;ctx.fillStyle=col;ctx.lineWidth=w;ctx.globalAlpha=s.opacity??1;setDash(ctx,s.dash,w);
 const L=geo.left,R=geo.left+geo.innerW;
 if(d.type==='trend'||d.type==='ray'){const e=d.type==='ray'?rayEnd(a,b):b;segment(ctx,a.x,a.y,e.x,e.y);}
 else if(d.type==='hline')segment(ctx,L,a.y,R,a.y);
 else if(d.type==='vline')segment(ctx,a.x,geo.top,a.x,geo.bottom);
 else if(d.type==='rect'){
  const r=span(a,b);
  if(s.fill){ctx.save();ctx.globalAlpha=1;ctx.fillStyle=rgba(s.fillColor||col,s.fillOpacity);ctx.fillRect(r.x1,r.y1,r.x2-r.x1,r.y2-r.y1);ctx.restore();}
  ctx.strokeRect(r.x1,r.y1,r.x2-r.x1,r.y2-r.y1);
 }
 else if(d.type==='fib'){
  const {x1,x2}=span(a,b);let yp=null;
  ctx.font=`${Math.max(8,s.textSize-2)}px ui-monospace,monospace`;ctx.textAlign='left';
  C.fibLevels(d).forEach((l,n)=>{const y=geo.yAt(l.price);
   if(n&&s.fill){ctx.save();ctx.globalAlpha=1;ctx.fillStyle=rgba(l.color,Math.min(1,s.fillOpacity*(n%2?.7:1.2)));ctx.fillRect(x1,Math.min(y,yp),x2-x1,Math.abs(y-yp));ctx.restore();}
   ctx.strokeStyle=l.color;ctx.lineWidth=l.v===.5||l.v===.618?w*1.6:w;segment(ctx,x1,y,x2,y);
   ctx.fillStyle=l.color;ctx.fillText(C.fibLabel(l,s,fmt),x1+3,y-3);yp=y;});
  if(isSel){ctx.strokeStyle=rgba(col,.45);ctx.lineWidth=1;ctx.setLineDash([3,4]);segment(ctx,a.x,a.y,b.x,b.y);}
 }
 else if(d.type==='measure'){
  const dp=d.pts[1].p-d.pts[0].p,pct=d.pts[0].p?dp/d.pts[0].p*100:0,bars=Math.round((indexOfTime(d.pts[1].t)+d.pts[1].d)-(indexOfTime(d.pts[0].t)+d.pts[0].d));
  const c=dp>=0?'#1e6fb8':'#b03a3a',r=span(a,b),mid=(a.x+b.x)/2;ctx.strokeStyle=c;
  if(s.fill){ctx.fillStyle=rgba(c,s.fillOpacity);ctx.fillRect(r.x1,r.y1,r.x2-r.x1,r.y2-r.y1);}
  segment(ctx,mid,a.y,mid,b.y);
  const label=`${dp>=0?'+':''}${fmt(dp,d.pts[0].p,2)} (${pct>=0?'+':''}${pct.toFixed(2)}%) · ${bars} ${t('drawBars')}`;
  ctx.font='bold 11px ui-monospace,monospace';const lw=ctx.measureText(label).width+12,lx=mid-lw/2,ly=dp>=0?r.y1-24:r.y2+6;
  ctx.fillStyle=c;ctx.beginPath();ctx.roundRect(lx,ly,lw,18,4);ctx.fill();ctx.fillStyle='#fff';ctx.textAlign='left';ctx.fillText(label,lx+6,ly+13);
 }
 else if(d.type==='text'){
  ctx.font=`bold ${s.textSize}px system-ui,sans-serif`;const rows=d.text.split('\n'),lh=s.textSize*LINE,tw=Math.max(...rows.map(r=>ctx.measureText(r).width)),th=(rows.length-1)*lh+s.textSize+6;
  textBox.set(d.id,{w:tw,h:th});
  if(s.fill){ctx.fillStyle=rgba(s.fillColor,s.fillOpacity);ctx.fillRect(a.x-3,a.y-s.textSize-2,tw+6,th);}
  ctx.fillStyle=s.textColor||col;ctx.textAlign='left';rows.forEach((r,i)=>ctx.fillText(r,a.x,a.y+i*lh));
 }
 if(d.text&&d.type!=='text')paintText(ctx,d,ps);
 ctx.globalAlpha=1;ctx.setLineDash([]);
 if(isSel){ctx.fillStyle=d.locked?'#c9d3da':'#fff';ctx.strokeStyle=col;ctx.lineWidth=1.5;for(const q of handles(d,ps)){ctx.beginPath();ctx.arc(q.x,q.y,4.5,0,Math.PI*2);ctx.fill();ctx.stroke();}}
 ctx.restore();
}
function paintAll(ctx,list){
 ctx.save();ctx.beginPath();ctx.rect(geo.left,geo.top,geo.innerW,geo.innerH);ctx.clip();
 for(const d of list)paint(ctx,d,d===draft||d.id===selected);
 ctx.restore();
 for(const d of list){   // price labels on the axis for horizontal levels
  if(d.type!=='hline')continue;const p=toPx(d.pts[0]);if(p&&p.y>=geo.top&&p.y<=geo.bottom)axisPill(ctx,p.y,fmt(d.pts[0].p),d.color);
 }
}
// Magnet marker: a ring on the exact value and a tag with its name and price (shown before the click, A2).
function paintMarker(ctx){
 const {x,y}=snap;
 ctx.save();ctx.beginPath();ctx.arc(x,y,5.5,0,Math.PI*2);ctx.fillStyle='rgba(255,255,255,.55)';ctx.fill();
 ctx.lineWidth=4;ctx.strokeStyle='#0d1720';ctx.stroke();ctx.lineWidth=2;ctx.strokeStyle='#42dec2';ctx.stroke();
 const label=(snap.field?snap.field[0].toUpperCase()+' ':'')+fmt(snap.p);
 ctx.font='bold 10px ui-monospace,monospace';const w=ctx.measureText(label).width+10;
 const tx=x+12+w>geo.left+geo.innerW?x-12-w:x+12,ty=y-24<geo.top?y+9:y-24;
 ctx.fillStyle='#0d1720e6';ctx.beginPath();ctx.roundRect(tx,ty,w,16,4);ctx.fill();ctx.fillStyle='#f1f7fa';ctx.textAlign='left';ctx.fillText(label,tx+5,ty+11.5);ctx.restore();
}
const moving=()=>drag?.id&&drag.moved?item(drag.id):null;
function paintLayer(){
 const live=draft||moving(),show=!!geo&&!!(live||snap);
 if(!show&&!layer?.dataset.on)return;
 if(!layer){layer=document.createElement('canvas');layer.id='drawLayer';layer.setAttribute('aria-hidden','true');$('chart').after(layer);}
 const dpr=Math.min(devicePixelRatio||1,2),w=Math.round(geo.w*dpr),h=Math.round(geo.h*dpr);
 if(layer.width!==w||layer.height!==h){layer.width=w;layer.height=h;}
 const ctx=layer.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,geo.w,geo.h);
 if(!show){delete layer.dataset.on;return;}
 layer.dataset.on='1';
 if(live)paintAll(ctx,[live===draft?draft:shown(live)]);
 if(snap)paintMarker(ctx);
}
function render(ctx,g,ctxInfo){
 geo=g;info=ctxInfo;
 if(ctxInfo.key!==key)load(ctxInfo.key);
 if(!info.candles.length)return;
 const live=moving();
 paintAll(ctx,hidden?[]:items.filter(d=>d!==live).map(shown));
 update();        // zoom, pan or a new candle under a resting pointer: the marker and the preview follow
 placeBar();
}

/* ---- interaction ---------------------------------------------------- */
function newDrawing(pt){return {id:newId(),type:armed.type,pts:TWO(armed.type)?[pt,{...pt}]:[pt],...lookOf(armed),text:'',locked:false};}
function disarm(){tool='cursor';armed=null;snap=axis=null;document.body.classList.remove('drawing-active');}
function setTool(next){
 if(next!=='cursor'&&!C.POINTS.has(next))return;
 closeSettings(true);closeEditor();togglePresets(false);
 disarm();draft=null;drag=null;
 if(next!=='cursor'){tool=lastType=next;selected=null;armed={type:next,...lookFor(next),text:''};hidden=false;document.body.classList.add('drawing-active');document.body.classList.remove('draw-hover');}
 refresh();paintLayer();
}
function add(d){
 if(items.length>=C.LIMITS.items){notice('drawLimit');return false;}
 items.push(d);selected=d.id;return true;
}
function finish(){
 const d=draft;draft=null;disarm();
 if(add(d))rememberLook(d);
 commit();paintLayer();
}
const tiny=d=>{const [a,b]=points(d)||[];return !b||Math.hypot(a.x-b.x,a.y-b.y)<3;};
function openEditor(pt,existing){
 closeEditor();const p=toPx(pt);if(!p)return;
 const id=existing?.id,box=document.createElement('input');
 editor=box;box.id='drawTextInput';box.className='draw-text-input draw-ui';box.maxLength=C.LIMITS.text;
 box.placeholder=t('drawTextPrompt');box.setAttribute('aria-label',t('drawTextPrompt'));box.value=existing?.text||'';
 box.style.left=Math.round(p.x)+'px';box.style.top=Math.round(p.y-16)+'px';
 $('chartBox').appendChild(box);box.focus();
 box.done=ok=>{
  if(editor!==box)return;
  const value=C.cleanText(box.value);closeEditor();
  if(ok&&value){
   if(id){const d=item(id);if(d)d.text=value;}
   else if(armed){const d={...newDrawing(pt),text:value};disarm();if(add(d))rememberLook(d);}
   commit();
  }else refresh();
 };
 box.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Enter')box.done(true);else if(e.key==='Escape')box.done(false);});
 box.addEventListener('blur',()=>box.done(true));
}
function closeEditor(){const e=editor;editor=null;e?.remove();}
const ownUi=evt=>!!evt.target.closest?.('.draw-tools,.draw-ui');
function track(evt){pointer={...local(evt),touch:evt.pointerType==='touch',over:!ownUi(evt)&&!!evt.target.closest?.('#chartBox')};mods={shift:evt.shiftKey,invert:evt.ctrlKey||evt.metaKey};}
// block() cancels mousedown, which would also keep the keyboard in the other chart (two charts = two documents): Delete there would
// remove that chart's drawing. So a press the drawing tools take moves the focus here itself.
function takeFocus(){document.activeElement?.blur?.();window.focus();}
function onDown(evt){
 consume=clearing=false;pressed=null;
 if(ownUi(evt))return;
 if(!geo||evt.button!==0||evt.isPrimary===false||!info?.candles.length)return;
 togglePresets(false);   // it would cover the next drawing
 if(editor){consume=true;evt.preventDefault();evt.stopPropagation();editor.done(true);return;}   // a click elsewhere keeps the note
 track(evt);const p=pointer;
 if(tool!=='cursor'){
  consume=true;evt.preventDefault();evt.stopPropagation();takeFocus();
  if(!inPlot(p))return;
  closeSettings(true);   // settings opened before drawing apply to this drawing
  if(evt.pointerType==='touch'&&!draft)snap=null;
  if(draft){draft.pts[1]=resolve(p,draft.pts[0],draft.type);if(tiny(draft))paintLayer();else finish();return;}
  const pt=resolve(p,null,tool);
  if(tool==='text'){snap=null;paintLayer();return openEditor(pt);}
  draft=newDrawing(pt);
  if(!TWO(tool))return finish();
  drag={mode:'create',x:p.x,y:p.y};update();placeBar();return;
 }
 const sel=chosenItem(),h=sel?handleAt(sel,p):-1,target=h>=0||sel&&hit(sel,p)?sel:topmost(p);
 if(!target){if(selected){closeSettings(true);selected=null;clearing=true;refresh();}return;}   // empty chart: normal pan; a click seeks only when it did not deselect
 consume=true;evt.preventDefault();evt.stopPropagation();takeFocus();
 if(selected!==target.id)closeSettings(true);
 selected=pressed=target.id;lastType=target.type;
 if(!target.locked){
  const ps=points(target),one=target.type==='hline'||target.type==='vline',n=h>=0?h:one?0:-1,at=n>=0?handles(target,ps)[n]:p;
  // off: where the handle is relative to the pointer, so grabbing it slightly off centre does not move it.
  drag={mode:n>=0?'handle':'move',handle:n,id:target.id,x:p.x,y:p.y,from:C.freePoint(p.x,p.y,{...space()}),
   off:{x:target.type==='hline'&&h<0?0:at.x-p.x,y:target.type==='vline'&&h<0?0:at.y-p.y},orig:clone(target.pts),moved:false};
 }
 snap=axis=null;refresh();
}
function applyDrag(){
 const d=item(drag.id);if(!d)return;
 const q=space(),orig=drag.orig;
 if(drag.mode==='move'){
  const now=C.freePoint(pointer.x,pointer.y,q),bars=indexOfTime(now.t)+now.d-indexOfTime(drag.from.t)-drag.from.d;
  d.pts=orig.map(o=>C.shiftPoint(o,indexOfTime(o.t),bars,now.p-drag.from.p,q));return;
 }
 const n=drag.handle,pt=resolve({x:pointer.x+drag.off.x,y:pointer.y+drag.off.y},TWO(d.type)?orig[1-n]:null,d.type),pts=clone(orig);
 if(n<2)pts[n]=pt;
 else{const x=n-2;pts[x]={t:pt.t,d:pt.d,p:orig[x].p};pts[1-x].p=pt.p;}
 d.pts=pts;
}
// Recompute everything that depends on the pointer. Paints only #drawLayer.
function update(){
 if(!geo||!info?.candles.length)return;
 if(pointer&&draft)draft.pts[1]=resolve(pointer,draft.pts[0],draft.type);
 else if(pointer&&drag?.moved&&drag.id)applyDrag();
 else if(pointer?.over&&tool!=='cursor'&&!editor&&inPlot(pointer))resolve(pointer,null,tool);
 else snap=null;
 paintLayer();
}
function onMove(evt){
 if(!geo||!info||evt.isPrimary===false)return;
 track(evt);
 if(drag&&evt.pointerType==='mouse'&&!evt.buttons)onUp();   // the button was released outside the window
 if(drag&&!drag.moved&&Math.hypot(pointer.x-drag.x,pointer.y-drag.y)>(drag.id?2:6)){drag.moved=true;if(drag.id)refresh();}
 if(drag?.id)evt.stopPropagation();
 if(tool==='cursor'&&!drag)document.body.classList.toggle('draw-hover',!!pointer.over&&!evt.buttons&&inPlot(pointer)&&!!topmost(pointer));
 if(tool!=='cursor'||drag||snap)update();
 if(selected)syncTip();
}
function onUp(){
 const was=drag;drag=null;if(!was)return;
 if(was.mode==='create'){if(was.moved&&draft&&!tiny(draft))finish();}   // click-click also works: draft waits
 else if(was.moved){snap=axis=null;commit();}
 if(pointer?.touch&&!draft){snap=null;paintLayer();}
}
function cancelDrag(){
 const d=drag?.id&&item(drag.id),saved=d&&base.find(x=>x.id===d.id);if(saved)d.pts=clone(saved.pts);
 drag=null;draft=null;snap=axis=null;refresh();paintLayer();
}
function block(evt){
 if(evt.type==='dblclick'?swallow:consume||tool!=='cursor'||clearing&&evt.type==='click'){evt.stopPropagation();evt.preventDefault?.();}
 if(evt.type==='click'){swallow=consume;consume=clearing=false;}
 else if(evt.type==='dblclick'&&pressed&&chosenItem()?.id===pressed)editItem(chosenItem());
}
// Double click: a one-line note is edited in place, everything else opens its settings.
function editItem(d){if(d.type==='text'&&!d.text.includes('\n'))openEditor(d.pts[0],d);else openSettings();}
function removeSelected(){const d=chosenItem();if(!d||d.locked)return;closeSettings(false);items=items.filter(x=>x.id!==d.id);selected=null;commit();}
function duplicate(){
 const d=chosenItem();if(!d)return;closeSettings(true);
 const q=space(),bars=d.type==='hline'?0:Math.max(1,Math.round(18/geo.step)),dp=d.type==='vline'?0:-18/geo.innerH*(geo.max-geo.min);
 if(add({...clone(item(d.id)),id:newId(),locked:false,pts:d.pts.map(p=>C.shiftPoint(p,indexOfTime(p.t)??0,bars,dp,q))}))commit();
}
function onMods(evt){
 if(!['Shift','Control','Meta'].includes(evt.key))return;
 mods={shift:evt.shiftKey,invert:evt.ctrlKey||evt.metaKey};
 if(tool!=='cursor'||drag)update();
}
function onKey(evt){
 if(['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName)||document.querySelector('dialog:modal')||document.activeElement?.closest?.('[role=dialog]'))return;   // typing in a popover never edits the chart
 const k=evt.key,ctrl=evt.ctrlKey||evt.metaKey,low=k.toLowerCase();
 if(k==='Escape'&&(tool!=='cursor'||selected||draft||drag)){if(drag?.id)return cancelDrag();if(dlg)return closeSettings(false);setTool('cursor');selected=null;refresh();return;}
 if((k==='Delete'||k==='Backspace')&&selected){evt.preventDefault();removeSelected();return;}
 if(ctrl&&!evt.altKey&&low==='z'&&(draft||(evt.shiftKey?redo:undo).length)){evt.preventDefault();step(!evt.shiftKey);return;}
 if(ctrl&&!evt.altKey&&low==='y'&&redo.length){evt.preventDefault();step(false);return;}
 if(ctrl&&!evt.altKey&&low==='d'&&chosenItem()){evt.preventDefault();duplicate();return;}
 if(evt.altKey&&!evt.ctrlKey){const m={t:'trend',r:'ray',h:'hline',v:'vline',f:'fib',m:'measure',b:'rect'}[low];if(m){evt.preventDefault();setTool(m);}}
}

/* ---- looks: what the floating toolbar and the settings dialog change ---- */
const target=()=>draft||chosenItem()||armed;
// What is on screen: a drawing whose settings are open is shown with the edits made there; they are not saved before OK.
const shown=d=>dlg&&d&&d===dlgTarget()?C.merge(d,dlg.from,dlg.now):d;
function changeLook(fn,done=true){
 const d=target();if(!d)return;
 if(dlg){editPreview(fn);renderSettings();return;}   // the toolbar edits the same preview while the settings are open
 const l=lookOf(d);fn(l);Object.assign(d,C.normalizeLook(d.type,l));
 if(draft&&armed)Object.assign(armed,lookOf(draft));
 if(done)rememberLook(d);
 if(done&&item(d.id))commit();else refresh();
 paintLayer();
}

/* ---- DOM helpers ----------------------------------------------------- */
function icon(path){return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;}   // constant paths only
function el(tag,props={},...kids){
 const {data,on,label,...rest}=props,n=Object.assign(document.createElement(tag),rest);
 for(const k in data)n.dataset[k]=data[k];
 for(const k in on)n.addEventListener(k,on[k]);
 if(label){n.title=label;n.setAttribute('aria-label',label);}
 n.append(...kids.filter(k=>k!==null&&k!==undefined));return n;
}
function iconButton(id,labelKey,path,fn,cls='draw-btn'){const b=el('button',{type:'button',className:cls,innerHTML:icon(path),data:{label:labelKey},on:{click:fn}});if(id)b.id=id;return b;}
const options=(sel,list,value)=>{sel.replaceChildren(...list.map(([v,text])=>el('option',{value:v,textContent:text})));sel.value=value;};
const DASH_LABEL=()=>[['solid','── '+t('drawSolid')],['dashed','╌╌ '+t('drawDashed')],['dotted','┈┈ '+t('drawDotted')]];
const widths=w=>[...new Set([1,2,3,4,5,6,w])].sort((a,b)=>a-b).map(v=>[String(v),v+' px']);

/* ---- floating toolbar next to the drawing (A11) and presets (A8) -------- */
let bar=null,ui=null;
function buildBar(){
 const live=(fn)=>({input:e=>changeLook(l=>fn(l,e.target.value),false),change:e=>changeLook(l=>fn(l,e.target.value))});
 ui={
  preset:el('select',{id:'drawPresetSelect',data:{label:'drawPreset'},on:{change:e=>pickPreset(e.target.value)}}),
  manage:iconButton('drawPresetManage','drawPresetManage',ICON.more,()=>togglePresets()),
  color:el('input',{type:'color',id:'drawLineColor',data:{label:'drawLineColor'},on:live((l,v)=>{l.color=v;})}),
  fill:el('input',{type:'color',id:'drawFillColor',data:{label:'drawFillColor'},on:live((l,v)=>{l.style.fillColor=v;l.style.fill=true;})}),
  width:el('select',{id:'drawWidth',data:{label:'drawWidth'},on:{change:e=>changeLook(l=>{l.style.width=Number(e.target.value);})}}),
  dash:el('select',{id:'drawDash',data:{label:'drawDash'},on:{change:e=>changeLook(l=>{l.style.dash=e.target.value;})}}),
  text:iconButton('drawEditText','drawEditText',ICON.text,()=>openSettings('text')),
  settings:iconButton('drawOpenSettings','drawSettings',ICON.gear,()=>dlg?closeSettings(true):openSettings()),
  lock:iconButton('drawLock','drawLock',ICON.lock,()=>{const d=chosenItem();if(d){d.locked=!d.locked;commit();}}),
  copy:iconButton('drawDuplicate','drawDuplicate',ICON.copy,duplicate),
  del:iconButton('drawDelete','drawDelete',ICON.trash,removeSelected),
  name:el('input',{id:'drawPresetName',type:'text',maxLength:C.LIMITS.name,data:{label:'drawPresetName'}}),
  save:el('button',{type:'button',id:'drawPresetSave',data:{text:'drawPresetSave',label:'drawPresetSaveTip'},on:{click:()=>storePreset()}}),
  rename:el('button',{type:'button',id:'drawPresetRename',data:{text:'drawPresetRename'},on:{click:()=>{const id=panelId,name=ui.name.value;changePresets(s=>C.renamePreset(s,id,name));}}}),
  remove:el('button',{type:'button',id:'drawPresetDelete',data:{text:'drawPresetDelete'},on:{click:()=>{const id=panelId;changePresets(s=>C.deletePreset(s,id),()=>{chosen.delete(target()?.type);panelId=null;ui.name.value='';});}}}),
  def:el('input',{type:'checkbox',id:'drawPresetDefault',on:{change:e=>{const id=panelId,on=e.target.checked;changePresets(s=>C.setDefaultPreset(s,id,on));}}}),
 };
 ui.name.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();storePreset();}});
 ui.panel=el('div',{id:'drawPresetPanel',className:'draw-preset-panel',hidden:true},
  el('div',{className:'draw-row'},ui.name,ui.save),el('div',{className:'draw-row'},ui.rename,ui.remove),
  el('label',{className:'draw-check'},ui.def,el('span',{data:{text:'drawPresetDefault'}})));
 bar=el('div',{id:'drawBar',className:'draw-bar draw-ui',hidden:true,data:{label:'drawBar'}},ui.preset,ui.manage,ui.color,ui.fill,ui.width,ui.dash,ui.text,ui.settings,ui.lock,ui.copy,ui.del,ui.panel);
 bar.setAttribute('role','toolbar');
 bar.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!ui.panel.hidden){e.stopPropagation();togglePresets(false);ui.manage.focus();}
  else if(e.target===ui.name)e.stopPropagation();
 });
 return bar;
}
// The preset the look matches (the last picked one first); '' = a look of its own.
function matching(d){const own=presets.presets.filter(p=>p.tool===d.type),last=own.find(p=>p.id===chosen.get(d.type));return last&&C.sameLook(last,d)?last:own.find(p=>C.sameLook(p,d));}
const presetId=()=>{const d=shown(target());return d&&(matching(d)?.id||chosen.get(d.type));};
// The open panel stays on the preset it was opened for (or that was picked or saved in it), never on another one with the same look.
let panelId=null;
const presetNow=()=>presets.presets.find(p=>p.id===panelId);
function pickPreset(id){
 const p=presets.presets.find(x=>x.id===id),d=target();if(!p||!d||p.tool!==d.type){syncBar();return;}
 chosen.set(d.type,id);panelId=id;ui.name.value=p.name;changeLook(l=>Object.assign(l,lookOf(p)));
}
function storePreset(){const d=shown(target()),name=ui.name.value,id='p'+newId();if(d)changePresets(s=>C.savePreset(s,d.type,name,lookOf(d),id),r=>{chosen.set(d.type,r.id);panelId=r.id;notice('drawPresetSaved','success');});}
function togglePresets(open=ui.panel.hidden){
 if(open===!ui.panel.hidden)return;
 ui.panel.hidden=!open;ui.manage.setAttribute('aria-expanded',String(open));
 if(open){panelId=presetId();ui.name.value=presetNow()?.name||'';syncBar();placeBar();ui.name.focus();}
}
const setValue=(n,v)=>{if(n.value!==v)n.value=v;};
function syncBar(){
 const d=shown(target()),it=draft?undefined:chosenItem();
 if(!d||d.type===undefined){bar.hidden=true;ui.panel.hidden=true;return;}
 const own=presets.presets.filter(p=>p.tool===d.type),sig=[lang(),d.type,...own.map(p=>p.id+p.name+p.def)].join('\n');
 if(ui.preset.dataset.sig!==sig){ui.preset.dataset.sig=sig;options(ui.preset,[['',t('drawPresetNone')],...own.map(p=>[p.id,(p.def?'★ ':'')+p.name])],'');}
 setValue(ui.preset,matching(d)?.id||'');
 setValue(ui.color,d.color);ui.color.hidden=d.type==='measure';
 ui.fill.hidden=d.type!=='rect';if(d.type==='rect')setValue(ui.fill,d.style.fillColor||d.color);
 ui.width.hidden=ui.dash.hidden=d.type==='text';
 if(d.type!=='text'){options(ui.width,widths(d.style.width),String(d.style.width));options(ui.dash,DASH_LABEL(),d.style.dash);}
 ui.text.hidden=d.type==='measure'||!it;
 ui.lock.hidden=ui.copy.hidden=ui.del.hidden=!it;
 if(it){ui.lock.setAttribute('aria-pressed',String(it.locked));ui.lock.dataset.label=it.locked?'drawUnlock':'drawLock';ui.del.disabled=it.locked;}
 const p=presetNow();ui.rename.disabled=ui.remove.disabled=ui.def.disabled=!p;ui.def.checked=!!p?.def;
 for(const n of [bar,...bar.querySelectorAll('[data-label]')]){const s=t(n.dataset.label);if(n.getAttribute('aria-label')!==s){n.setAttribute('aria-label',s);if(n!==bar)n.title=s;}}
 for(const n of bar.querySelectorAll('[data-text]'))n.textContent=t(n.dataset.text);
 ui.name.placeholder=t('drawPresetName');
}
function bounds(d){
 const ps=points(d);if(!ps)return null;const [a,b=a]=ps,r=span(a,b);
 if(d.type==='hline')return {...r,x1:geo.left,x2:geo.left+geo.innerW};
 if(d.type==='vline')return {...r,y1:geo.top,y2:geo.bottom};
 if(d.type==='text'){const s=textBox.get(d.id)||{w:60,h:18};return {x1:a.x,x2:a.x+s.w,y1:a.y-d.style.textSize,y2:a.y-d.style.textSize+s.h};}
 if(d.type==='fib')for(const l of C.fibLevels(d)){const y=geo.yAt(l.price);r.y1=Math.min(r.y1,y);r.y2=Math.max(r.y2,y);}
 return r;
}
// The candle tooltip (studio.js: about 190 x 155 px at pointer +15 / -53, kept inside the box) stays away while the pointer is on the
// selected drawing and wherever it would lie under the floating toolbar.
let barBox=null;
function syncTip(){
 const d=barBox&&pointer&&chosenItem();let off=false;
 if(d){
  const x=Math.max(8,Math.min(geo.w-194,pointer.x+15)),y=Math.max(8,Math.min(geo.h-205,pointer.y-53));
  off=handleAt(d,pointer)>=0||hit(d,pointer)||x<barBox.x+barBox.w&&x+194>barBox.x&&y<barBox.y+barBox.h&&y+160>barBox.y;
 }
 document.body.classList.toggle('draw-tip-off',off);
}
function placeBar(){
 if(!bar||!geo)return;
 const it=draft?undefined:chosenItem(),d=it||armed,show=!!d&&!moving();
 if(bar.hidden===show)bar.hidden=!show;
 if(!show){barBox=null;syncTip();return;}
 const dock={x:geo.left,y:2},w=bar.offsetWidth,h=bar.offsetHeight,box=it&&bounds(shown(it)),area={left:geo.left,right:geo.left+geo.innerW,top:geo.top,bottom:geo.bottom};
 const seen=box&&box.x2>=area.left&&box.x1<=area.right&&box.y2>=area.top&&box.y1<=area.bottom,p=seen?C.barPosition(box,w,h,area,dock):dock;
 const x=Math.round(Math.max(0,Math.min(p.x,geo.w-w-2)))+'px',y=Math.round(p.y)+'px';
 if(bar.style.left!==x)bar.style.left=x;if(bar.style.top!==y)bar.style.top=y;
 bar.classList.toggle('up',p.y>geo.h/2);
 barBox={x:parseFloat(x),y:parseFloat(y),w,h};syncTip();
}

/* ---- settings dialog (A7, A9, A10, A11): live preview, Cancel restores ---- */
const dlgTarget=()=>dlg&&(dlg.id?item(dlg.id):armed);
function openSettings(tab){
 const d=target();if(!d||draft)return;
 closeSettings(true);togglePresets(false);
 dlg={id:d.id||null,type:d.type,from:clone(d),now:clone(d),tab:d.type==='text'?'text':tab||'style'};
 const box=el('dialog',{id:'drawSettings',className:'draw-settings draw-ui'});dlg.box=box;box.setAttribute('aria-labelledby','drawSettingsTitle');
 box.addEventListener('keydown',e=>{
  e.stopPropagation();   // chart shortcuts never act through the dialog
  if(e.key==='Escape'){e.preventDefault();closeSettings(false);}
  else if(e.target.getAttribute('role')==='tab'&&(e.key==='ArrowRight'||e.key==='ArrowLeft')){
   const tabs=[...box.querySelectorAll('[role=tab]')],n=tabs[(tabs.indexOf(e.target)+(e.key==='ArrowRight'?1:tabs.length-1))%tabs.length];dlg.tab=n.dataset.tab;renderSettings();box.querySelector(`[data-tab="${dlg.tab}"]`).focus();}
 });
 document.body.append(box);renderSettings();box.show();
 // Beside the drawing (else in the emptier half), so the live preview stays visible; the header can be dragged.
 const c=$('chart').getBoundingClientRect(),b=d.id&&bounds(d)||{x1:geo.w,x2:geo.w,y1:0,y2:0},x1=c.left+b.x1,x2=c.left+b.x2,w=box.offsetWidth;
 moveBox(box,x2+w+32<innerWidth?x2+24:x1-w-24>0?x1-w-24:x1+x2<innerWidth?innerWidth:0,innerWidth<w*2&&b.y1+b.y2<geo.h?innerHeight:c.top+geo.top+10);
 if(dlg.tab==='text')box.querySelector('#drawTextArea,select')?.focus();
}
function moveBox(box,x,y){box.style.left=Math.round(Math.max(8,Math.min(innerWidth-box.offsetWidth-8,x)))+'px';box.style.top=Math.round(Math.max(8,Math.min(innerHeight-box.offsetHeight-8,y)))+'px';}
function editPreview(fn){
 const d=shown(dlgTarget());if(!d)return;
 const l={...lookOf(d),text:d.text};fn(l);
 // Only the fields this edit touched; `now` keeps the earlier ones, `from` what they were when the dialog opened.
 dlg.now=C.merge(dlg.now,d,{...d,...C.normalizeLook(d.type,l),text:C.cleanText(l.text,C.LIMITS.text,C.LIMITS.lines)});
 refresh();paintLayer();
}
function closeSettings(ok){
 if(!dlg)return;
 const d=dlgTarget(),edited=ok&&d?shown(d):null,{box}=dlg,inside=box.contains(document.activeElement);dlg=null;box.close();box.remove();
 if(edited){
  if(d.type==='text'&&!edited.text)edited.text=d.text;   // an empty note would be invisible
  if(!C.sameLook(d,edited))rememberLook(edited);
  Object.assign(d,edited);if(d.id)commit();
 }
 refresh();
 if(inside&&bar&&!bar.hidden)ui.settings.focus();
}
function renderSettings(){
 const d=shown(dlgTarget());if(!d)return;const s=d.style,box=dlg.box,edit=editPreview;
 const row=(k,...kids)=>el('div',{className:'draw-field'},el('span',{textContent:t(k)}),el('div',{className:'draw-row'},...kids));
 const colour=(k,value,set)=>el('input',{type:'color',value,label:t(k),data:{edit:k},on:{input:e=>edit(l=>set(l,e.target.value))}});
 const select=(k,list,value,set)=>{const n=el('select',{label:t(k),data:{edit:k},on:{change:e=>edit(l=>set(l,e.target.value))}});options(n,list,value);return n;};
 const check=(k,on,set)=>el('label',{className:'draw-check'},el('input',{type:'checkbox',checked:on,data:{edit:k},on:{change:e=>edit(l=>set(l,e.target.checked))}}),el('span',{textContent:t(k)}));
 const percent=(k,value,set)=>{const out=el('output',{textContent:Math.round(value*100)+'%'});
  return [el('input',{type:'range',min:0,max:100,step:1,value:Math.round(value*100),label:t(k),data:{edit:k},on:{input:e=>{out.textContent=e.target.value+'%';edit(l=>set(l,Number(e.target.value)/100));}}}),out];};
 const typed=v=>v.trim()===''?NaN:Number(v.replace(',','.'));
 const page=[],boxy=d.type==='rect';
 if(dlg.tab==='style'){
  if(d.type!=='measure')page.push(row(boxy?'drawBorder':'drawLineColor',colour(boxy?'drawBorder':'drawLineColor',d.color,(l,v)=>{l.color=v;}),...(d.type==='text'?[]:percent(boxy?'drawBorderOpacity':'drawOpacity',s.opacity,(l,v)=>{l.style.opacity=v;}))));
  page.push(row('drawWidth',select('drawWidth',widths(s.width),String(s.width),(l,v)=>{l.style.width=Number(v);}),select('drawDash',DASH_LABEL(),s.dash,(l,v)=>{l.style.dash=v;})));
  if('fill' in s)page.push(el('div',{className:'draw-field'},check('drawFill',s.fill,(l,v)=>{l.style.fill=v;}),el('div',{className:'draw-row'},
   boxy?colour('drawFillColor',s.fillColor||d.color,(l,v)=>{l.style.fillColor=v;}):null,...percent('drawFillOpacity',s.fillOpacity,(l,v)=>{l.style.fillOpacity=v;}))));
 }else if(dlg.tab==='text'){
  if(d.id){const area=el('textarea',{id:'drawTextArea',rows:3,maxLength:C.LIMITS.text,value:d.text,label:t('drawTextLabel'),on:{input:e=>edit(l=>{l.text=e.target.value;})}});
   page.push(area,el('p',{className:'draw-hint',textContent:t('drawTextHint')}));}
  page.push(row('drawTextSize',select('drawTextSize',[...new Set([8,10,12,14,16,20,24,28,36,48,s.textSize])].sort((a,b)=>a-b).map(v=>[String(v),v+' px']),String(s.textSize),(l,v)=>{l.style.textSize=Number(v);}),
   colour('drawTextColor',s.textColor||d.color,(l,v)=>{if(d.type==='text'){l.color=v;l.style.textColor='';}else l.style.textColor=v;})));
  if(s.textH)page.push(row('drawTextPos',select('drawTextPos',[['left',t('drawLeft')],['center',t('drawCenter')],['right',t('drawRight')]],s.textH,(l,v)=>{l.style.textH=v;}),
   select('drawTextPos',[['top',t('drawTop')],['middle',t('drawMiddle')],['bottom',t('drawBottom')]],s.textV,(l,v)=>{l.style.textV=v;})));
  if(d.type==='text')page.push(el('div',{className:'draw-field'},check('drawFill',s.fill,(l,v)=>{l.style.fill=v;}),el('div',{className:'draw-row'},colour('drawFillColor',s.fillColor,(l,v)=>{l.style.fillColor=v;}),...percent('drawFillOpacity',s.fillOpacity,(l,v)=>{l.style.fillOpacity=v;}))));
 }else{
  const table=el('div',{className:'draw-levels'});
  const own=(lv,fn)=>edit(l=>{const x=l.style.levels.find(x=>x.id===lv.id);if(x)fn(x);});   // by id: the other pane may have removed a row above
  s.levels.forEach((lv,n)=>table.append(el('div',{className:'draw-level',data:{level:n}},
   el('input',{type:'checkbox',checked:lv.on,label:t('drawLevelOn')+' '+lv.v,on:{change:e=>own(lv,x=>{x.on=e.target.checked;})}}),
   el('input',{type:'text',inputMode:'decimal',className:'mono',value:String(lv.v),maxLength:12,label:t('drawLevelValue'),on:{input:e=>{const v=typed(e.target.value),ok=Number.isFinite(v)&&Math.abs(v)<=100;e.target.setAttribute('aria-invalid',String(!ok));if(ok)own(lv,x=>{x.v=v;});}}}),
   el('input',{type:'color',value:lv.color||d.color,label:t('drawLevelColor'),on:{input:e=>own(lv,x=>{x.color=e.target.value;})}}),
   el('input',{type:'text',value:lv.text,maxLength:C.LIMITS.levelText,placeholder:t('drawLevelText'),label:t('drawLevelText'),on:{input:e=>own(lv,x=>{x.text=e.target.value;})}}),
   el('button',{type:'button',className:'draw-btn',innerHTML:icon(ICON.x),label:t('drawLevelRemove'),on:{click:()=>{edit(l=>{l.style.levels=l.style.levels.filter(x=>x.id!==lv.id);});renderSettings();}}}))));
  page.push(table,el('div',{className:'draw-row'},
   el('button',{type:'button',id:'drawLevelAdd',textContent:'+ '+t('drawLevelAdd'),disabled:s.levels.length>=C.LIMITS.levels,on:{click:()=>{edit(l=>{l.style.levels.push({id:'l'+newId(),v:1.414,on:true,color:'',text:''});});renderSettings();const rows=box.querySelectorAll('.draw-level'),f=rows[rows.length-1].querySelector('input.mono');f.focus();f.select();}}}),
   el('button',{type:'button',id:'drawOneColor',textContent:t('drawOneColor'),on:{click:()=>{edit(l=>l.style.levels.forEach(x=>{x.color='';}));renderSettings();}}})),
   check('drawShowValue',s.showValue,(l,v)=>{l.style.showValue=v;}),check('drawShowPrice',s.showPrice,(l,v)=>{l.style.showPrice=v;}));
 }
 const tabs=(d.type==='text'?[['text','drawTabText']]:[['style','drawTabStyle'],...(d.type==='fib'?[['levels','drawTabLevels']]:[]),...(d.type==='measure'?[]:[['text','drawTabText']])]).map(([id,k])=>{
  const b=el('button',{type:'button',textContent:t(k),tabIndex:id===dlg.tab?0:-1,data:{tab:id},on:{click:()=>{dlg.tab=id;renderSettings();box.querySelector(`[data-tab="${id}"]`).focus();}}});b.setAttribute('role','tab');b.setAttribute('aria-selected',String(id===dlg.tab));return b;});
 const name=t(TOOLS.find(x=>x[0]===d.type)[1]).replace(/\s*\(.*\)$/,'');
 const head=el('header',{},el('h3',{id:'drawSettingsTitle',textContent:name+(d.id?'':' · '+t('drawNew'))}),el('button',{type:'button',className:'draw-btn',innerHTML:icon(ICON.x),label:t('drawClose'),on:{click:()=>closeSettings(false)}}));
 head.addEventListener('pointerdown',e=>{
  if(e.button!==0||e.target.closest('button'))return;const r=box.getBoundingClientRect(),dx=e.clientX-r.left,dy=e.clientY-r.top;
  head.setPointerCapture(e.pointerId);head.onpointermove=m=>moveBox(box,m.clientX-dx,m.clientY-dy);head.onpointerup=head.onpointercancel=()=>{head.onpointermove=null;};});
 const list=el('div',{className:'draw-tabs'},...tabs);list.setAttribute('role','tablist');
 const panel=el('div',{className:'draw-page'},...page);panel.setAttribute('role','tabpanel');
 const form=el('form',{on:{submit:e=>{e.preventDefault();closeSettings(true);}}},head,list,panel,el('footer',{},
  el('button',{type:'button',id:'drawReset',textContent:t('drawReset'),on:{click:()=>{edit(l=>Object.assign(l,C.defaultLook(d.type)));renderSettings();}}}),el('span'),
  el('button',{type:'button',id:'drawSettingsCancel',textContent:t('drawCancel'),on:{click:()=>closeSettings(false)}}),
  el('button',{type:'submit',id:'drawSettingsOk',className:'ok',textContent:t('drawOk')})));
 box.replaceChildren(form);
 if(box.open)moveBox(box,box.offsetLeft,box.offsetTop);
}

/* ---- toolbar -------------------------------------------------------- */
function cycleColor(){
 const next=c=>COLORS[(COLORS.indexOf(c)+1)%COLORS.length];
 if(target())return changeLook(l=>{l.color=next(l.color);});
 const c=next(swatch());setPrefs(p=>{for(const type of C.POINTS.keys())p.last[type]={...(p.last[type]||C.defaultLook(type)),color:c};});syncToolbar();   // nothing selected: colour of the next drawings
}
const swatch=()=>(shown(target())||prefs.last[lastType]||C.defaultLook(lastType)).color;
function buildToolbar(){
 const box=$('chartBox');if(!box||$('drawTools'))return;
 readPrefs();readPresets();
 const tools=document.createElement('div');tools.id='drawTools';tools.className='draw-tools';tools.setAttribute('role','toolbar');
 for(const [id,label,path] of TOOLS){
  const b=iconButton('',label,path,()=>setTool(tool===id&&id!=='cursor'?'cursor':id));b.dataset.tool=id;tools.appendChild(b);
 }
 tools.appendChild(Object.assign(document.createElement('span'),{className:'draw-sep'}));
 const extra=(...a)=>{const b=iconButton(...a);tools.appendChild(b);return b;};
 extra('drawMagnet','drawMagnet','M6 3v8a6 6 0 0 0 12 0V3h-4v8a2 2 0 0 1-4 0V3z',()=>{const on=!prefs.magnet;setPrefs(p=>{p.magnet=on;});syncToolbar();update();});
 extra('drawColor','drawColor','M12 3a9 9 0 1 0 0 18c1 0 2-1 2-2s-1-2 0-3h2a5 5 0 0 0 5-5c0-4-4-8-9-8z',cycleColor).classList.add('draw-swatch');
 extra('drawHide','drawHide','M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zm10-3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',()=>{closeSettings(true);hidden=!hidden;selected=null;refresh();});
 extra('drawClear','drawClear',ICON.trash,()=>{
  if(!items.length||!window.confirm(t('drawClearConfirm')))return;closeSettings(true);items=[];selected=null;commit();});
 const history=el('div',{id:'drawHistory',className:'draw-history draw-ui'},iconButton('drawUndo','drawUndo',ICON.undo,()=>step(true)),iconButton('drawRedo','drawRedo',ICON.redo,()=>step(false)));
 box.append(tools,history,buildBar());
 box.addEventListener('pointerdown',onDown,true);
 window.addEventListener('pointermove',onMove);
 window.addEventListener('pointerup',onUp);
 window.addEventListener('pointercancel',()=>{if(drag)cancelDrag();});
 for(const type of ['mousedown','click','dblclick'])box.addEventListener(type,e=>{if(ownUi(e))return;block(e);},true);
 box.addEventListener('pointerleave',()=>{if(pointer)pointer.over=false;if(!draft&&!drag&&snap)update();});
 window.addEventListener('keydown',onMods,true);window.addEventListener('keyup',onMods,true);
 window.addEventListener('blur',()=>{mods={shift:false,invert:false};if(tool!=='cursor'||drag)update();});
 window.addEventListener('resize',()=>{if(dlg)moveBox(dlg.box,dlg.box.offsetLeft,dlg.box.offsetTop);});
 window.addEventListener('storage',onStorage);
 document.addEventListener('keydown',onKey);
 $('languageSelect')?.addEventListener('change',()=>{syncToolbar();if(dlg)renderSettings();});
 syncToolbar();
}
// The switch in the overlays row (settings.js loads after this file, so it is wired once the page is complete).
function wireToggle(){
 const P=window.MSASSettings,b=$('toggleDraw');if(!P||!b)return;
 const sync=()=>{b.setAttribute('aria-pressed',String(!!P.layers.drawTools));if(!P.layers.drawTools&&tool!=='cursor')setTool('cursor');};   // no armed tool without its toolbar
 b.addEventListener('click',()=>P.set('drawTools',!P.layers.drawTools));P.onChange(sync);sync();
}
function syncToolbar(){
 const tools=$('drawTools');if(!tools)return;
 for(const b of document.querySelectorAll('#drawTools .draw-btn,#drawHistory .draw-btn')){const label=t(b.dataset.label);b.title=label;b.setAttribute('aria-label',label);}
 for(const b of tools.querySelectorAll('[data-tool]'))b.setAttribute('aria-pressed',String(b.dataset.tool===tool));
 $('drawMagnet').setAttribute('aria-pressed',String(prefs.magnet));
 $('drawHide').setAttribute('aria-pressed',String(hidden));
 $('drawColor').style.setProperty('--swatch',swatch());
 $('drawClear').disabled=!items.length;
 $('drawUndo').disabled=!undo.length;$('drawRedo').disabled=!redo.length;
 tools.dataset.count=String(items.length);
 syncBar();placeBar();
}
const gutter=w=>w<480?34:42;

window.MSASDraw={render,gutter,
 // Narrow read-only surface for tests and diagnostics.
 state:()=>({tool,selected,count:items.length,hidden,magnet:prefs.magnet,color:swatch(),key,items:clone(items.map(shown)),draft:draft&&clone(draft),
  snap:snap&&{t:snap.t,field:snap.field,p:snap.p,x:snap.x,y:snap.y},axis,presets:clone(presets.presets),canUndo:undo.length>0,canRedo:redo.length>0}),
 setTool,
 toCanvas:pt=>geo&&info?toPx(pt):null};
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',buildToolbar);else buildToolbar();
if(document.readyState==='complete')wireToggle();else document.addEventListener('DOMContentLoaded',wireToggle);
})();
