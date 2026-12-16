'use strict';
/* HELP-02 (T35/T36, node part): the pure core of static/help.js.
 * For every catalog fixture and both locales: the annotation y of every price equals the data-to-pixel mapping, every number shown in a
 * label / fact equals the catalog (engine-verified) value, labels never overlap candles or each other and stay inside the canvas,
 * EN and VI carry the same ids and no empty text, no threshold appears that the catalog does not carry.
 * Run: node tests/test_fb_b2_diagram.js
 */
const assert=require('node:assert/strict');
global.MsasHelpCatalog=require('../static/help_catalog.js');
const H=require('../static/help.js'),C=global.MsasHelpCatalog;

const hit=(a,b)=>a.x<b.x+b.w&&b.x<a.x+a.w&&a.y<b.y+b.h&&b.y<a.y+a.h;
const num=v=>String(Number(v));
let models=0,labels=0;
for(const id of Object.keys(C.FIXTURES)){
 const f=C.FIXTURES[id];
 for(const loc of ['en','vi'])for(const [W,Hh,dpr] of [[340,230,1],[340,230,2],[640,300,1],[250,230,1]]){
  const m=H.buildModel(id,loc,W,Hh,dpr),g=m.geo;models++;
  assert.equal(m.n,f.bars.length,id);
  const yAt=p=>g.top+(g.max-p)/(g.max-g.min)*g.innerH;
  // mapping: candles and every annotation sit on yAt(price)
  m.rows.forEach((r,i)=>{assert.equal(m.candles[i].yHigh,yAt(r.high),`${id} high ${i}`);assert.equal(m.candles[i].yLow,yAt(r.low),`${id} low ${i}`);});
  for(const d of m.dots){assert.equal(d.y,yAt(d.price),`${id} dot ${d.key}`);assert.equal(d.x,m.xAt(d.index),`${id} dot x`);}
  for(const l of m.levels)assert.equal(l.y,yAt(l.price),`${id} level ${l.key}`);
  for(const z of m.zones){assert.equal(z.y0,yAt(z.priceHigh));assert.equal(z.y1,yAt(z.priceLow));}
  // every plotted price lies within the plot, every candle inside the canvas
  for(const c of m.candles){assert.ok(c.yHigh>=g.top&&c.yLow<=g.bottom,`${id} candle in plot`);}
  // swing dots really sit on the candle high / low the engine names
  for(const x of f.expected.filter(e=>e.check==='swing')){
   assert.equal(x.type==='SH'?m.rows[x.index].high:m.rows[x.index].low,x.price,`${id} ${x.id} price is the candle extreme`);
   const d=m.dots.find(q=>q.index===x.index&&q.price===x.price);assert.ok(d,`${id} swing dot ${x.id}`);
   assert.ok(m.knowns.some(k=>k.index===x.knownAt),`${id} known-at line for ${x.id}`);
  }
  // line positions are pinned (G5 F3): an event is known at its closing candle, and its level ends there; a CISD line starts at its reference candle
  for(const x of f.expected.filter(e=>e.check==='event'&&['cisd','major_reversal','mss_weak'].includes(e.kind))){
   if(x.kind==='major_reversal'&&x.data.brokenLevel==null)continue;
   assert.ok(m.knowns.some(k=>k.index===x.at),`${id} ${x.kind}@${x.at} known-at line sits on the closing candle`);
   assert.ok(!m.knowns.some(k=>k.index===x.at+1&&!f.expected.some(q=>q.at===x.at+1)),`${id} no known-at line one candle late for ${x.kind}@${x.at}`);
   const price=x.kind==='cisd'?x.data.referenceOpen:x.data.brokenLevel;
   const ls=m.levels.filter(l=>l.price===price&&l.index2===x.at);
   assert.ok(ls.length===1,`${id} ${x.kind}@${x.at}: exactly one level at ${price} ending on the closing candle`);
   if(x.kind==='cisd')assert.equal(ls[0].index,x.data.referenceStartIndex,`${id} CISD reference line starts at its reference candle`);
  }
  // label geometry: inside the canvas, not on any candle, not on each other
  const cand=m.candles.map(c=>({x:c.x-g.bodyW/2,y:c.yHigh,w:g.bodyW,h:c.yLow-c.yHigh}));
  m.labels.forEach((a,i)=>{
   labels++;const r=a.rect;
   assert.ok(r.x>=0&&r.y>=0&&r.x+r.w<=W&&r.y+r.h<=Hh,`${id} ${W}x${Hh} label inside canvas ${a.text}`);
   cand.forEach((c,k)=>assert.ok(!hit(r,c),`${id} ${loc} ${W}x${Hh} label "${a.text}" overlaps candle ${k}`));
   m.labels.slice(i+1).forEach(b=>assert.ok(!hit(r,b.rect),`${id} labels "${a.text}" / "${b.text}" overlap`));
   assert.ok(a.text&&a.text.trim(),'label text');
  });
  // numbers shown equal catalog values: every expected price appears in a label or in the facts text
  const facts=f.expected.map(x=>H.factText(x,loc)).join('\n'),labelText=m.labels.map(l=>l.text).join('\n');
  for(const x of f.expected){
   const t=H.factText(x,loc);assert.ok(t&&!/undefined|NaN|\[object/.test(t),`${id} fact text ${t}`);
   if(x.check==='swing'){assert.ok(t.includes(num(x.price))&&t.includes(String(x.knownAt))&&t.includes(String(x.index)),t);assert.ok(labelText.includes(`${x.id} ${num(x.price)}`),`${id} label ${x.id}`);}
   if(x.check==='event'&&x.data.brokenLevel!=null)assert.ok(t.includes(num(x.data.brokenLevel)),t);
   if(x.check==='event'&&x.data.close!=null)assert.ok(labelText.includes(num(x.data.close)),`${id} close label`);
   if(x.check==='event'&&x.data.referenceOpen!=null)assert.ok(labelText.includes(num(x.data.referenceOpen)),`${id} ref open label`);
   if(x.check==='fvg'){assert.ok(labelText.includes(`${num(x.bottom)}–${num(x.top)}`),`${id} fvg label`);assert.ok(t.includes(num(x.top))&&t.includes(num(x.bottom)));}
  }
  // no invented numbers: every number in the facts text is derivable from the expected record or is a candle index
  const allowed=new Set();JSON.stringify(f.expected,(k,v)=>{if(typeof v==='number')allowed.add(num(v));return v;});
  for(const n of facts.replace(/\b[a-z_]+:\d+:\d+/g,'').match(/(?<![\w-])\d+(?:\.\d+)?/g)||[]){if(/^[HSL]?\d/.test(n)&&allowed.has(n))continue;assert.ok(allowed.has(n),`${id} ${loc} fact shows unknown number ${n}`);}
 }
}
// facts and labels: EN/VI parity per fixture (same count, VI has no English connective words)
for(const id of Object.keys(C.FIXTURES)){
 const f=C.FIXTURES[id];
 const en=f.expected.map(x=>H.factText(x,'en')),vi=f.expected.map(x=>H.factText(x,'vi'));
 assert.equal(en.length,vi.length);
 vi.forEach((t,i)=>{assert.ok(t.trim(),'vi fact');assert.ok(!/\b(known|status|price|accepted|does not|State at|No )\b/.test(t),`${id} VI fact has English words: ${t}`);});
 const me=H.buildModel(id,'en',340,230,1),mv=H.buildModel(id,'vi',340,230,1);
 assert.deepEqual(me.dots.map(d=>[d.index,d.price]),mv.dots.map(d=>[d.index,d.price]),`${id} same anchors EN/VI`);
 assert.deepEqual(me.levels.map(d=>[d.index,d.price]),mv.levels.map(d=>[d.index,d.price]));
 assert.equal(me.labels.length,mv.labels.length);
}
// topics: ids identical across locales, every topic has text in both, group map covers all 13
const te=H.allTopics('en'),tv=H.allTopics('vi');
assert.deepEqual(te.map(t=>t.id),['H01','H02','H03','H04','H05','H06','H07','H08','H09','H10','H11','H12','H13']);
assert.deepEqual(te.map(t=>t.id),tv.map(t=>t.id));
for(const t of [...te,...tv]){assert.ok(t.title&&t.subtitle&&t.group,t.id);}
// UI guides: bilingual sections of identical shape, real controls only (no BoS / Historical / FVG thresholds)
for(const a of H.UI_ARTICLES){
 const e=a.text.en,v=a.text.vi;assert.equal(e.sections.length,v.sections.length,a.id);
 e.sections.forEach((s,i)=>{assert.deepEqual(Object.keys(s).sort(),Object.keys(v.sections[i]).sort(),`${a.id} section ${i} shape`);
  for(const k of ['p','ul','ol','kv','p2'])if(s[k])assert.equal(s[k].length,v.sections[i][k].length,`${a.id} ${k}`);});
 const all=JSON.stringify(a.text);assert.ok(!/\bBoS\b|Historical|HISTORICAL|0\.6\b|threshold/i.test(all),`${a.id} must not advertise unimplemented features`);
}
// H03 keys are the real keys of static/studio.js
const fs=require('node:fs'),studio=fs.readFileSync(require('node:path').join(__dirname,'../static/studio.js'),'utf8');
for(const k of ["evt.key==='End'","evt.key==='r'","evt.key==='ArrowLeft'","evt.key==='+'","evt.key===' '"])assert.ok(studio.includes(k),k);
// FVG: the catalog flags thresholds as provisional; the Help status for H12 is experimental, all provisional articles say so
assert.equal(H.statusOf('H12'),'exp');assert.equal(H.statusOf('H04'),'source');assert.equal(H.statusOf('H09'),'source');assert.equal(H.statusOf('H10'),'prov');assert.equal(H.statusOf('H01'),'ui');
console.log(`B2 diagram core PASS: ${models} models, ${labels} labels, ${Object.keys(C.FIXTURES).length} fixtures x2 locales`);
