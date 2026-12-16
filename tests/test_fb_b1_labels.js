'use strict';
/* Feedback B1 / UI-05, acceptance T29: the gutter badge stacking solver (static/chart_labels.js).
 * A level LINE is never moved; only its badge may move vertically, and only when something else is in the way.
 * Pure Node, deterministic.  Run: node tests/test_fb_b1_labels.js */
const assert=require('node:assert/strict');
const L=require('../static/chart_labels.js');

const H=18,GAP=5,BOX={top:40,bottom:500,h:H,gap:GAP};
const item=(id,y,prio=1,extra={})=>({id,y,h:H,prio,...extra});
const run=(items,o={})=>L.stackBadges(items,{...BOX,...o});
const by=(r,id)=>r.placed.find(p=>p.id===id);
const rect=p=>({y0:p.cy-p.h/2,y1:p.cy+p.h/2});
const overlap=(a,b,gap)=>a.y0<b.y1+gap-1e-9&&b.y0<a.y1+gap-1e-9;
function invariants(r,items,o={}){
 const box={...BOX,...o};
 for(const p of r.placed){
  assert(p.cy-p.h/2>=box.top-1e-9&&p.cy+p.h/2<=box.bottom+1e-9,`${p.id} inside the plot`);
  const src=items.find(i=>i.id===p.id);
  assert.equal(p.anchorY,src.y,`${p.id}: the anchor (the line) is reported unchanged`);
  assert.equal(p.leader,Math.abs(p.cy-Math.max(box.top+p.h/2,Math.min(box.bottom-p.h/2,src.y)))>=.5,`${p.id}: leader iff displaced`);
 }
 for(let a=0;a<r.placed.length;a++)for(let b=a+1;b<r.placed.length;b++)
  assert(!overlap(rect(r.placed[a]),rect(r.placed[b]),box.gap),`${r.placed[a].id} / ${r.placed[b].id} keep a ${box.gap}px gap`);
 for(const p of r.placed)for(const o of box.avoid||[])assert(!overlap(rect(p),{y0:o.y0,y1:o.y1},box.gap),`${p.id} clear of obstacle`);
 assert.equal(r.placed.length+r.hidden.length,items.length,'every item is placed or reported hidden');
}

// 1. nothing in the way: every badge sits exactly on its line, no leader
{
 const items=[item('MH',120),item('ML',300),item('REV',210,3)],r=run(items);
 invariants(r,items);
 for(const p of r.placed)assert(!p.leader&&p.cy===p.anchorY,p.id+' on its own line');
 assert.deepEqual(r.hidden,[]);
}
// 2. two levels on the same price: the higher priority keeps the line, the other steps aside with a leader
{
 const items=[item('ML',200,2),item('REV',200,3)],r=run(items);
 invariants(r,items);
 assert.equal(by(r,'REV').cy,200,'reversal badge stays on the line');
 assert(by(r,'REV').leader===false&&by(r,'ML').leader===true,'ML moves, with a leader');
 assert.equal(Math.abs(by(r,'ML').cy-200),H+GAP,'moved by exactly one badge height plus the gap');
}
// 3. design state C: ML 44,875 / MSS 44,860 / live pill ~ 6 px apart -> stacked, none overlapping
{
 const items=[item('MH',60),item('ML',301),item('REV',307,3)],r=run(items);
 invariants(r,items);
 assert.equal(by(r,'REV').cy,307,'MSS badge pinned to its line');
 assert(by(r,'ML').cy<307-H,'ML pushed up clear of the MSS badge');
}
// 4. a dense cluster of four near-identical levels: all placed (room), priority order decides who stays
{
 const items=[item('iSL',250,1),item('ML',251,2),item('REV',252,3),item('iSH',253,1)],r=run(items);
 invariants(r,items);
 assert.equal(by(r,'REV').cy,252);
 assert.equal(r.hidden.length,0);
}
// 5. edges: an anchor above the top / below the bottom edge is clamped to a fully visible badge
{
 const items=[item('A',BOX.top-30),item('B',BOX.bottom+30)],r=run(items);
 invariants(r,items);
 assert.equal(by(r,'A').cy,BOX.top+H/2);assert.equal(by(r,'B').cy,BOX.bottom-H/2);
}
// 6. obstacles (e.g. a live-price pill on a narrow layout): badges step around them
{
 const avoid=[{y0:190,y1:212}],items=[item('REV',200,3),item('MH',150,2)],r=run(items,{avoid});
 invariants(r,items,{avoid});
 assert(by(r,'REV').leader,'the badge that would sit on the obstacle moved');
}
// 7. overflow: more badges than rows -> the lowest priorities are dropped (reported), never overlapped or clipped
{
 const tiny={top:0,bottom:3*(H+GAP)-GAP},items=[item('a',10,1),item('b',20,2),item('c',30,3),item('d',40,1),item('e',50,2)],r=run(items,tiny);
 invariants(r,items,tiny);
 assert.equal(r.placed.length,3);
 assert.deepEqual(r.hidden.slice().sort(),['a','d'],'lowest priority hidden');
}
// 8. deterministic and independent of the input order
{
 const items=[item('p',100,1),item('q',104,2),item('r',108,3),item('s',112,2),item('t',400,1)];
 const a=JSON.stringify(run(items).placed.slice().sort((x,y)=>x.id<y.id?-1:1));
 const b=JSON.stringify(run(items.slice().reverse()).placed.slice().sort((x,y)=>x.id<y.id?-1:1));
 assert.equal(a,b,'input order does not matter');
 assert.equal(a,JSON.stringify(run(items).placed.slice().sort((x,y)=>x.id<y.id?-1:1)),'stable across runs');
}
// 9. randomised: invariants hold for many layouts (seeded)
{
 let s=12345;const rnd=()=>(s=(s*1103515245+12345)&0x7fffffff)/0x7fffffff;
 for(let n=0;n<400;n++){
  const k=1+Math.floor(rnd()*6),items=[];
  for(let i=0;i<k;i++)items.push(item('i'+i,-50+rnd()*620,1+Math.floor(rnd()*3)));
  const avoid=rnd()<.5?[{y0:100+rnd()*200,y1:130+rnd()*250}]:[];
  invariants(run(items,{avoid}),items,{avoid});
 }
}
// 10. bad input is rejected, not guessed
assert.throws(()=>run([item('x',NaN)]),/finite/);
assert.throws(()=>run([item('x',1),item('x',2)]),/duplicate/);
console.log('test_fb_b1_labels PASS: 10 groups (anchor never moved, stacking, obstacles, edges, overflow policy, determinism, 400 random layouts)');
