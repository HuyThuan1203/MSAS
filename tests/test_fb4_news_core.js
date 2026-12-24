'use strict';
/* Feedback 4 lane C, pure client logic (C2, C4, C5, C6, C9) and the explanation catalogue (C3). */
const assert=require('assert');
const N=require('../static/news.js');
const C=require('../static/news_catalog.js');
let n=0;
function test(name,fn){fn();n++;console.log('ok - '+name);}
const at=s=>Date.parse(s);
const ev=(iso,id=iso)=>({id,title:id,at:at(iso)});
// A chart window: slot i spans xAt(i) +- step/2, exactly like studio.js.
function geo({first=0,count=40,step=20,left=42,innerW=count*step}={}){return {first,count,step,left,innerW,xAt:i=>left+(i-first+.5)*step};}
const stamp=ms=>new Date(ms).toISOString().slice(0,19).replace('T',' ')+'+00:00';
function series(start,seconds,count,skip=[]){const out=[];for(let i=0,t=at(start);out.length<count;i++,t+=seconds*1000)if(!skip.includes(i))out.push({time:stamp(t)});return out;}
const info=(candles,seconds,extra={})=>({candles,current:candles.length-1,live:false,meta:{timezone:'UTC',interval_seconds:seconds},...extra});
const xs=(events,g,i,now=0)=>N.place(events,g,i,now).map(p=>+p.x.toFixed(4));

test('C6 the offset in the text wins, else the dataset zone, else nothing',()=>{
 assert.strictEqual(N.toEpochMs('2026-12-23 08:30:00-05:00',null),at('2026-12-23T13:30:00Z'));
 assert.strictEqual(N.toEpochMs('2026-12-23T13:30:00Z','UTC+07:00'),at('2026-12-23T13:30:00Z'));
 assert.strictEqual(N.toEpochMs('2026-12-23 20:30:00','UTC+07:00'),at('2026-12-23T13:30:00Z'));
 assert.strictEqual(N.toEpochMs('2026-12-23 13:30','UTC'),at('2026-12-23T13:30:00Z'));
 assert.strictEqual(N.toEpochMs('2026-12-23 13:30:00.500','UTC+00:00'),at('2026-12-23T13:30:00.500Z'));
 assert.strictEqual(N.toEpochMs('2026-12-23','UTC'),at('2026-12-23T00:00:00Z'));
});
test('C9 an unknown zone is refused, never guessed',()=>{
 for(const zone of [null,undefined,'','America/New_York','EST','UTC+25:00','local'])assert.strictEqual(N.toEpochMs('2026-12-23 13:30:00',zone),null,String(zone));
 assert.strictEqual(N.toEpochMs('yesterday','UTC'),null);
 const candles=[{time:'2026-12-23 13:00:00'},{time:'2026-12-23 14:00:00'}];
 assert.deepStrictEqual(N.place([ev('2026-12-23T13:30:00Z')],geo(),{candles,current:1,live:false,meta:{timezone:null,interval_seconds:3600}},0),[]);
});
test('C2 exact fraction inside the containing candle on M15, H1, H4 and D1',()=>{
 const event=[ev('2026-12-23T13:30:00Z')],g=geo();
 for(const [name,seconds,open,fraction] of [['M15',900,'2026-12-23T13:30:00Z',0],['H1',3600,'2026-12-23T13:00:00Z',.5],
     ['H4',14400,'2026-12-23T12:00:00Z',.375],['D1',86400,'2026-12-23T00:00:00Z',13.5/24]]){
  const candles=series(new Date(at(open)-5*seconds*1000).toISOString(),seconds,10);     // the containing candle is index 5
  assert.deepStrictEqual(xs(event,g,info(candles,seconds)),[+(g.xAt(5)-g.step/2+fraction*g.step).toFixed(4)],name);
 }
 const m15=series('2026-12-23T13:00:00Z',900,4);
 assert.deepStrictEqual(xs([ev('2026-12-23T13:36:00Z')],g,info(m15,900)),[g.xAt(2)-g.step/2+.4*g.step]);
});
test('C2 live candles use their own open_ms / close_ms (months differ in length)',()=>{
 const open=at('2026-02-01T00:00:00Z'),close=at('2026-03-01T00:00:00Z'),g=geo();
 const candles=[{time:stamp(open),open_ms:open,close_ms:close}];
 assert.deepStrictEqual(xs([ev('2026-02-15T00:00:00Z')],g,info(candles,0)),[g.left+.5*g.step]);
});
test('C2 a gap (weekend) puts the event on the boundary, never into a wrong candle',()=>{
 const g=geo(),candles=[{time:'2026-12-18 20:00:00+00:00'},{time:'2026-12-18 21:00:00+00:00'},{time:'2026-12-21 00:00:00+00:00'},{time:'2026-12-21 01:00:00+00:00'}];
 assert.deepStrictEqual(xs([ev('2026-12-19T12:00:00Z')],g,info(candles,3600)),[g.left+2*g.step]);
 // the same gap when it sits before the first visible candle: left edge of the plot
 assert.deepStrictEqual(xs([ev('2026-12-19T12:00:00Z')],geo({first:2}),info(candles,3600)),[g.left]);
 // and events older than the dataset are not drawn at all
 assert.deepStrictEqual(xs([ev('2026-12-01T12:00:00Z')],g,info(candles,3600)),[]);
});
test('C2/C5 replay shows nothing after the cursor candle close',()=>{
 const g=geo(),candles=series('2026-12-23T10:00:00Z',3600,10);
 const events=[ev('2026-12-23T12:59:00Z'),ev('2026-12-23T13:00:00Z'),ev('2026-12-23T18:30:00Z')];
 for(const live of [false,true])assert.deepStrictEqual(N.place(events,g,info(candles,3600,{current:2,live}),0).map(p=>p.ev.id),['2026-12-23T12:59:00Z']);
});
test('C5 upcoming events sit at their own future time right of the newest candle, on M15, H1, H4 and D1',()=>{
 for(const [name,seconds] of [['M15',900],['H1',3600],['H4',14400],['D1',86400]]){
  const candles=series('2026-12-01T00:00:00Z',seconds,10),newest=at('2026-12-01T00:00:00Z')+9*seconds*1000;
  const g=geo({count:16,innerW:320}),after=k=>ev(new Date(newest+k*seconds*1000).toISOString(),'k'+k);     // k intervals after the newest open
  const events=[after(1),after(2.375),after(6.5),after(8)];
  for(const live of [true,false]){
   const out=N.place(events,g,info(candles,seconds,{live}),newest+seconds*1000);
   assert.deepStrictEqual(out.map(p=>[p.ev.id,+p.x.toFixed(4)]),[1,2.375,6.5].map(k=>['k'+k,+(g.xAt(9)-g.step/2+k*g.step).toFixed(4)]),
     name+': own time, never pinned; 8 intervals ahead is outside the plot');
  }
  assert.strictEqual(N.futureSlots(after(2.375).at,candles,{timezone:'UTC',interval_seconds:seconds}),2,name);
  // panned past the newest candle into the empty future: the events stay at their times
  const panned=geo({first:12,count:16,innerW:320});
  assert.deepStrictEqual(N.place(events,panned,info(candles,seconds),0).map(p=>p.ev.id),['k6.5','k8'],name);
  // replay: the same events are hidden
  assert.deepStrictEqual(N.place(events,g,info(candles,seconds,{current:8,live:true}),0),[],name);
  assert.deepStrictEqual(N.place(events,panned,info(candles,seconds,{current:8}),0),[],name);
 }
 assert.strictEqual(N.futureSlots(0,[{time:'2026-12-01 00:00:00'}],{timezone:null,interval_seconds:60}),null);
});
test('C5b after a Friday the axis goes on with the next session when the series itself closes at weekends',()=>{
 // Two weeks of H1 candles, closed from Friday 22:00 to Sunday 23:00 UTC, the newest candle opens Friday 21:00.
 const candles=[];
 for(let t=at('2026-12-07T00:00:00Z');t<=at('2026-12-18T21:00:00Z');t+=3600000){const d=new Date(t),w=d.getUTCDay(),h=d.getUTCHours();if(!(w===6||w===5&&h>=22||w===0&&h<23))candles.push({time:stamp(t)});}
 const meta={timezone:'UTC',interval_seconds:3600},monday=at('2026-12-21T15:00:00Z');
 assert.strictEqual(N.futureSlots(monday,candles,meta),17);                       // Sunday 23:00 is slot 1
 const c=candles.length-1,g=geo({first:c-19,count:60});
 assert.deepStrictEqual(xs([ev('2026-12-21T15:30:00Z')],g,info(candles,3600)),[g.xAt(c+17)]);
 // the same place it will have once those candles exist
 const later=candles.slice();for(let t=at('2026-12-20T23:00:00Z');t<=monday;t+=3600000)later.push({time:stamp(t)});
 assert.deepStrictEqual(xs([ev('2026-12-21T15:30:00Z')],g,info(later,3600)),[g.xAt(c+17)]);
 // an event during the break sits on the boundary; the week after is closed again
 assert.deepStrictEqual(xs([ev('2026-12-19T12:00:00Z')],g,info(candles,3600)),[g.xAt(c+1)-g.step/2]);
 assert.strictEqual(N.futureSlots(at('2026-12-28T00:00:00Z'),candles,meta),121);    // 1 + 5 days less 1 h, then Sunday 23:00 and Monday 00:00
 // a market without a weekend break (crypto), and one never seen across a weekend: nothing is assumed
 assert.strictEqual(N.futureSlots(monday,series('2026-12-07T00:00:00Z',3600,11*24+22),meta),66);
 assert.strictEqual(N.futureSlots(monday,series('2026-12-18T10:00:00Z',3600,12),meta),66);
 // D1: Friday is followed by Monday
 const d1=['2026-12-10','2026-12-11','2026-12-14','2026-12-15','2026-12-16','2026-12-17','2026-12-18'].map(d=>({time:d+' 00:00:00+00:00'}));
 assert.strictEqual(N.futureSlots(monday,d1,{timezone:'UTC',interval_seconds:86400}),1);
});
test('C5b weekends: minute candles, clock changes and holidays; months follow the calendar',()=>{
 const session=(from,to,seconds,closed)=>{const out=[];for(let t=at(from);t<=at(to);t+=seconds*1000)if(!closed(new Date(t)))out.push({time:stamp(t)});return out;};
 // M1: the last weekend is about 7,000 candles back
 const m1=session('2026-12-07T00:00:00Z','2026-12-18T21:59:00Z',60,d=>d.getUTCDay()===6||d.getUTCDay()===5&&d.getUTCHours()>=22||d.getUTCDay()===0&&d.getUTCHours()<23);
 assert.strictEqual(N.futureSlots(at('2026-12-20T23:05:00Z'),m1,{timezone:'UTC',interval_seconds:60}),6);
 // New York hours: closed Friday 17:00 to Sunday 18:00; clocks go forward on 2026-03-08 (47 h break) and back on 2026-11-01 (50 h)
 const ny=(d,shift)=>{const w=new Date(d.getTime()-shift(d)*3600000),day=w.getUTCDay(),h=w.getUTCHours();return day===6||day===5&&h>=17||day===0&&h<18;};
 const spring=d=>d>=at('2026-03-08T07:00:00Z')?4:5,fall=d=>d>=at('2026-11-01T06:00:00Z')?5:4,h1={timezone:'UTC',interval_seconds:3600};
 const slot=(from,to,shift,event,open)=>assert.strictEqual(N.futureSlots(at(event),session(from,to,3600,d=>ny(d,shift)),h1),open,to+' -> '+event);
 slot('2026-02-16T00:00:00Z','2026-03-20T20:00:00Z',spring,'2026-03-23T13:30:00Z',16);     // two weekends after the change: Sunday 22:00 UTC is slot 1
 slot('2026-02-16T00:00:00Z','2026-03-13T20:00:00Z',spring,'2026-03-16T13:30:00Z',16);     // the first one after it
 slot('2026-10-05T00:00:00Z','2026-11-06T21:00:00Z',fall,'2026-11-09T14:30:00Z',16);
 // a Monday holiday made the latest break a day longer: the usual one counts
 const holiday=session('2026-11-23T00:00:00Z','2026-12-18T21:00:00Z',3600,d=>d.getUTCDay()===6||d.getUTCDay()===5&&d.getUTCHours()>=22||d.getUTCDay()===0&&d.getUTCHours()<23||d>=at('2026-12-13T00:00:00Z')&&d<at('2026-12-14T23:00:00Z'));
 assert.strictEqual(N.futureSlots(at('2026-12-21T15:00:00Z'),holiday,h1),17);
 // months
 const open=at('2026-01-01T00:00:00Z'),month=[{time:stamp(open),open_ms:open,close_ms:at('2026-02-01T00:00:00Z')}],g=geo();
 assert.deepStrictEqual(['2026-02-28T23:00:00Z','2026-03-01T00:00:00Z','2026-04-30T00:00:00Z'].map(d=>N.futureSlots(at(d),month,{})),[1,2,3]);
 assert.deepStrictEqual(xs([ev('2026-02-15T00:00:00Z')],g,info(month,0)),[g.left+1.5*g.step]);
});
test('C2 a daily candle with 25 hours holds the news of its last hour',()=>{
 const g=geo(),day=s=>at(s),candles=[{time:'2026-10-31 00:00:00-04:00'},{time:'2026-11-01 00:00:00-04:00',end_ms:day('2026-11-02T05:00:00Z')},{time:'2026-11-02 00:00:00-05:00'}];
 assert.deepStrictEqual(xs([ev('2026-11-02T04:30:00Z')],g,{candles,current:2,live:false,meta:{timezone:null,interval_seconds:86400}}),[+(g.xAt(1)-g.step/2+24.5/25*g.step).toFixed(4)]);
});
test('C4 same moment and near neighbours collapse; farther ones do not',()=>{
 const p=(x,id)=>({x,ev:{id},upcoming:false});
 const out=N.group([p(100,'b'),p(100,'a'),p(121,'c'),p(123,'d'),p(300,'e')],N.GROUP_PX);
 assert.deepStrictEqual(out.map(g=>[g.x,g.events.map(e=>e.id).join('')]),[[100,'bac'],[123,'d'],[300,'e']]);
});
test('C5b countdown is for data that ends about now, not for old imports or unknown zones',()=>{
 const c=[{time:'2026-12-23 12:00:00'}],m={timezone:'UTC',interval_seconds:3600},now=at('2026-12-23T13:30:00Z');
 assert.strictEqual(N.recent(c,m,now),true);
 assert.strictEqual(N.recent(c,m,now+3*3600000),false);
 assert.strictEqual(N.recent(c,m,at('2026-12-23T11:00:00Z')),false);
 assert.strictEqual(N.recent(c,{interval_seconds:3600},now),false);
 assert.strictEqual(N.recent([],m,now),false);
});
test('network data is validated before it can reach the DOM',()=>{
 const good={id:'a1',title:'CPI m/m',at:'2026-12-23T13:30:00Z',country:'USD',impact:'High',forecast:'0.2%',previous:{}};
 const out=N.clean([good,{...good,id:'"><img>'},{...good,title:5},{...good,at:'2026-12-23 13:30'},{...good,impact:'Low'},{...good,country:'EUR'},null]);
 assert.deepStrictEqual(out,[{id:'a1',title:'CPI m/m',at:at('2026-12-23T13:30:00Z'),forecast:'0.2%',previous:''}]);
 assert.deepStrictEqual(N.clean('x'),[]);
});
test('C3 catalogue: every red-folder title has its own EN and VI text, unknown titles say so',()=>{
 const titles={'Non-Farm Employment Change':'nfp','ADP Non-Farm Employment Change':'nfp-adp','Unemployment Rate':'unemployment-rate',
  'Average Hourly Earnings m/m':'earnings','Unemployment Claims':'claims','JOLTS Job Openings':'jolts','Employment Cost Index q/q':'employment-cost',
  'CPI m/m':'cpi','CPI y/y':'cpi','Core CPI m/m':'core-cpi','PPI m/m':'ppi','Core PPI m/m':'ppi','Core PCE Price Index m/m':'core-pce',
  'Advance GDP q/q':'gdp-advance','Prelim GDP q/q':'gdp-prelim','Final GDP q/q':'gdp','Advance GDP Price Index q/q':'gdp-price',
  'Retail Sales m/m':'retail','Core Retail Sales m/m':'retail','Personal Spending m/m':'spending','ISM Manufacturing PMI':'ism','ISM Services PMI':'ism',
  'Flash Manufacturing PMI':'flash-pmi','Flash Services PMI':'flash-pmi','Chicago PMI':'pmi','Empire State Manufacturing Index':'regional',
  'Philly Fed Manufacturing Index':'regional','CB Consumer Confidence':'confidence','Prelim UoM Consumer Sentiment':'confidence',
  'Prelim UoM Inflation Expectations':'inflation-expectations','Durable Goods Orders m/m':'durable','Core Durable Goods Orders m/m':'durable',
  'New Home Sales':'housing','Existing Home Sales':'housing','Building Permits':'housing','Trade Balance':'trade','Federal Funds Rate':'fed-funds',
  'FOMC Statement':'fomc-statement','FOMC Press Conference':'fomc-presser','FOMC Meeting Minutes':'fomc-minutes','FOMC Economic Projections':'projections',
  'Fed Chair Powell Speaks':'fed-chair','Fed Chair Powell Testifies':'fed-chair','FOMC Member Waller Speaks':'fed-member',
  'FOMC Member Powell Speaks':'fed-member','Vice President Vance Speaks':'vice-president','ISM Manufacturing Prices':'ism-prices',
  'ISM Services Prices':'ism-prices','ADP Weekly Employment Change':'nfp-adp-weekly',
  'President Trump Speaks':'president','Treasury Currency Report':'treasury','Presidential Election':'election'};
 for(const [title,id] of Object.entries(titles)){
  const en=C.explain(title,'en'),vi=C.explain('  '+title.toUpperCase()+' ','vi');
  assert.strictEqual(en.id,id,title);assert.strictEqual(vi.id,id,title);assert.notStrictEqual(en.text,vi.text,title);
 }
 assert.deepStrictEqual([C.explain('Something New','en').generic,C.explain('Something New','vi').text],[true,C.GENERIC.vi]);
 for(const [id,,en,vi] of C.RULES)for(const text of [en,vi]){
  const sentences=text.split(/(?<=[.!?])\s+/).length;
  assert.ok(sentences>=1&&sentences<=3&&text.length>40&&text.length<330,id+': '+sentences+' sentences, '+text.length);
 }
});
console.log(n+' tests passed');
