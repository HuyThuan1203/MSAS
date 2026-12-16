/* Gutter badge stacking for the chart (feedback UI-05, acceptance T29). Pure, dependency-free, presentation only.
 *
 * A level LINE is drawn at its exact price and is never moved. Its BADGE (the label in the right gutter) normally sits on the line;
 * when badges would overlap each other (or an obstacle) the lower-priority badge steps up or down and is joined to its line by a
 * short oblique leader. If the gutter has no room left, the lowest-priority badges are dropped and REPORTED in `hidden` (the caller
 * documents that policy); nothing is ever drawn overlapping or outside the plot.
 *
 * stackBadges(items, {top, bottom, h?, gap?, avoid?})
 *   items : [{id, y, h, prio}]  y = pixel y of the line the badge belongs to (may be outside [top,bottom]: the badge is clamped
 *           to a fully visible position); h = badge height; prio = higher keeps its place first (ties: smaller |y - clamp| then id).
 *   avoid : [{y0, y1}] vertical bands no badge may touch (within `gap`).
 *   -> {placed:[{id, cy, h, anchorY, leader, prio}], hidden:[id]}  cy = badge CENTRE y; leader = displaced from its (clamped) line.
 * Deterministic: the result does not depend on the input order.
 */
(function(root,factory){
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  root.MsasChartLabels=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const EPS=1e-9;
function stackBadges(items,opts){
  const {top,bottom,gap=5,avoid=[]}=opts||{};
  if(!Array.isArray(items))throw TypeError('items must be an array');
  if(!Number.isFinite(top)||!Number.isFinite(bottom)||bottom<top)throw RangeError('top/bottom must be finite and ordered');
  const ids=new Set();
  for(const it of items){
    if(!Number.isFinite(it.y)||!Number.isFinite(it.h)||it.h<=0)throw RangeError('item '+it.id+': y and h must be finite');
    if(ids.has(it.id))throw Error('duplicate id '+it.id);
    ids.add(it.id);
  }
  const clamp=(v,h)=>Math.max(top+h/2,Math.min(bottom-h/2,v));
  // priority first (high prio is placed first and keeps its line), then proximity of the line to the plot, then id: input-order free.
  const order=items.map(it=>({...it,want:clamp(it.y,it.h),prio:it.prio||0}))
    .sort((a,b)=>b.prio-a.prio||a.want-b.want||(a.id<b.id?-1:a.id>b.id?1:0));
  const taken=avoid.filter(o=>Number.isFinite(o.y0)&&Number.isFinite(o.y1)).map(o=>({y0:Math.min(o.y0,o.y1),y1:Math.max(o.y0,o.y1)}));
  const placed=[],hidden=[];
  const free=(cy,h)=>{
    const y0=cy-h/2,y1=cy+h/2;
    if(y0<top-EPS||y1>bottom+EPS)return false;
    for(const r of taken)if(y0<r.y1+gap-EPS&&r.y0<y1+gap-EPS)return false;
    return true;
  };
  for(const it of order){
    const cands=[it.want];
    for(const r of taken){cands.push(r.y0-gap-it.h/2,r.y1+gap+it.h/2);}
    cands.push(top+it.h/2,bottom-it.h/2);
    let best=null;
    for(const c of cands){
      if(!free(c,it.h))continue;
      const d=Math.abs(c-it.want);
      if(best===null||d<best.d-EPS||(Math.abs(d-best.d)<=EPS&&c<best.c))best={c,d};
    }
    if(best===null){hidden.push(it.id);continue;}
    placed.push({id:it.id,cy:best.c,h:it.h,anchorY:items.find(x=>x.id===it.id).y,leader:Math.abs(best.c-it.want)>=.5,prio:it.prio});
    taken.push({y0:best.c-it.h/2,y1:best.c+it.h/2});
  }
  if(hidden.length){   // the nearest-first pass can fragment a tight gutter: try an order-preserving pack before dropping anything
    let keep=order.slice();
    while(keep.length>placed.length){
      const rows=pack(keep,top,bottom,gap,avoid,clamp);
      if(rows){
        const drop=new Set(order.filter(o=>!keep.includes(o)).map(o=>o.id));
        return finish(rows.map(r=>({id:r.id,cy:r.cy,h:r.h,anchorY:items.find(x=>x.id===r.id).y,leader:Math.abs(r.cy-r.want)>=.5,prio:r.prio})),[...drop],items);
      }
      // drop the lowest priority (ties: the one farthest from the plot centre of mass is irrelevant -> last in `order`)
      keep=keep.slice(0,-1);
    }
  }
  return finish(placed,hidden,items);
}
function finish(placed,hidden,items){
  placed.sort((a,b)=>a.cy-b.cy||(a.id<b.id?-1:1));
  return {placed,hidden:hidden.slice().sort(),count:items.length};
}
// Order-preserving pack: sort by wanted position, sweep down (push), then sweep up (pull back inside), bumping over obstacles.
function pack(list,top,bottom,gap,avoid,clamp){
  const bands=avoid.filter(o=>Number.isFinite(o.y0)&&Number.isFinite(o.y1)).map(o=>({y0:Math.min(o.y0,o.y1),y1:Math.max(o.y0,o.y1)})).sort((a,b)=>a.y0-b.y0);
  const rows=list.slice().sort((a,b)=>a.want-b.want||(a.id<b.id?-1:1)).map(r=>({...r,cy:r.want}));
  const down=(cy,h)=>{for(let again=true;again;){again=false;for(const b of bands)if(cy-h/2<b.y1+gap-EPS&&b.y0<cy+h/2+gap-EPS){cy=b.y1+gap+h/2;again=true;}}return cy;};
  const up=(cy,h)=>{for(let again=true;again;){again=false;for(let i=bands.length-1;i>=0;i--){const b=bands[i];if(cy-h/2<b.y1+gap-EPS&&b.y0<cy+h/2+gap-EPS){cy=b.y0-gap-h/2;again=true;}}}return cy;};
  for(let i=0;i<rows.length;i++){
    const min=i?rows[i-1].cy+rows[i-1].h/2+gap+rows[i].h/2:-Infinity;
    rows[i].cy=down(Math.max(rows[i].cy,min),rows[i].h);
  }
  for(let i=rows.length-1;i>=0;i--){
    const max=i<rows.length-1?rows[i+1].cy-rows[i+1].h/2-gap-rows[i].h/2:Infinity;
    if(rows[i].cy>max||rows[i].cy+rows[i].h/2>bottom)rows[i].cy=up(Math.min(rows[i].cy,max,bottom-rows[i].h/2),rows[i].h);
  }
  for(let i=0;i<rows.length;i++){
    const r=rows[i];
    if(r.cy-r.h/2<top-EPS||r.cy+r.h/2>bottom+EPS)return null;
    if(i&&r.cy-r.h/2<rows[i-1].cy+rows[i-1].h/2+gap-EPS)return null;
    for(const b of bands)if(r.cy-r.h/2<b.y1+gap-EPS&&b.y0<r.cy+r.h/2+gap-EPS)return null;
  }
  return rows;
}
return {stackBadges};
});
