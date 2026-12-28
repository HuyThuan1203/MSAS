/* Feedback 5 F4b: static/sessions.js compute(). Hand-written expectations per rule, every-cursor prefix test, and a random differential test
 * against a naive brute force that shares no code with the implementation (Intl for New York, plain loops). */
'use strict';
const assert=require('node:assert/strict'),path=require('node:path');
const S=require(path.join(__dirname,'../static/sessions.js'));
const MIN=60000,HOUR=60*MIN,DAY=24*HOUR,at=s=>Date.parse(s);
const iso=ms=>new Date(ms).toISOString().slice(0,16);
/** Flat candles High 101 / Low 99 from..to (UTC), except the given ones: {'2026-12-16T01:30':[high,low]}. skip(ms) = no candle. */
function feed(from,to,step,special={},skip=()=>false){
 const d={open:[],close:[],candles:[]},put=Object.fromEntries(Object.entries(special).map(([k,v])=>[at(k+'Z'),v]));
 for(let ms=at(from+'Z');ms<at(to+'Z');ms+=step*MIN){if(skip(ms))continue;const [high,low]=put[ms]||[101,99];delete put[ms];d.open.push(ms);d.close.push(ms+step*MIN);d.candles.push({high,low});}
 assert.deepEqual(Object.keys(put),[],'a special candle that is not in the data');
 return d;
}
const cut=(d,until)=>{const n=d.close.filter(c=>c<=until).length;return {open:d.open.slice(0,n),close:d.close.slice(0,n),candles:d.candles.slice(0,n)};};
/** Levels as text: "asia high 105 made>end state". */
const show=(d,l)=>`${l.session} ${l.side} ${l.level} ${iso(d.open[l.from])}>${l.to===null?'-':iso(d.open[l.to])} ${l.state}`;
const run=(d,until,o)=>S.compute(d,at(until+'Z'),o).map(l=>show(d,l));
const only=(list,s)=>list.filter(x=>x.startsWith(s+' '));

/* ---- winter, EST = UTC-5. Tue 15 Dec 2026 evening: Asia 01:00-05:00Z, London 07:00-10:00Z, NY AM 14:30-16:00Z, NY PM 18:30-21:00Z ---- */
const day=feed('2026-12-15T22:00','2026-12-17T12:00',15,{
 '2026-12-16T00:45':[200,1],                         // before Asia: not part of it
 '2026-12-16T01:30':[105,99],'2026-12-16T02:30':[105,99],          // equal highs: the earliest
 '2026-12-16T04:45':[101,95],                        // the last candle of Asia
 '2026-12-16T05:00':[104,96],                        // first candle after it: no touch
 '2026-12-16T07:00':[104.5,97],'2026-12-16T09:45':[104,97],        // London: first candle; equal low later
 '2026-12-16T10:00':[104.5,98],                      // exactly at the London high, right after the session: mitigated by a touch
 '2026-12-16T12:00':[105,99],                        // touches the Asia high exactly
 '2026-12-16T14:30':[104,98],'2026-12-16T15:45':[103,96.5],        // NY AM; its low also takes the London low (96.5 <= 97)
 '2026-12-16T18:30':[103,98],'2026-12-16T20:45':[103,94],          // NY PM; the last candle makes the low and takes Asia's and NY AM's low
});
assert.deepEqual(run(day,'2026-12-16T21:00'),[
 'asia high 105 2026-12-16T01:30>2026-12-16T12:00 mitigated','asia low 95 2026-12-16T04:45>2026-12-16T20:45 mitigated',
 'london high 104.5 2026-12-16T07:00>2026-12-16T10:00 mitigated','london low 97 2026-12-16T07:00>2026-12-16T15:45 mitigated',
 'nyam high 104 2026-12-16T14:30>- open','nyam low 96.5 2026-12-16T15:45>2026-12-16T20:45 mitigated',
 'nypm high 103 2026-12-16T18:30>- open','nypm low 94 2026-12-16T20:45>- open']);
// The candle that touches is only known when it has closed.
assert.deepEqual(only(run(day,'2026-12-16T12:00'),'asia')[0],'asia high 105 2026-12-16T01:30>- open');
assert.deepEqual(only(run(day,'2026-12-16T12:15'),'asia')[0],'asia high 105 2026-12-16T01:30>2026-12-16T12:00 mitigated');
// A running session: level so far, never mitigated; it starts with its first CLOSED candle.
assert.deepEqual(run(day,'2026-12-16T01:00'),[]);
assert.deepEqual(run(day,'2026-12-16T01:15'),['asia high 101 2026-12-16T01:00>- running','asia low 99 2026-12-16T01:00>- running']);
assert.deepEqual(run(day,'2026-12-16T02:45'),['asia high 105 2026-12-16T01:30>- running','asia low 99 2026-12-16T01:00>- running']);
assert.deepEqual(run(day,'2026-12-16T04:45')[1],'asia low 99 2026-12-16T01:00>- running');
assert.deepEqual(run(day,'2026-12-16T05:00')[1],'asia low 95 2026-12-16T04:45>- open','Asia ends at New York midnight');

/* stop at the next same session */
{const o={stop:true},a=run(day,'2026-12-17T01:15',o);
 assert.ok(a.includes('asia high 105 2026-12-16T01:30>2026-12-16T12:00 mitigated'),'mitigated before the next one');
 assert.ok(a.includes('nyam high 104 2026-12-16T14:30>- open'));
 const b=feed('2026-12-15T22:00','2026-12-18T12:00',15,{'2026-12-16T01:30':[105,95],'2026-12-17T01:00':[105,99],'2026-12-17T06:00':[101,95]});
 assert.deepEqual(only(run(b,'2026-12-17T07:00',o),'asia').slice(0,2),['asia high 105 2026-12-16T01:30>2026-12-17T01:00 mitigated','asia low 95 2026-12-16T01:30>2026-12-17T01:00 stopped'],
  'a touch by the first candle of the next session is a mitigation; the other line stops there, before its touch');
 assert.deepEqual(only(run(b,'2026-12-17T01:00',o),'asia')[1],'asia low 95 2026-12-16T01:30>- open','the next session has no closed candle yet');
 assert.deepEqual(only(run(b,'2026-12-17T07:00'),'asia')[1],'asia low 95 2026-12-16T01:30>2026-12-17T06:00 mitigated','default: it goes on');}

/* which sessions are shown: start within days x 24 h before the cursor close */
{const w=feed('2026-12-01T00:00','2026-12-12T00:00',30);
 const names=(until,days)=>{const l=S.compute(w,at(until+'Z'),{days});assert.equal(l.length%2,0);return l.filter(x=>x.side==='high').map(x=>x.session[0]+x.session.at(-1)+iso(x.start).slice(5,13));};
 assert.deepEqual(names('2026-12-10T01:00',2),['aa12-08T01','ln12-08T07','nm12-08T14','nm12-08T18','aa12-09T01','ln12-09T07','nm12-09T14','nm12-09T18'],'exactly 48 h before still counts; the one starting now does not');
 assert.deepEqual(names('2026-12-10T01:30',2),['ln12-08T07','nm12-08T14','nm12-08T18','aa12-09T01','ln12-09T07','nm12-09T14','nm12-09T18','aa12-10T01']);
 for(let u=at('2026-12-07T00:00Z');u<at('2026-12-11T00:00Z');u+=30*MIN)for(let days=1;days<=5;days++)assert.ok(S.compute(w,u,{days}).length<=days*8);
 assert.equal(names('2026-12-08T12:00',5).length,20);}

/* data that begins inside a session; exactly at its start; holes */
{const d=feed('2026-12-16T01:15','2026-12-16T12:00',15);assert.deepEqual(only(run(d,'2026-12-16T12:00'),'asia'),[]);assert.equal(only(run(d,'2026-12-16T12:00'),'london').length,2);
 assert.equal(only(run(feed('2026-12-16T01:00','2026-12-16T12:00',15),'2026-12-16T12:00'),'asia').length,2);
 const h=feed('2026-12-15T22:00','2026-12-16T12:00',15,{'2026-12-16T03:00':[103,99]},ms=>ms<at('2026-12-16T03:00Z')&&ms>=at('2026-12-15T23:00Z'));
 assert.deepEqual(only(run(h,'2026-12-16T12:00'),'asia'),['asia high 103 2026-12-16T03:00>- open','asia low 99 2026-12-16T03:00>2026-12-16T05:00 mitigated'],'a hole: from the candles that exist');
 const none=feed('2026-12-15T22:00','2026-12-16T12:00',15,{},ms=>ms>=at('2026-12-16T01:00Z')&&ms<at('2026-12-16T05:00Z'));
 assert.deepEqual(only(run(none,'2026-12-16T12:00'),'asia'),[],'no candle, no line');}
/* a weekend: Friday's PM session, then nothing before Sunday 18:00 New York */
{const w=feed('2026-12-11T00:00','2026-12-14T12:00',15,{'2026-12-11T19:00':[110,90],'2026-12-14T00:00':[110,95]},ms=>ms>=at('2026-12-11T22:00Z')&&ms<at('2026-12-13T23:00Z'));
 assert.deepEqual(run(w,'2026-12-13T23:15'),[],'48 h are hours, not trading hours: Friday 18:30Z is 52 h ago');
 assert.deepEqual(run(w,'2026-12-13T23:15',{days:3}).slice(-2),['nypm high 110 2026-12-11T19:00>- open','nypm low 90 2026-12-11T19:00>- open']);
 assert.deepEqual(only(run(w,'2026-12-14T01:15',{days:3}),'nypm'),['nypm high 110 2026-12-11T19:00>2026-12-14T00:00 mitigated','nypm low 90 2026-12-11T19:00>- open']);
 assert.equal(only(run(w,'2026-12-14T01:15',{days:3}),'asia').filter(x=>x.includes('running')).length,2);
 assert.ok(!run(w,'2026-12-14T06:00',{days:5}).some(x=>/12-1[23]T/.test(x.split(' ')[3].split('>')[0])),'no session without candles');}

/* daylight saving. Sunday 8 March 2026: 02:00 does not exist, London runs 03:00-05:00 EDT = 07:00-09:00Z (crypto trades on Sundays) */
{const d=feed('2026-03-07T00:00','2026-03-10T00:00',30,{'2026-03-08T06:30':[150,50],'2026-03-08T07:00':[106,99],'2026-03-08T08:30':[101,94],'2026-03-08T09:00':[105,95]});
 assert.deepEqual(only(run(d,'2026-03-08T12:00'),'london').slice(-2),['london high 106 2026-03-08T07:00>- open','london low 94 2026-03-08T08:30>- open']);
 const l=S.compute(d,at('2026-03-09T20:00Z'),{days:5}).filter(x=>x.side==='high').map(x=>x.session+' '+iso(x.start).slice(5)+' '+(x.end-x.start)/HOUR);
 assert.deepEqual(l.slice(-7),['london 03-08T07:00 2','nyam 03-08T13:30 1.5','nypm 03-08T17:30 2.5','asia 03-09T00:00 4','london 03-09T06:00 3','nyam 03-09T13:30 1.5','nypm 03-09T17:30 2.5']);}
/* Sunday 1 November 2026: 01:00-02:00 twice. Asia ends at midnight EDT (04:00Z), London starts 02:00 EST = 07:00Z */
{const d=feed('2026-10-30T00:00','2026-11-03T00:00',30,{'2026-11-01T06:30':[150,50],'2026-11-01T07:00':[103,97]});
 const l=S.compute(d,at('2026-11-02T06:00Z'),{days:2}).filter(x=>x.side==='high').map(x=>x.session+' '+iso(x.start).slice(5)+' '+(x.end-x.start)/HOUR);
 assert.deepEqual(l,['london 10-31T06:00 3','nyam 10-31T13:30 1.5','nypm 10-31T17:30 2.5','asia 11-01T00:00 4','london 11-01T07:00 3','nyam 11-01T14:30 1.5','nypm 11-01T18:30 2.5','asia 11-02T01:00 4']);
 assert.deepEqual(only(run(d,'2026-11-01T10:00'),'london').slice(-2),['london high 103 2026-11-01T07:00>- open','london low 97 2026-11-01T07:00>- open'],'the repeated hour is not London');}

/* a candle that crosses a boundary belongs to no session (rule open >= start and close <= end) */
{const d=feed('2026-12-16T00:00','2026-12-17T00:00',60,{'2026-12-16T15:00':[107,93],'2026-12-16T14:00':[120,80]});
 assert.deepEqual(only(run(d,'2026-12-17T00:00'),'nyam'),['nyam high 107 2026-12-16T15:00>- open','nyam low 93 2026-12-16T15:00>- open']);}
assert.deepEqual([1,5,10,15,30].map(m=>S.exact(m*MIN,{open:[0]})),[true,true,true,true,true]);
assert.deepEqual([20,45,60,240].map(m=>S.exact(m*MIN,{open:[0]})),[false,false,false,false],'M20, H1 ... cannot show 09:30');
assert.equal(S.exact(15*MIN,{open:[7*MIN]}),false,'candles off the grid');assert.equal(S.exact(15*MIN,{open:[]}),false);assert.equal(S.exact(0,{open:[0]}),false);
assert.deepEqual(S.compute({open:[],close:[],candles:[]},0),[]);

/* companion + own candles */
{const a=feed('2026-12-15T00:00','2026-12-16T12:00',15),b=feed('2026-12-16T10:00','2026-12-16T12:20',1,{'2026-12-16T12:07':[140,99]}),u=at('2026-12-16T12:10Z');
 const j=S.join(a,b,u);assert.deepEqual([iso(j.open[0]),j.close.filter(c=>c<=at('2026-12-16T12:00Z')).length],['2026-12-15T00:00',144]);
 assert.equal(iso(j.open[144]),'2026-12-16T12:00');for(let i=1;i<j.open.length;i++)assert.equal(j.open[i],j.close[i-1]);
 assert.equal(S.join(a,feed('2026-12-16T12:01','2026-12-16T12:20',1),u),null,'a hole between the two');
 assert.equal(S.join(a,feed('2026-12-16T12:00','2026-12-16T12:20',1),u).open.length,a.open.length+20,'no hole');
 const past=S.join(a,b,at('2026-12-16T11:07Z'));assert.equal(iso(past.open.find((o,i)=>past.close[i]-o===MIN)),'2026-12-16T11:00','companion candles after the cursor are not used');}
for(const u of ['2026-12-16T11:07Z','2026-12-17T00:00Z']){const e=S.blockEnd(at(u));assert.ok(e>=at(u)&&e-at(u)<3*DAY&&e%(3*DAY)===0);}

/* settings (Feedback 6 took the names off the lines: a stored `labels` is ignored, tests/test_fb6_core.js C04) */
assert.deepEqual(S.defaults(),{days:2,stop:false,asia:{on:true,color:'#df6b92'},london:{on:true,color:'#55b9d1'},nyam:{on:true,color:'#762326'},nypm:{on:true,color:'#3861f6'}});
for(const bad of ['',null,'{','7','[]','{"days":6,"labels":1,"stop":"x","asia":{"on":1,"color":"red"},"london":5}'])assert.deepEqual(S.parse(bad),S.defaults());
assert.deepEqual(S.parse('{"days":5,"stop":true,"asia":{"on":false,"color":"#ABCDEF"}}'),{...S.defaults(),days:5,stop:true,asia:{on:false,color:'#abcdef'}});

/* ---- brute force ---- */
const f=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hourCycle:'h23',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}),known=new Map();
function ny(ms){let v=known.get(ms);if(!v){const p=Object.fromEntries(f.formatToParts(ms).map(x=>[x.type,x.value]));known.set(ms,v={day:p.year+p.month+p.day,min:+p.hour*60+ +p.minute});}return v;}
const RULE=[['asia',20*60,24*60],['london',2*60,5*60],['nyam',9*60+30,11*60],['nypm',13*60+30,16*60]];
function brute(d,until,{days,stop}){
 const bars=d.candles.map((c,i)=>({...c,i,o:d.open[i],c:d.close[i]})).filter(b=>b.c<=until),found=[];
 // every quarter hour of the past is looked at with Intl: which session is running, and since when
 let last=null;
 for(let q=Math.floor(until/(15*MIN))*15*MIN-(days+1)*DAY;q<until;q+=15*MIN){
  const w=ny(q),r=RULE.find(r=>w.min>=r[1]&&w.min<r[2]);
  if(!r){last=null;continue;}
  if(last&&last.id===r[0])last.end=q+15*MIN;else found.push(last={id:r[0],start:q,end:q+15*MIN,seen:q>Math.floor(until/(15*MIN))*15*MIN-(days+1)*DAY});
 }
 const out=[];
 for(const s of found){
  if(!s.seen||s.start<until-days*DAY||!d.open.length||d.open[0]>s.start)continue;
  let end=s.end;while(ny(end).min>=RULE.find(r=>r[0]===s.id)[1]&&ny(end).min<RULE.find(r=>r[0]===s.id)[2])end+=15*MIN;     // the whole session, also when it is running
  s.bars=bars.filter(b=>b.o>=s.start&&b.c<=end);if(!s.bars.length)continue;
  s.full=end;out.push(s);
 }
 const lines=[];
 for(const s of out)for(const side of ['high','low']){
  const level=(side==='high'?Math.max:Math.min)(...s.bars.map(b=>b[side])),from=s.bars.find(b=>b[side]===level);
  let state='open',to=null;
  if(until<s.full)state='running';else{const hit=bars.find(b=>b.o>=s.full&&(side==='high'?b.high>=level:b.low<=level));if(hit){to=hit.i;state='mitigated';}}
  if(stop){const n=out.find(x=>x.id===s.id&&x.start>s.start);if(n&&(to===null||n.bars[0].i<to)){to=n.bars[0].i;state='stopped';}}
  lines.push({session:s.id,side,level,start:s.start,end:s.full,from:from.i,to,state});
 }
 return lines;
}
let seed=20261227;const rnd=()=>(seed=(seed*1103515245+12345)%2147483648)/2147483648;
let cases=0,lines=0,cursors=0;const states={};
const starts=['2026-03-06T00:00','2026-10-30T00:00','2026-12-14T13:00','2027-03-12T09:15','2026-07-01T04:45'];
for(let k=0;k<240;k++){
 const step=[5,15,30][k%3],from=at(starts[k%starts.length]+'Z')+Math.floor(rnd()*48)*30*MIN,d={open:[],close:[],candles:[]};let p=100;
 for(let ms=from;ms<from+5.5*DAY;ms+=step*MIN){
  if(k%4===1&&ny(ms).min>=1020&&ny(ms).min<1080)continue;                  // the daily break of a futures market
  if(rnd()<(k%4===2?.2:.01))continue;                                      // holes
  p+=Math.round((rnd()-.5)*4);d.open.push(ms);d.close.push(ms+step*MIN);d.candles.push({high:p+Math.floor(rnd()*3),low:p-Math.floor(rnd()*3)});     // whole prices: many ties and exact touches
 }
 const o={days:1+k%5,stop:k%2===1};
 for(let j=0;j<12;j++){
  const until=d.close[Math.floor(rnd()*d.close.length)]+(j%4===3?7*MIN:0),got=S.compute(d,until,o);
  assert.deepEqual(got,brute(d,until,o),`case ${k} ${starts[k%starts.length]} M${step} ${JSON.stringify(o)} at ${iso(until)}`);
  assert.deepEqual(S.compute(cut(d,until),until,o),got,'no look-ahead');
  cases++;lines+=got.length;for(const l of got)states[l.state]=(states[l.state]||0)+1;
 }
}
assert.ok(states.running>200&&states.open>200&&states.mitigated>200&&states.stopped>200,JSON.stringify(states));
/* every cursor, forwards then backwards, equals the data cut at that cursor */
for(const d of [day,feed('2026-03-06T00:00','2026-03-10T00:00',30,{'2026-03-08T07:00':[106,99],'2026-03-09T03:00':[107,94]})])for(const stop of [false,true]){
 const seen=d.close.map(u=>JSON.stringify(S.compute(cut(d,u),u,{days:3,stop})));
 for(let i=d.close.length-1;i>=0;i--,cursors++)assert.equal(JSON.stringify(S.compute(d,d.close[i],{days:3,stop})),seen[i]);
}
/* M1, M5, M15 and M30 of the same market give the same prices, and the same candles of the coarser series */
{const m1=feed('2026-03-06T00:00','2026-03-10T00:00',1);let p=1000;for(const c of m1.candles){p+=(rnd()-.5)*2;c.high=p+rnd();c.low=p-rnd();}
 const up=m=>{const d={open:[],close:[],candles:[]};for(let i=0;i<m1.open.length;i+=m){d.open.push(m1.open[i]);d.close.push(m1.open[i]+m*MIN);const g=m1.candles.slice(i,i+m);d.candles.push({high:Math.max(...g.map(c=>c.high)),low:Math.min(...g.map(c=>c.low))});}return d;};
 const want=m=>{const d=m===1?m1:up(m);return S.compute(d,at('2026-03-09T21:00Z'),{days:4}).map(l=>[l.session,l.side,l.level,l.start,l.state,Math.floor(d.open[l.from]/(30*MIN)),l.to===null?null:Math.floor(d.open[l.to]/(30*MIN))]);};
 const one=want(1);assert.ok(one.length>=24);for(const m of [5,15,30])assert.deepEqual(want(m),one,'M'+m);}
console.log(`PASS sessions: hand-written rules, DST, gaps; ${cases} random cursors (${lines} lines ${JSON.stringify(states)}) equal the brute force; ${cursors} prefix cursors; M1=M5=M15=M30`);
