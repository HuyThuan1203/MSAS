/* Feedback 6, pure rules: where the words of Fibonacci levels stand (E), templates (B), and the timeframes that show sessions (C).
 * Expectations are written by hand; nothing here is read back from the code under test. */
'use strict';
const assert=require('node:assert/strict'),path=require('node:path');
const C=require(path.join(__dirname,'../static/drawing_core.js')),S=require(path.join(__dirname,'../static/sessions.js'));
let n=0;const test=(name,fn)=>{try{fn();n++;}catch(e){console.error('FAIL '+name);throw e;}};
const MIN=60000,copy=v=>JSON.parse(JSON.stringify(v));

/* ---- C: sessions on known intervals of 30 minutes or less ---- */
test('C02 timeframes',()=>{
 for(const m of [1,3,5,15,30])assert.equal(S.shows(m*MIN,false),true,'M'+m);
 for(const m of [31,45,60,120,240,1440])assert.equal(S.shows(m*MIN,false),false,'M'+m);
 for(const bad of [0,-MIN,NaN,Infinity,null,undefined,'60000'])assert.equal(S.shows(bad,false),false,String(bad));
 assert.equal(S.shows(MIN,true),false,'daily dates');
});
test('C04 an old configuration with names keeps everything else',()=>{
 const old={v:1,days:4,labels:true,stop:true,asia:{on:false,color:'#123456'}},now=S.normalize(old);
 assert.equal('labels' in now,false);assert.deepEqual([now.days,now.stop,now.asia],[4,true,{on:false,color:'#123456'}]);
 assert.equal('labels' in S.defaults(),false);assert.equal(JSON.stringify(S.parse('{"labels":true}')).includes('labels'),false);
});

/* ---- E: Fibonacci words ---- */
const CH=6,SIZE=10,LINE=2,fmt=v=>v.toFixed(2),P={L:0,R:800,T:0,B:400};
const levels=vs=>vs.map((v,i)=>({id:'l'+i,v,on:true,color:'',text:''}));
function fib(style={},vs=[0,.236,.382,.5,.618,.786,1],pts=[{t:'a',d:0,p:200},{t:'b',d:0,p:100}]){
 return {type:'fib',pts,...C.normalizeLook('fib',{color:'#1f4e8c',style:{levels:levels(vs),...style}})};
}
const lay=(d,q={})=>C.fibLayout(d,{...P,x1:200,x2:600,yAt:p=>380-(p-90)*3,width:t=>[...t].length*CH,size:SIZE,line:LINE,fmt,...q});
const box=r=>({x1:r.x,x2:r.x+r.w,y1:r.y-SIZE*.8,y2:r.y+SIZE*.2});
const inside=(r,q=P)=>{const b=box(r);return b.x1>=q.L&&b.x2<=q.R&&b.y1>=q.T-1e-9&&b.y2<=q.B+1e-9;};
const hits=(a,b)=>{const m=box(a),k=box(b);return m.x1<k.x2-.01&&k.x1<m.x2-.01&&m.y1<k.y2-.6&&k.y1<m.y2-.6;};
const words=(d,t='TP',count=true)=>{d.style.levels.forEach((l,i)=>{l.text=count?t+i:t;});return d;};

test('E01 every level has the one width of the look',()=>{
 for(const w of [1,2]){const d=fib({width:w});assert.equal(d.style.width,w);for(const l of C.fibLevels(d))assert.deepEqual(Object.keys(l).filter(k=>/width/i.test(k)),[]);}
});
test('E03 defaults keep the old place: one row, left, above its line',()=>{
 const d=words(fib()),r=lay(d);assert.deepEqual([d.style.fibLabelH,d.style.fibLabelV,d.style.fibTextH,d.style.fibTextV],['left','top','left','top']);
 assert.equal(r.length,7);const half=r.find(x=>x.v===.5);assert.equal(half.text,'TP3 0.5 (150.00)');assert.equal(half.x,203);assert.ok(half.y<200&&half.y>190,'above y=200');
});
const SIDE=['left','center','right'],HIGH=['top','middle','bottom'];
test('E04 9 x 9 places, value and price on and off',()=>{
 let seen=0;
 for(const lh of SIDE)for(const lv of HIGH)for(const th of SIDE)for(const tv of HIGH)for(const [showValue,showPrice] of [[true,true],[true,false],[false,true],[false,false]]){
  const d=words(fib({fibLabelH:lh,fibLabelV:lv,fibTextH:th,fibTextV:tv,showValue,showPrice}),'Zone',false),rows=lay(d),one=lh===th&&lv===tv,tag=[lh,lv,th,tv,showValue,showPrice].join();
  const prices=C.fibLevels(d).map(l=>l.price);assert.ok(prices.every((p,i)=>Math.abs(p-[100,123.6,138.2,150,161.8,178.6,200][i])<1e-9),'the prices never move');
  for(const v of [0,.236,.382,.5,.618,.786,1]){
   const own=rows.filter(r=>r.v===v),price=(100+100*v).toFixed(2),value=String(v),all=own.map(r=>r.text).join('|'),want=[showValue?value:'',showPrice?(showValue?`(${price})`:price):''].filter(Boolean).join(' ');
   assert.equal(all.split('Zone').length-1,1,tag+' '+v+': the text once, '+all);
   if(want)assert.equal(all.split(want).length-1,1,tag+' '+v+': the value once, '+all);
   if(!showPrice)assert.ok(!all.includes('.00')&&!all.includes(price),tag+' '+all);
   if(!showValue&&!showPrice)assert.match(all,/^Zone$/);
   assert.equal(own.length,one||!want?1:2,tag);
   const y=380-(100+100*v-90)*3;
   for(const r of own){
    const [h,w]=r.part==='value'?[lh,lv]:[th,tv],b=box(r);assert.ok(inside(r),tag);
    if(w==='top')assert.ok(b.y2<=y+.01,tag);else if(w==='bottom')assert.ok(b.y1>=y-.01,tag);else assert.ok(b.y1<y&&b.y2>y,tag);
    if(one||lv!==tv){if(h==='left')assert.equal(r.x,203);else if(h==='right')assert.ok(Math.abs(r.x+r.w-597)<.01);else assert.ok(Math.abs(r.x+r.w/2-400)<.01);}
   }
  }
  for(let i=0;i<rows.length;i++)for(let k=i+1;k<rows.length;k++)assert.ok(!hits(rows[i],rows[k]),tag+': '+rows[i].text+' on '+rows[k].text);
  seen++;
 }
 assert.equal(seen,324);
});
test('E05 swapped anchors, negative and large levels, 24 levels, narrow, at the right edge, long texts',()=>{
 const up=fib({},[-.5,0,.5,1,1.618],[{t:'a',d:0,p:100},{t:'b',d:0,p:200}]);assert.deepEqual(C.fibLevels(up).map(l=>+l.price.toFixed(3)),[250,200,150,100,38.2]);
 assert.equal(C.fibLevels(fib({},levels([...Array(30).keys()]).map(l=>l.v))).length,24,'the limit of the list stays');
 for(const q of [{x1:300,x2:312},{x1:780,x2:1500},{x1:-900,x2:20},{x1:-500,x2:1500}])for(const lh of SIDE)for(const th of SIDE){
  const d=fib({fibLabelH:lh,fibTextH:th},[...Array(24).keys()].map(i=>i/23));d.style.levels.forEach(l=>{l.text='Một dòng chữ rất dài cho mức này đó';});
  const rows=lay(d,q);assert.ok(rows.length>0);
  for(const r of rows)assert.ok(inside(r),JSON.stringify([q,r]));
  for(let i=0;i<rows.length;i++)for(let k=i+1;k<rows.length;k++)assert.ok(!hits(rows[i],rows[k]));
  assert.ok([0,1].every(v=>rows.some(r=>r.v===v)),'the two ends are named first');
 }
 const tight=lay(words(fib({}),'Chữ của mức số '),{L:0,R:130,x1:10,x2:100});assert.match(tight.find(r=>r.v===1).text,/^Chữ.*… 1 \(200\.00\)$/,'the text is cut, never the value');
 assert.deepEqual(lay(fib(),{x1:900,x2:1000}),[]);
 assert.equal(C.fibLabel({...C.fibLevels(words(fib(),'Chữ của mức số '))[3]},fib().style,fmt),'Chữ của mức số 3 0.5 (150.00)','the hover title has all of it');
});
test('E06 the four places survive storage and the free text of the drawing keeps its own',()=>{
 const st={fibLabelH:'right',fibLabelV:'bottom',fibTextH:'center',fibTextV:'middle',textH:'right',textV:'bottom'},d=C.normalizeItem({id:'x',...fib(st),text:'note'},'x'),again=C.normalizeItems(copy([d]))[0];
 for(const k of Object.keys(st))assert.equal(again.style[k],st[k],k);
 const bad=C.normalizeLook('fib',{style:{fibLabelH:'<b>',fibTextV:7}}).style;assert.deepEqual([bad.fibLabelH,bad.fibTextV],['left','top']);
 const v1=C.normalizeItem({id:'o',type:'fib',pts:fib().pts,color:'#111111'},'o');assert.equal(v1.style.fibTextH,'left');assert.equal(v1.style.levels.length,10);
 assert.equal('fibLabelH' in C.normalizeLook('rect',{}).style,false);
});

/* ---- B: templates ---- */
const red={color:'#ff0000',style:{width:3}},blue={color:'#0000ff',style:{width:1}},empty=C.normalizePresets(null);
const put=(s,tool,name,look,id,o)=>{const r=C.savePreset(s,tool,name,look,id,o);assert.equal(r.error,undefined,name);return r.store;};
test('B03 names: empty, blank, accents, 40 and 41 characters, 100 and 101 templates',()=>{
 for(const bad of ['','   ','\n\t',null,7])assert.equal(C.savePreset(empty,'trend',bad,red,'a').error,'name');
 const forty='Kẻ đường xu hướng '.repeat(3).slice(0,40);assert.equal([...forty].length,40);
 const x=forty.slice(0,39)+'ộ';assert.equal(put(empty,'trend',x,red,'a').presets[0].name,x);
 assert.equal(put(empty,'trend','ệ'.repeat(40).normalize('NFD'),red,'a').presets[0].name,'ệ'.repeat(40),'one form of the same 40 letters');
 const long=C.savePreset(empty,'trend',x+'!',red,'a');assert.equal(long.error,'long');assert.equal(long.store,empty,'nothing written, nothing cut');
 assert.equal(put(empty,'trend','😀'.repeat(40),red,'a').presets[0].name,'😀'.repeat(40));
 let s=empty;for(let i=0;i<100;i++)s=put(s,'ray','r'+i,red,'r'+i);
 const more=C.savePreset(s,'ray','r100',red,'z');assert.equal(more.error,'full');assert.equal(more.store.presets.length,100);assert.deepEqual(more.store,s);
});
test('B04 create, conflict and confirmed replacement are three things',()=>{
 let s=put(empty,'trend','Đường chính',red,'p1');s=C.setDefaultPreset(s,'p1',true).store;
 for(const same of ['Đường chính',' Đường chính ','Đường chính'.normalize('NFD')]){const r=C.savePreset(s,'trend',same,blue,'p2');assert.equal(r.error,'exists');assert.equal(r.id,'p1');assert.deepEqual(r.store,s);}
 assert.equal(put(s,'rect','Đường chính',blue,'p3').presets.length,2,'another tool may use the name');
 const seen=s.presets[0],r=C.savePreset(s,'trend','Đường chính',blue,'p2',{replace:seen});
 assert.equal(r.id,'p1');assert.deepEqual([r.store.presets.length,r.store.presets[0].id,r.store.presets[0].def,r.store.presets[0].color],[1,'p1',true,'#0000ff']);
 assert.equal(C.savePreset(r.store,'trend','Đường chính',red,'p2',{replace:seen}).error,'changed','a template edited meanwhile is not replaced');
});
test('B05 one default per tool',()=>{
 let s=put(put(put(empty,'trend','a',red,'a'),'trend','b',red,'b'),'rect','c',red,'c');
 for(const id of ['a','c','b'])s=C.setDefaultPreset(s,id,true).store;assert.deepEqual(s.presets.filter(p=>p.def).map(p=>p.id),['b','c']);
 s=C.setDefaultPreset(s,'b',false).store;assert.equal(C.defaultPreset(s,'trend'),null);
 const two=C.normalizePresets({presets:copy(s.presets).map(p=>({...p,def:true}))});assert.equal(two.presets.filter(p=>p.tool==='trend'&&p.def).length,1);
});
test('B06 the text is kept only on request; never anchors',()=>{
 const look={...red,pts:[1],locked:true,text:'no'};
 const plain=put(empty,'rect','a',look,'a').presets[0];assert.deepEqual(Object.keys(plain).sort(),['color','def','id','name','style','tool']);
 const s=put(empty,'rect','a',look,'a',{text:'  Vùng cầu\nH4 '});assert.equal(s.presets[0].text,'Vùng cầu\nH4');assert.deepEqual(C.normalizePresets(copy(s)),s);
 assert.equal('text' in put(s,'rect','a',look,'z',{replace:s.presets[0]}).presets[0],false,'replaced without the text: no text');
 assert.equal('text' in put(empty,'measure','m',look,'a',{text:'x'}).presets[0],false);
});
test('B07 a save that waited never replaces and never vanishes',()=>{
 const s=put(empty,'trend','Main',red,'p1');
 const r=C.savePreset(s,'trend','Main',blue,'p2',{again:true});assert.deepEqual(r.store.presets.map(p=>[p.id,p.name,p.color]),[['p1','Main','#ff0000'],['p2','Main (2)','#0000ff']]);
 const r2=C.savePreset(r.store,'trend','Main',blue,'p3',{again:true,replace:{...s.presets[0],color:'#00ff00'}});assert.equal(r2.store.presets[2].name,'Main (3)');
 const l='x'.repeat(40);assert.equal(C.savePreset(put(empty,'trend',l,red,'a'),'trend',l,red,'b',{again:true}).store.presets[1].name,'x'.repeat(36)+' (2)');
});
test('B08 an action on a template another window changed or removed',()=>{
 const s=put(put(empty,'trend','a',red,'a'),'trend','b',red,'b'),seen=s.presets[0];
 const other=C.savePreset(s,'trend','a',blue,'x',{replace:seen}).store,gone=C.deletePreset(s,'a',seen).store;
 assert.equal(C.renamePreset(other,'a','n',seen).error,'changed');assert.equal(C.deletePreset(other,'a',seen).error,'changed');
 for(const r of [C.renamePreset(gone,'a','n',seen),C.deletePreset(gone,'a',seen),C.setDefaultPreset(gone,'a',true)]){assert.equal(r.error,'gone');assert.deepEqual(r.store,gone);}
 assert.equal(C.renamePreset(C.setDefaultPreset(s,'b',true).store,'a','n',seen).error,undefined,'another default is no change of this template');
 const def=C.setDefaultPreset(s,'a',true).store,back=C.restorePreset(C.deletePreset(def,'a').store,def.presets[0],0).store;assert.deepEqual(back,def,'undo of a deletion');
 let taken=put(C.deletePreset(def,'a').store,'trend','a',blue,'q');taken=C.setDefaultPreset(taken,'q',true).store;
 const p=C.restorePreset(taken,def.presets[0],0).store.presets[0];assert.deepEqual([p.id,p.name,p.def],['a','a (2)',false]);
});
test('B09 old and damaged stores',()=>{
 const raw={v:1,presets:[{id:'p1',tool:'fib',name:'<img src=x onerror=alert(1)>',def:true,color:'#123456',style:{levels:[{v:.5,on:true}]}},{tool:'laser',name:'x'},null,7,{tool:'rect',name:{}},{id:'p1',tool:'rect',name:'Vùng',color:'red',style:'no'},{tool:'rect',name:'Vùng'}]};
 const s=C.normalizePresets(raw);assert.deepEqual(s.presets.map(p=>[p.tool,p.name]),[['fib','<img src=x onerror=alert(1)>'],['rect','Vùng'],['rect','Vùng']],'two old ones of one name both stay');
 assert.equal(new Set(s.presets.map(p=>p.id)).size,3);assert.equal(s.presets[0].style.fibLabelH,'left');
 for(const bad of ['','{','[]','null','"x"','{"presets":{}}'])assert.deepEqual(C.parse(bad,C.normalizePresets),{v:1,presets:[]});
});
console.log(JSON.stringify({ok:true,tests:n}));
