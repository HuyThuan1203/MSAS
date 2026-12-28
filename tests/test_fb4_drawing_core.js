'use strict';
/* Feedback 4, lane A: pure drawing logic (static/drawing_core.js). Requirement ids are in docs/v7/FEEDBACK4_SPEC.md. */
const assert=require('node:assert/strict');
const C=require('../static/drawing_core.js');
let n=0;const test=(name,fn)=>{try{fn();n++;}catch(e){console.error('FAIL '+name);throw e;}};
let seed=20261224;const rnd=()=>{seed=(seed*1103515245+12345)%2147483648;return seed/2147483648;},between=(a,b)=>a+(b-a)*rnd();
const time=i=>new Date(Date.UTC(2025,0,1)+i*9e5).toISOString().slice(0,19).replace('T',' ');

function chart({bars=40,total=300,current=250,height=560,width=900,min,max}={}){
 const candles=[];let p=3000;
 for(let i=0;i<total;i++){const o=p,c=o+between(-6,6),h=Math.max(o,c)+between(0,4),l=Math.min(o,c)-between(0,4);candles.push({time:time(i),open:+o.toFixed(2),high:+h.toFixed(2),low:+l.toFixed(2),close:+c.toFixed(2)});p=c;}
 const first=Math.max(0,current-bars+1),view=candles.slice(first,current+1);
 const lo=min??Math.min(...view.map(c=>c.low))-3,hi=max??Math.max(...view.map(c=>c.high))+3,left=69,top=37,step=width/bars;
 const geo={left,top,bottom:top+height,innerW:width,innerH:height,step,first,count:bars,min:lo,max:hi,xAt:i=>left+(i-first+.5)*step,yAt:v=>top+(hi-v)/(hi-lo)*height};
 const map=new Map(candles.map((c,i)=>[c.time,i]));
 return {candles,current,geo,indexOf:t=>map.get(t)};
}
const point=(q,o)=>C.resolvePoint({...q,magnet:true,radius:C.MOUSE,prev:null,anchor:null,shift:false,axis:null,...o});
const ohlc=c=>[c.open,c.high,c.low,c.close];

test('A1/A3/A4 a snapped anchor is exactly one of the four OHLC numbers of a visible, closed candle; outside the radius the pointer is free',()=>{
 for(const bars of [8,40,200]){
  const q=chart({bars});let snapped=0,free=0;
  for(let k=0;k<4000;k++){
   const x=between(q.geo.left,q.geo.left+q.geo.innerW),y=between(q.geo.top,q.geo.bottom),r=point(q,{x,y});
   // independent nearest search over every visible value
   let best=Infinity;
   for(let i=q.geo.first;i<=q.current;i++)for(const v of ohlc(q.candles[i]))best=Math.min(best,Math.hypot(Math.max(0,Math.abs(x-q.geo.xAt(i))-q.geo.step*.4),q.geo.yAt(v)-y));
   if(r.snap){
    snapped++;const i=q.indexOf(r.pt.t);
    assert.ok(i>=q.geo.first&&i<=q.current);assert.equal(r.pt.d,0);assert.ok(ohlc(q.candles[i]).includes(r.pt.p));
    assert.ok(best<=C.MOUSE.enter+1e-9);assert.ok(Math.abs(r.snap.dist-best)<1e-9,'must be the nearest value');
    assert.equal(r.snap.y,q.geo.yAt(r.pt.p));assert.equal(r.snap.x,q.geo.xAt(i));
   }else{free++;assert.ok(best>C.MOUSE.enter-1e-9);assert.ok(Math.abs(q.geo.xAt(q.indexOf(r.pt.t)+r.pt.d)-x)<1e-6);assert.ok(Math.abs(q.geo.yAt(r.pt.p)-y)<1e-6);}
  }
  assert.ok(snapped>100&&free>100,`${bars} bars: ${snapped} snapped, ${free} free`);
 }
});
test('A1 the reported cases: 10 px above a high, between two candles, neighbour candle at 200 bars',()=>{
 for(const bars of [8,40,200]){const q=chart({bars}),i=q.current-4,x=q.geo.xAt(i),y=q.geo.yAt(q.candles[i].high);
  assert.ok(point(q,{x,y:y-10}).snap);
  if(bars>8)assert.ok(point(q,{x:x+q.geo.step*.5,y}).snap,'exactly between two candles');
 }
});
test('A3 hysteresis: enter < leave, one stable choice, no flicker',()=>{
 for(const r of [C.MOUSE,C.TOUCH])assert.ok(r.enter<r.leave);
 for(const bars of [8,40,200]){
  const q=chart({bars});let prev=null;
  for(let k=0;k<6000;k++){
   const x=between(q.geo.left,q.geo.left+q.geo.innerW),y=prev&&rnd()<.8?prev.y+between(-22,22):between(q.geo.top,q.geo.bottom),xx=prev&&rnd()<.8?prev.x+between(-22,22):x;
   const a=C.snapTarget(xx,y,q,prev),b=C.snapTarget(xx,y,q,a),c=C.snapTarget(xx,y,q,b);
   assert.deepEqual(b,a,'a resting pointer keeps its target');assert.deepEqual(c,a);
   // jitter of 1 px around the point never toggles between two targets
   const ids=[];let s=a;for(let j=0;j<12;j++){s=C.snapTarget(xx+(j%2?.5:-.5),y+(j%2?.5:-.5),q,s);ids.push(s&&s.i+s.field);}
   let changes=0;for(let j=1;j<ids.length;j++)if(ids[j]!==ids[j-1])changes++;
   const near=a?ohlc(q.candles[a.i]).some(v=>{const d=Math.abs(q.geo.yAt(v)-a.y);return d>0&&d<5;})||q.geo.step<8:false;
   if(!near)assert.ok(changes<=1,'flicker '+ids);
   prev=a;
  }
 }
 const q=chart({bars:20}),i=q.current-5,x=q.geo.xAt(i),y=q.geo.yAt(q.candles[i].high)
 ,on=C.snapTarget(x,y,q);assert.equal(on.field,'high');
 assert.equal(C.snapTarget(x,y-14,q,null),null,'14 px: outside the enter radius');
 assert.equal(C.snapTarget(x,y-14,q,on).field,'high','14 px: still held');
 assert.equal(C.snapTarget(x,y-19,q,on),null,'19 px: released');
});
test('A3 two values a few pixels apart are both reachable',()=>{
 const q=chart({bars:20}),i=q.current-3,c=q.candles[i],px=(q.geo.max-q.geo.min)/q.geo.innerH;
 c.high=+(c.close+0).toFixed(2);c.open=c.low=c.close-60*px;c.high=c.close+3*px;
 const x=q.geo.xAt(i);let s=C.snapTarget(x,q.geo.yAt(c.close),q);assert.equal(s.field,'close');
 s=C.snapTarget(x,q.geo.yAt(c.high),q,s);assert.equal(s.field,'high');s=C.snapTarget(x,q.geo.yAt(c.close),q,s);assert.equal(s.field,'close');
});
test('A3 candles right of the replay cursor and prices outside a manual range are never targets',()=>{
 const q=chart({bars:40,current:20});q.geo.first=0;q.geo.xAt=i=>q.geo.left+(i+.5)*q.geo.step;
 for(let i=21;i<40;i++)for(const v of ohlc(q.candles[i])){
  const r=point(q,{x:q.geo.xAt(i),y:q.geo.yAt(v)});
  assert.ok(q.indexOf(r.pt.t)<=20,'a future candle time must not be stored');if(r.snap)assert.ok(r.snap.i<=20);
 }
 // a manual range whose top edge lies 5 px below a high: the high is 9 px from the pointer but not on screen
 const m=chart({bars:40}),i=m.current-5,c=m.candles[i];c.high=c.open+40;c.low=c.close=c.open-40;
 for(let k=m.geo.first;k<=m.current;k++)if(k!==i){const v=m.candles[k];v.open=v.high=v.low=v.close=c.open-40;}
 const px=20/m.geo.innerH;m.geo.max=c.high-5*px;m.geo.min=m.geo.max-20;m.geo.yAt=v=>m.geo.top+(m.geo.max-v)/px;
 assert.ok(Math.abs(m.geo.yAt(c.high)-(m.geo.top-5))<1e-6);assert.equal(C.snapTarget(m.geo.xAt(i),m.geo.top+4,m),null);
});
test('A5/A6 Shift: horizontal = same price, vertical = same time and offset, exactly, with and without magnet',()=>{
 for(const bars of [8,40,200])for(const magnet of [false,true]){
  const q=chart({bars});let h=0,v=0,fs=0;
  for(let k=0;k<3000;k++){
   const anchor=point(q,{x:between(q.geo.left,q.geo.left+q.geo.innerW),y:between(q.geo.top,q.geo.bottom),magnet:rnd()<.5}).pt;
   const r=point(q,{x:between(q.geo.left,q.geo.left+q.geo.innerW),y:between(q.geo.top,q.geo.bottom),anchor,shift:true,magnet});
   if(r.axis==='h'){h++;assert.equal(r.pt.p,anchor.p);if(magnet&&r.snap){assert.equal(r.pt.d,0);assert.equal(r.snap.field,null);}}
   else{v++;assert.equal(r.pt.t,anchor.t);assert.equal(r.pt.d,anchor.d);
    if(r.snap){fs++;const i=q.indexOf(anchor.t)+Math.round(anchor.d);assert.ok(ohlc(q.candles[i]).includes(r.pt.p));}}
  }
  assert.ok(h>300&&v>300);if(magnet)assert.ok(fs>20,'the free axis still snaps');
 }
});
test('A5 the axis comes from the relative position and does not flip around the diagonal',()=>{
 assert.equal(C.axisLock(100,5),'h');assert.equal(C.axisLock(-100,-5),'h');assert.equal(C.axisLock(5,-100),'v');assert.equal(C.axisLock(0,0),'h');assert.equal(C.axisLock(0,0,'v'),'v');
 for(let k=0;k<5000;k++){
  const a=between(0,Math.PI*2),r=between(1,500),dx=Math.cos(a)*r,dy=Math.sin(a)*r,deg=Math.atan2(Math.abs(dy),Math.abs(dx))*180/Math.PI;
  for(const prev of ['h','v']){const x=C.axisLock(dx,dy,prev);assert.equal(C.axisLock(dx,dy,x),x);if(deg>40.01&&deg<49.99)assert.equal(x,prev);if(deg<39.9)assert.equal(x,'h');if(deg>50.1)assert.equal(x,'v');}
 }
});
test('moving a horizontal or vertical line keeps it exact and never stores a future candle',()=>{
 const q=chart();
 for(let k=0;k<2000;k++){
  const i=Math.floor(between(215,250)),j=Math.floor(between(215,250)),p=q.candles[i].high,bars=between(-60,60),dp=between(-30,30);
  const a=C.shiftPoint({t:time(i),d:0,p},i,bars,dp,q),b=C.shiftPoint({t:time(j),d:0,p},j,bars,dp,q);assert.equal(a.p,b.p);
  assert.ok(Math.abs(q.indexOf(a.t)+a.d-(i+bars))<1e-9);assert.ok(q.indexOf(a.t)<=q.current);
 }
});

const pts=[{t:time(1),d:0,p:10},{t:time(5),d:.25,p:12}];
test('A12 drawings saved by the previous version load with the same look',()=>{
 const old=[{id:'d1',type:'trend',color:'#c0392b',pts},{id:'d2',type:'fib',color:'#1f4e8c',pts},{id:'d3',type:'rect',color:'#1f4e8c',pts},{id:'d4',type:'text',color:'#111111',pts:[pts[0]],text:'hello',w:31},{id:'d5',type:'hline',color:'#111111',pts:[pts[0]]},{id:'d6',type:'measure',color:'#111111',pts}];
 const now=C.normalizeItems(old);assert.equal(now.length,6);
 old.forEach((o,i)=>{assert.equal(now[i].id,o.id);assert.equal(now[i].type,o.type);assert.equal(now[i].color,o.color);assert.deepEqual(now[i].pts,o.pts);assert.equal(now[i].locked,false);});
 assert.equal(now[0].style.width,1.6);assert.equal(now[0].style.dash,'solid');assert.equal(now[0].style.opacity,1);assert.equal(now[0].text,'');
 assert.deepEqual(C.fibLevels(now[1]).map(l=>l.v),[0,.236,.382,.5,.618,.786,1]);assert.ok(C.fibLevels(now[1]).every(l=>l.color==='#1f4e8c'));assert.equal(now[1].style.width,1);assert.ok(now[1].style.fill);
 assert.ok(Math.abs(now[1].style.fillOpacity*.7-.07)<1e-12&&Math.abs(now[1].style.fillOpacity*1.2-.12)<1e-12);
 assert.equal(now[2].style.fillOpacity,.14);assert.equal(now[2].style.fillColor,'');assert.equal(now[3].text,'hello');assert.equal(now[3].style.textSize,12);assert.equal(now[3].style.fillOpacity,.75);
 assert.deepEqual(C.normalizeItems(JSON.parse(JSON.stringify(now))),now,'saving and loading again changes nothing');
});
test('A12 corrupt or hostile storage: never throws, everything that comes out is valid',()=>{
 const junk=[null,undefined,0,1e308,-1,NaN,Infinity,'','x'.repeat(5000),'<img src=x onerror=alert(1)>','red;}body{}','#12345g','url(javascript:1)',[],{},[[]],{t:1},true,'constructor','__proto__','toString',{toString:null},time(3),'#ABCDEF',.5,12];
 const pick=()=>junk[Math.floor(rnd()*junk.length)],types=['trend','ray','hline','vline','rect','fib','measure','text'];
 const mkPt=()=>rnd()<.7?{t:time(2),d:between(-3,3),p:between(1,9)}:{t:pick(),d:pick(),p:pick()};
 const mk=()=>({id:pick(),type:rnd()<.8?types[Math.floor(rnd()*8)]:pick(),color:pick(),text:pick(),locked:pick(),pts:rnd()<.8?[mkPt(),mkPt()]:pick(),
  style:rnd()<.8?{width:pick(),dash:pick(),opacity:pick(),fill:pick(),fillColor:pick(),fillOpacity:pick(),textSize:pick(),textColor:pick(),textH:pick(),textV:pick(),showValue:pick(),levels:rnd()<.6?[{v:pick(),on:pick(),color:pick(),text:pick()},pick()]:pick()}:pick(),name:pick(),tool:rnd()<.8?types[Math.floor(rnd()*8)]:pick(),def:pick()});
 const color=c=>assert.match(c,/^#[0-9a-f]{6}$/),good=(d,type)=>{
  color(d.color);const s=d.style;
  for(const k of ['textColor','fillColor'])if(s[k])color(s[k]);
  if('width' in s)assert.ok(s.width>=.5&&s.width<=10);if('dash' in s)assert.ok(C.DASHES.includes(s.dash));if('opacity' in s)assert.ok(s.opacity>=0&&s.opacity<=1);if('fillOpacity' in s)assert.ok(s.fillOpacity>=0&&s.fillOpacity<=1);if('textSize' in s)assert.ok(s.textSize>=8&&s.textSize<=48);
  if(type==='fib'){assert.ok(s.levels.length<=C.LIMITS.levels);for(const l of s.levels){assert.ok(Math.abs(l.v)<=100);if(l.color)color(l.color);assert.ok(typeof l.text==='string'&&[...l.text].length<=C.LIMITS.levelText);}}
 };
 let kept=0;
 for(let k=0;k<4000;k++){
  const raw=rnd()<.05?pick():Array.from({length:3},mk),list=C.normalizeItems(raw),ids=new Set(list.map(d=>d.id));assert.equal(ids.size,list.length);
  for(const d of list){kept++;assert.ok(C.POINTS.has(d.type));assert.equal(d.pts.length,C.POINTS.get(d.type));for(const p of d.pts)assert.ok(typeof p.t==='string'&&Number.isFinite(p.d)&&Number.isFinite(p.p));assert.match(d.id,/^[\w-]{1,64}$/);assert.ok([...d.text].length<=C.LIMITS.text);good(d,d.type);if(d.type==='fib')C.fibLevels(d).forEach(l=>assert.ok(Number.isFinite(l.price)));}
  const st=C.normalizePresets({presets:raw});for(const p of st.presets){assert.ok(p.name&&[...p.name].length<=C.LIMITS.name);good(p,p.tool);}
  C.normalizePresets(pick());C.normalizePrefs(pick());const pf=C.normalizePrefs({magnet:pick(),last:{fib:mk(),trend:pick()}});assert.equal(typeof pf.magnet,'boolean');if(pf.last.fib)good(pf.last.fib,'fib');
 }
 assert.ok(kept>1000);
 for(const s of ['','{','null','[1,2','"x"',undefined,null])assert.deepEqual(C.parse(s,C.normalizeItems),[]);
 assert.equal(C.normalizeItems(Array.from({length:5000},(_,i)=>({id:'d'+i,type:'hline',color:'#111111',pts:[pts[0]]}))).length,C.LIMITS.items);
 assert.equal(C.normalizeItems([{id:'a',type:'trend',pts:[pts[0]]}]).length,0,'a line needs two points');
 const same=C.normalizeItems([1,2,3].map(()=>({id:'same',type:'hline',pts:[pts[0]]})));assert.equal(new Set(same.map(d=>d.id)).size,3);
 assert.deepEqual(C.normalizeItems([1,2,3].map(()=>({id:'same',type:'hline',pts:[pts[0]]}))),same,'both panes derive the same ids');
});
test('A9 colour, width, style, separate border and background',()=>{
 const l=C.normalizeLook('rect',{color:'#AB12cd',style:{width:3,dash:'dotted',opacity:.4,fillColor:'#00ff00',fillOpacity:.6}});
 assert.equal(C.normalizeLook('rect',{style:{opacity:0}}).style.opacity,0,'0 % is 0 % (review P2-3)');
 assert.deepEqual([l.color,l.style.width,l.style.dash,l.style.opacity,l.style.fillColor,l.style.fillOpacity],['#ab12cd',3,'dotted',.4,'#00ff00',.6]);
});
test('A10 Fibonacci levels: on/off, own colour, value, text, labels; exact ends',()=>{
 const f=C.normalizeItem({id:'f',type:'fib',color:'#111111',pts:[{t:time(1),d:0,p:3021.17},{t:time(9),d:0,p:2987.33}],style:{levels:[{v:1.414,on:true,color:'#ff0000',text:'ext'},{v:1,on:true},{v:0,on:true},{v:.5,on:false}]}},'f');
 const lv=C.fibLevels(f);assert.deepEqual(lv.map(l=>l.v),[0,1,1.414]);assert.equal(lv[0].price,2987.33);assert.equal(lv[1].price,3021.17);assert.equal(lv[2].color,'#ff0000');assert.equal(lv[1].color,'#111111');
 const fmt=v=>v.toFixed(1);assert.equal(C.fibLabel(lv[2],{showValue:true,showPrice:true},fmt),'ext 1.414 (3035.2)');assert.equal(C.fibLabel(lv[2],{showValue:false,showPrice:true},fmt),'ext 3035.2');assert.equal(C.fibLabel(lv[0],{showValue:true,showPrice:false},fmt),'0');assert.equal(C.fibLabel(lv[0],{showValue:false,showPrice:false},fmt),'');
});
test('A11/A13 history is per drawing: undo/redo are exact inverses and keep what another pane saved',()=>{
 const mk=(id,p)=>C.normalizeItem({id,type:'hline',color:'#111111',pts:[{t:time(1),d:0,p}]},id);
 for(let k=0;k<400;k++){
  const a=Array.from({length:6},(_,i)=>mk('d'+i,i)),b=a.filter(()=>rnd()<.7).map(d=>rnd()<.4?{...d,color:'#c0392b'}:d);if(rnd()<.5)b.push(mk('n',9));
  const ch=C.diff(a,b);assert.deepEqual(C.applyChanges(a,ch,'after'),b);assert.deepEqual(C.applyChanges(b,ch,'before'),a);
 }
 const start=[mk('a',1)],mine=[mk('a',1),mk('b',2)],other=[mk('a',1),mk('c',3)],ch=C.diff(start,mine);
 const merged=C.applyChanges(other,ch,'after');assert.deepEqual(merged.map(d=>d.id).sort(),['a','b','c']);
 assert.deepEqual(C.applyChanges(merged,ch,'before').map(d=>d.id),['a','c'],'undo removes only my drawing');
 const edit=C.diff(start,[{...start[0],color:'#c0392b'}]);assert.deepEqual(C.applyChanges([],edit,'after'),[],'an edit never brings back a drawing deleted elsewhere');
});
test('A12 colliding ids never loop (review P1-1), for drawings and presets',()=>{
 const x='x'.repeat(50)+'_1',h=id=>({id,type:'hline',color:'#111111',pts:[pts[0]]});
 const lists=[[h(x),h(x)],[h(x),h(x),h(x),h('x'.repeat(50)+'_2'),h(x)],[h('x1'),h('<bad>')],[h('a_1'),h('a'),h('a')],Array.from({length:40},()=>h(x))];
 // In a child process with a timeout: an endless loop must fail this test, not hang it.
 const run=require('node:child_process').spawnSync(process.execPath,['-e',`const C=require(${JSON.stringify(require.resolve('../static/drawing_core.js'))});console.log(JSON.stringify(${JSON.stringify(lists)}.map(l=>C.normalizeItems(l).map(d=>d.id))))`],{timeout:8000,encoding:'utf8'});
 assert.equal(run.error,undefined,'normalizeItems does not finish');
 JSON.parse(run.stdout).forEach((ids,i)=>{assert.equal(ids.length,lists[i].length);assert.equal(new Set(ids).size,ids.length);ids.forEach(id=>assert.match(id,/^[\w-]{1,64}$/));assert.equal(ids[0],lists[i][0].id);});
 const st=C.normalizePresets({presets:[{id:'p1_1',tool:'trend',name:'a'},{id:'?',tool:'trend',name:'b'},{id:'p1_1',tool:'trend',name:'c'}]});assert.equal(new Set(st.presets.map(p=>p.id)).size,3,'preset ids are unique');
});
test('A11/A13 undo and saving touch only the fields that were changed (review P2-1)',()=>{
 const line=C.normalizeItem({id:'a',type:'trend',color:'#111111',pts,style:{width:2}},'a'),edit=(d,o,style)=>({...d,...o,style:{...d.style,...style}});
 const mine=C.diff([line],[edit(line,{color:'#c0392b'},{width:5})]);
 const other=edit(line,{color:'#c0392b',pts:[pts[1],pts[0]],locked:true},{width:5,dash:'dotted'});   // moved, locked and dashed in the other pane
 assert.deepEqual(C.applyChanges([other],mine,'before')[0],edit(line,{pts:[pts[1],pts[0]],locked:true},{dash:'dotted'}));
 assert.deepEqual(C.applyChanges([edit(line,{pts:[pts[1],pts[0]]},{dash:'dotted'})],mine,'after')[0],edit(other,{locked:false}));
});
const fib=()=>C.normalizeItem({id:'f',type:'fib',color:'#111111',pts,style:{}},'f');
const copy=v=>JSON.parse(JSON.stringify(v)),changed=(d,fn)=>{const c=copy(d);fn(c.style.levels,c);return c;};
const at=(d,v)=>d.style.levels.find(l=>l.v===v);
test('A10/A13 Fibonacci level edits, undo and redo work per level and field (review 3-1)',()=>{
 const f=fib(),mine=changed(f,l=>{l[2].text='mine';}),ch=C.diff([f],[mine]);
 const both=changed(mine,l=>{l[4].color='#c0392b';l[2].on=false;});                    // the other pane: another level, and another field of the same level
 const undone=C.applyChanges([both],ch,'before')[0];
 assert.deepEqual([undone.style.levels[2].text,undone.style.levels[2].on,undone.style.levels[4].color],['',false,'#c0392b']);
 assert.equal(C.applyChanges([undone],ch,'after')[0].style.levels[2].text,'mine');
 // removed by me, meanwhile recoloured neighbours; undo puts it back at its place and keeps the colours
 const less=changed(f,l=>l.splice(3,1)),cut=C.diff([f],[less]),later=changed(less,l=>{l[3].color='#c0392b';l.push({id:'theirs',v:3.5,on:true,color:'',text:''});});
 const back=C.applyChanges([later],cut,'before')[0].style.levels;
 assert.deepEqual(back.map(l=>l.v),[...f.style.levels.map(l=>l.v),3.5]);assert.equal(back[4].color,'#c0392b');assert.deepEqual(back[3],f.style.levels[3]);
 // added by me; the other pane added one too; undo removes only mine
 const more=changed(f,l=>l.push({id:'mine',v:1.414,on:true,color:'',text:''})),add=C.diff([f],[more]);
 const two=C.applyChanges([changed(f,l=>l.push({id:'theirs',v:1.414,on:true,color:'',text:'t'}))],add,'after')[0];
 assert.equal(two.style.levels.filter(l=>l.v===1.414).length,2);
 assert.deepEqual(C.applyChanges([two],add,'before')[0].style.levels.filter(l=>l.v===1.414).map(l=>l.text),['t']);
 // an edit of a level that was deleted elsewhere does not bring it back; the values of two levels may be equal
 assert.equal(C.applyChanges([changed(f,l=>l.splice(2,1))],ch,'after')[0].style.levels.length,f.style.levels.length-1);
 const full=changed(f,l=>{while(l.length<C.LIMITS.levels)l.push({id:'o'+l.length,v:5,on:true,color:'',text:''});});
 assert.equal(C.applyChanges([full],add,'after')[0].style.levels.length,C.LIMITS.levels,'never more than the limit');
});
test('A10/A13 random level edits in two panes: do / undo are exact alone and leave the other pane alone together',()=>{
 const pick=l=>l[Math.floor(rnd()*l.length)];let n=0;
 for(let k=0;k<1500;k++){
  const f=fib(),half=f.style.levels.map(l=>l.id),edit=(ids,tag)=>d=>changed(d,l=>{for(let j=0;j<4;j++){const r=rnd(),id=pick(ids),i=l.findIndex(x=>x.id===id);
   if(r<.15)l.splice(Math.floor(rnd()*l.length),0,{id:tag+n++,v:between(-5,5),on:true,color:'',text:tag});else if(i<0)continue;else if(r<.3)l.splice(i,1);else if(r<.5)l[i].text=tag+j;else if(r<.7)l[i].on=!l[i].on;else if(r<.85)l[i].v=between(-5,5);else l[i].color='#c0392b';}});
  const a=edit(half.slice(0,5),'a')(f),chA=C.diff([f],[a]);
  assert.deepEqual(C.applyChanges([f],chA,'after')[0],a);assert.deepEqual(C.applyChanges([a],chA,'before')[0],f);
  const ab=edit(half.slice(5),'b')(a),chB=C.diff([a],[ab]),only=C.applyChanges([f],chB,'after')[0];   // B's work without A's
  const by=d=>Object.fromEntries(d.style.levels.map(l=>[l.id,l]));
  assert.deepEqual(by(C.applyChanges([ab],chA,'before')[0]),by(only),'undo of A leaves exactly B');
 }
});
test('A10 level ids: old drawings get the same ones in both panes, looks compare without them',()=>{
 const old={id:'f',type:'fib',color:'#111111',pts,style:{levels:[{v:0,on:true},{v:0,on:true},{v:1,on:false,color:'#ff0000',text:'x'}]}};
 const a=C.normalizeItem(old,'f'),ids=a.style.levels.map(l=>l.id);
 assert.equal(new Set(ids).size,3);assert.ok(ids.every(i=>/^[\w-]{1,64}$/.test(i)));assert.deepEqual(C.normalizeItem(old,'f'),a);assert.deepEqual(C.normalizeItem(copy(a),'f'),a);
 const hostile=C.normalizeItem({...old,style:{levels:[{id:'<b>',v:1},{id:'a',v:1},{id:'a',v:2},{id:7,v:3}]}},'f').style.levels.map(l=>l.id);
 assert.equal(new Set(hostile).size,4);assert.ok(hostile.every(i=>/^[\w-]{1,64}$/.test(i)));
 const b=changed(a,l=>l.forEach((x,i)=>{x.id='z'+i;}));assert.ok(C.sameLook(a,b));assert.ok(!C.sameLook(a,changed(b,l=>{l[0].text='y';})));
});
test('A11/A13 undo and redo leave a field alone that the other pane changed since',()=>{
 const f=C.normalizeItem({id:'a',type:'trend',color:'#111111',text:'old',pts,style:{width:2,textSize:12}},'a');
 const mine={...copy(f),color:'#c0392b',text:'mine',style:{...f.style,width:5,textSize:20}},ch=C.diff([f],[mine]);
 const now={...copy(mine),text:'theirs',pts:[pts[1],pts[0]],style:{...mine.style,width:7}},u=C.applyChanges([now],ch,'before',true)[0];
 assert.deepEqual([u.color,u.text,u.style.width,u.style.textSize,u.pts],['#111111','theirs',7,12,[pts[1],pts[0]]]);
 const r=C.applyChanges([u],ch,'after',true)[0];assert.deepEqual([r.color,r.text,r.style.width,r.style.textSize],['#c0392b','theirs',7,20]);
 const g=fib(),lv=changed(g,l=>{l[1].text='mine';l[1].color='#c0392b';}),d2=C.diff([g],[lv]);
 const v=C.applyChanges([changed(lv,l=>{l[1].text='theirs';})],d2,'before',true)[0].style.levels[1];assert.deepEqual([v.text,v.color],['theirs','']);
 assert.equal(C.applyChanges([now],ch,'after')[0].text,'mine','a new edit still wins');
});
test('A6 Shift + magnet on the free axis has the same enter / leave radius (review P2-2)',()=>{
 const q=chart({bars:8}),i=q.current,edge=q.geo.xAt(i)+q.geo.step*.4,anchor={t:time(i-3),d:0,p:q.candles[i-3].high},y=q.geo.yAt(anchor.p);
 const go=(x,prev)=>point(q,{x,y,anchor,shift:true,prev});
 assert.equal(go(edge+15,null).snap,null,'15 px: not entered');
 const on=go(edge+10,null);assert.equal(on.pt.t,time(i));assert.equal(on.pt.d,0);
 const held=go(edge+15,on.snap);assert.equal(held.pt.d,0,'15 px: still held');assert.equal(held.pt.t,time(i));assert.equal(held.pt.p,anchor.p);
 assert.equal(go(edge+19,held.snap).snap,null,'19 px: released');
 for(const bars of [8,40,200]){const z=chart({bars});let prev=null;const a={t:time(240),d:0,p:3000};
  for(let k=0;k<2000;k++){const x=between(z.geo.left,z.geo.left+z.geo.innerW+30),r=point(z,{x,y:z.geo.yAt(3000),anchor:a,shift:true,axis:'h',prev}),r2=point(z,{x,y:z.geo.yAt(3000),anchor:a,shift:true,axis:'h',prev:r.snap});
   if(r.axis==='h')assert.deepEqual(r2.pt,r.pt,'a resting pointer keeps its candle');prev=r.snap;}}
});
test('A8 presets: save, overwrite, rename, delete, one default per tool',()=>{
 let s=C.normalizePresets(null);const red={color:'#ff0000',style:{width:3}},blue={color:'#0000ff',style:{width:1}};
 let r=C.savePreset(s,'trend','  Main\u0000 ',red,'p1');assert.equal(r.id,'p1');s=r.store;assert.equal(s.presets[0].name,'Main');
 // Feedback 6 B04: a taken name is a conflict; replacing is an explicit second step that keeps the id (more in tests/test_fb6_core.js).
 assert.equal(C.savePreset(s,'trend','Main',blue,'p2').error,'exists');r=C.savePreset(s,'trend','Main',blue,'p2',{replace:s.presets[0]});assert.equal(r.id,'p1','a confirmed replacement keeps the id');s=r.store;assert.equal(s.presets.length,1);assert.equal(s.presets[0].color,'#0000ff');
 s=C.savePreset(s,'trend','Other',red,'p3').store;s=C.savePreset(s,'rect','Main',red,'p4').store;assert.equal(s.presets.length,3);
 assert.equal(C.renamePreset(s,'p3','Main').error,'exists');s=C.renamePreset(s,'p3','Second').store;assert.ok(s.presets.some(p=>p.name==='Second'));
 s=C.setDefaultPreset(s,'p1',true).store;s=C.setDefaultPreset(s,'p4',true).store;s=C.setDefaultPreset(s,'p3',true).store;
 assert.equal(C.defaultPreset(s,'trend').id,'p3');assert.equal(C.defaultPreset(s,'rect').id,'p4');assert.equal(s.presets.filter(p=>p.def).length,2);
 assert.deepEqual(C.normalizePresets(JSON.parse(JSON.stringify(s))),s);
 s=C.deletePreset(s,'p3').store;assert.equal(C.defaultPreset(s,'trend'),null);assert.equal(C.savePreset(s,'trend',' ',red,'x').error,'name');
 for(let i=0;s.presets.length<C.LIMITS.presets;i++)s=C.savePreset(s,'ray','r'+i,red,'r'+i).store;assert.equal(C.savePreset(s,'ray','more',red,'z').error,'full');
});
test('A11 the floating toolbar never covers the drawing it belongs to',()=>{
 const area={left:69,right:969,top:37,bottom:597},w=330,h=34;
 for(let k=0;k<5000;k++){
  const x=[between(0,1100),between(0,1100)].sort((a,b)=>a-b),y=[between(0,640),between(0,640)].sort((a,b)=>a-b),box={x1:x[0],x2:x[1],y1:y[0],y2:y[1]},p=C.barPosition(box,w,h,area,{x:69,y:2});
  if(p.y===2)continue;
  assert.ok(p.x>=area.left&&p.x+w<=area.right&&p.y>=area.top&&p.y+h<=area.bottom);
  const c={x1:Math.max(box.x1,69),x2:Math.min(box.x2,969),y1:Math.max(box.y1,37),y2:Math.min(box.y2,597)};
  if(c.x1<=c.x2&&c.y1<=c.y2)assert.ok(p.x>=c.x2+8||p.x+w<=c.x1-8||p.y>=c.y2+8||p.y+h<=c.y1-8,JSON.stringify([box,p]));
 }
});
console.log(`test_fb4_drawing_core PASS (${n} groups)`);
