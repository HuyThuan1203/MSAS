'use strict';
/* Feedback 4 B5-B9: the pure part of static/layout.js: stored state, message validation, clock comparison, range planning without look-ahead. */
const assert=require('node:assert/strict');
const C=require('../static/layout.js'),R=require('../static/resample.js');
const MIN=60000,T0=Date.UTC(2025,0,6);
// ---- stored layout (B9): round trip, and corrupt or hostile text never throws or gets through
const good={layout:'2h',ratio:37.5,sync:{symbol:true,interval:false,crosshair:true,range:true},pane1:{id:'btcusd-sample',tf:'M15'},pane2:{id:'live:binance:BTCUSDT',tf:'H4'}};
assert.deepEqual(C.parseState(C.serialize(good)),good);
const none={layout:'1',ratio:50,sync:{symbol:false,interval:false,crosshair:false,range:false},pane1:null,pane2:null};
for(const raw of [null,undefined,'','{','[]','7','null','"x"','{"layout":"3","ratio":"50","sync":[true],"pane2":"x"}','{"sync":{"symbol":"true"},"pane1":{"id":"<img>"},"pane2":{"id":"live:evil"}}'])assert.deepEqual(C.parseState(raw),none,String(raw));
assert.deepEqual([5,95,NaN,Infinity,'50',33.333].map(C.clampRatio),[20,80,50,50,50,33.3]);
// ---- messages
const M=(type,x={})=>C.parseMessage({msas:'pane',v:1,type,...x}),clock={base:'x',known:true};
for(const bad of [null,1,'hello',[],{},{type:'hello'},{msas:'pane',type:'hello'},{msas:'pane',v:2,type:'hello'},{msas:'pane',v:1,type:'constructor'},{msas:'pane',v:1,type:'__proto__'},{msas:'pane',v:1,type:'eval'}])assert.equal(C.parseMessage(bad),null);
assert.deepEqual(M('hello',{x:1}),{type:'hello'},'unknown fields are dropped');
assert.deepEqual(M('open',{id:null,tf:'H4',from:'M15'}),{type:'open',id:null,tf:'H4',from:'M15'});
for(const x of [{id:null,tf:null},{id:'a b',tf:null},{id:'../../x',tf:null},{id:'live:Bin:x',tf:'H4'},{id:null,tf:'H4;'},{}])assert.equal(M('open',x),null,JSON.stringify(x));
assert.equal(M('push',{key:'symbol'}).key,'symbol');assert.equal(M('push',{key:'x'}),null);
assert.deepEqual(M('cross',{t:null}),{type:'cross',t:null});assert.equal(M('cross',{t:'5',...clock}),null);assert.equal(M('cross',{t:5}),null);
const V={from:1,to:2,cursor:3,slots:40,step:1,ahead:0,live:false,...clock};
assert.deepEqual(M('range',{view:V}).view,V);assert.deepEqual(M('range',{view:null}),{type:'range',view:null});
for(const k of [{to:Infinity},{from:9},{slots:0},{slots:1e9},{step:-1},{cursor:NaN},{known:'yes'},{base:'<x>'}])assert.equal(M('range',{view:{...V,...k}}),null,JSON.stringify(k));
{const c=M('config',{sync:{range:true,evil:1},lang:'xx',layers:{fvg:true,'a b':true,raw:'1'},struct:{minPct:'1',maxPct:2}});
 assert.deepEqual(c,{type:'config',sync:{symbol:false,interval:false,crosshair:false,range:true},lang:'en',series:'',layers:{fvg:true},struct:null});}
assert.deepEqual(M('list',{data:null}),{type:'list',data:null});assert.deepEqual(M('list',{data:[{a:1}]}).data,[{a:1}]);
for(const data of [[null],[{},7],'x',{},Array(201).fill({})])assert.equal(M('list',{data}),null,'one bad entry refuses the whole list');
assert.equal(M('range',{view:{...V,ahead:3}}).view.ahead,3);for(const ahead of [-1,1.5,1e9,'2'])assert.equal(M('range',{view:{...V,ahead}}),null);
// ---- the offline page takes a list of imports as a whole or not at all
{const vm=require('node:vm'),win={MSAS_BUNDLED_DATASETS:[]};win.window=win.globalThis=win;
 vm.runInNewContext(require('node:fs').readFileSync(require('node:path').join(__dirname,'../scripts/offline_adapter.js'),'utf8'),Object.assign(win,{TextDecoder,Uint8Array,URL,console}));
 const api=win.MSASOfflineAPI,ds=(id,x={})=>({dataset:{id,name:id},meta:{timeframe:'M15'},candles:[{time:'2025-01-01 00:00:00',open:1,high:2,low:0,close:1,volume:null,index:0,...x}]});
 const ids=()=>Array.from(api.imported(),p=>p.dataset.id);
 api.adopt([ds('local-a'),ds('local-b')]);assert.deepEqual(ids(),['local-a','local-b']);
 for(const bad of [[{}],[ds('local-c'),{}],[ds('evil')],[ds('local-c',{high:'9'})],[ds('local-c',{high:.5})],[ds('local-c',{index:3})],[ds('local-c',{volume:-1})],[ds('local-c'),ds('local-c')],[{...ds('local-c'),candles:[]}],null,7]){
  api.adopt(bad);assert.deepEqual(ids(),['local-a','local-b'],'a bad list must change nothing: '+JSON.stringify(bad));}
 api.adopt([ds('local-b')]);assert.deepEqual(ids(),['local-b']);api.adopt([]);assert.deepEqual(ids(),[]);}
// ---- clocks: different or unknown zones are never aligned as if equal
assert.equal(C.clocks({base:'a',known:true},{base:'b',known:true}),'absolute');assert.equal(C.clocks({base:'a',known:false},{base:'a',known:false}),'same');
assert.equal(C.clocks({base:'a',known:false},{base:'b',known:false}),'clock');assert.equal(C.clocks({base:'a',known:true},{base:'b',known:false}),null);
// ---- range: same span, right edge aligned, never a look-ahead
const series=(start,n,m,skip=()=>false)=>{const c=[];for(let i=0;i<n;i++)if(!skip(i))c.push({time:R.formatTime(start+i*m*MIN,0)});return {t:R.times(c,m*MIN),step:m*MIN};};
const viewOf=(s,cursor,right,slots)=>{const first=Math.max(0,right-slots+1),end=first+slots-1,last=Math.min(cursor,end);return {from:s.t.open[first],to:s.t.close[last]+(end-last)*s.step,cursor:s.t.close[cursor],slots,step:s.step};};
const m15=series(T0,4000,15),h1=series(T0,1000,60),h4=series(T0,250,240);
{const p=C.planRange(viewOf(h4,99,99,40),m15.t,m15.step);assert.deepEqual(p,{cursor:1599,right:1599,count:640,limited:false},'40 x H4 = 640 x M15');}
{const p=C.planRange(viewOf(m15,1599,1599,40),h4.t,h4.step);assert.deepEqual(p,{cursor:99,right:99,count:8,limited:true},'40 x M15 is less than the smallest window: right edge kept, limited');}
{const p=C.planRange(viewOf(h4,240,240,200),m15.t,m15.step);assert.equal(p.count,1000);assert.equal(p.limited,true);assert.equal(p.right,3855);}
{const p=C.planRange(viewOf(m15,1600,1600,40),h1.t,h1.step);assert.equal(h1.t.close[p.cursor],m15.t.close[1599],'16:15 shows the H1 candle that closed at 16:00, not the running one');}
{const p=C.planRange(viewOf(m15,1599,800,64),h1.t,h1.step);assert.equal(p.cursor,399);assert.equal(h1.t.close[p.right],m15.t.close[799]);assert(p.count===16||p.count===17);assert.equal(p.limited,false);}
{const p=C.planRange(viewOf(m15,15,15,40),h1.t,h1.step);assert.deepEqual(p,{cursor:3,right:9,count:10,limited:false},'early replay keeps the same scale: 6 empty H1 slots');}
{const p=C.planRange(viewOf(m15,1599,1615,64),h1.t,h1.step);assert.deepEqual(p,{cursor:399,right:403,count:16,limited:false},'empty future space (4 h) right of the newest candle');}
assert.deepEqual(C.planRange(viewOf(m15,2,2,40),h1.t,h1.step),{none:true},'nothing had closed yet');
{const later=series(T0+100*86400000,50,60);assert.deepEqual(C.planRange(viewOf(m15,50,50,40),later.t,later.step),{none:true});}
{const old=series(T0-50*3600000,50,60),p=C.planRange(viewOf(m15,99,99,40),old.t,old.step);assert.equal(p.cursor,49);assert.equal(p.limited,true);}
{const wk=series(T0,400,60,i=>i>=100&&i<148),p=C.planRange(viewOf(h1,200,200,120),wk.t,wk.step);assert.equal(wk.t.open[p.right-p.count+1],h1.t.open[81],'a session gap does not shift the left edge');}
// ---- the empty time right of the newest candle skips the weekend this series is known to close on (Friday 21:00 to Sunday 22:00)
{const DAY=86400000,shut=i=>{const w=(i%WK+WK)%WK;return w>=4*DAY+21*3600000&&w<6*DAY+22*3600000;},WK=7*DAY,mon=Date.UTC(2025,0,6);
 const make=m=>{const c=[];for(let x=mon;x<mon+18*DAY+18*3600000;x+=m*MIN)if(!shut(x-mon))c.push({time:R.formatTime(x,0)});return {c,t:R.times(c,m*MIN),step:m*MIN};};
 const a=make(15),b=make(60),n=a.c.length-1,v={from:a.t.open[n-39],to:mon+21*DAY,cursor:a.t.close[n],slots:60,step:15*MIN};
 const p=C.planRange(v,b.t,b.step,b.c);assert.equal(p.cursor,b.c.length-1);assert.equal(p.right-p.cursor,5,'3 hours of Friday and 2 of the new week, not 54 hours');
 assert.equal(C.planRange({...v,to:mon+18*DAY+21*3600000},b.t,b.step,b.c).right-p.cursor,3,'the Friday close itself');}
let checked=0,seed=5;const rnd=n=>{seed=(seed*1664525+1013904223)>>>0;return seed%n;};
const all=[m15,h1,h4,series(T0+7*MIN,3000,5),series(T0+86400000,900,30,i=>i%97<20)];
for(let k=0;k<20000;k++){
 const a=all[rnd(5)],b=all[rnd(5)],cur=rnd(a.t.open.length),v=viewOf(a,cur,Math.max(0,cur-rnd(60)+(k%3?0:80)),k%3?8+rnd(193):100+rnd(101)),p=C.planRange(v,b.t,b.step);
 if(p.none){assert(b.t.close[0]>v.cursor);continue;}
 assert(b.t.close[p.cursor]<=v.cursor,'look-ahead');assert(p.cursor===b.t.close.length-1||b.t.close[p.cursor+1]>v.cursor,'not the last closed candle');
 assert(v.to>v.cursor||p.right<=p.cursor);assert(p.count>=C.MIN_BARS&&p.count<=C.MAX_BARS);checked++;
}
assert(checked>10000);
// ---- crosshair: the candle whose interval contains the instant, not beyond the cursor, nothing inside a gap
assert.equal(C.candleAt(h4.t,m15.t.open[37],200),2);assert.equal(C.candleAt(m15.t,h4.t.open[2],3999),32);assert.equal(C.candleAt(h4.t,m15.t.open[37],1),-1);
{const g=series(T0,100,60,i=>i>=10&&i<20);assert.equal(C.candleAt(g.t,T0+12*3600000,80),-1);assert.equal(C.candleAt(g.t,T0-1,80),-1);assert.equal(C.candleAt(g.t,T0+20*3600000,80),10);}
console.log(`PASS layout protocol: ${checked} random views planned without look-ahead`);
