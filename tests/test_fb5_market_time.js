/* Feedback 5 F4a: static/market_time.js against Intl America/New_York, every hour of 2000-2040, transitions to the minute, and the dataset clock. */
'use strict';
const assert=require('node:assert/strict'),path=require('node:path');
const M=require(path.join(__dirname,'../static/market_time.js'));
const HOUR=3600000,MIN=60000,at=s=>Date.parse(s);
const f=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hourCycle:'h23',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
const intl=ms=>{const p=Object.fromEntries(f.formatToParts(ms).map(x=>[x.type,x.value]));return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;};
let hours=0,changes=0;
for(let ms=at('2000-01-01T00:00:00Z');ms<at('2041-01-01T00:00:00Z');ms+=HOUR,hours++)if(M.format(ms)!==intl(ms))assert.equal(M.format(ms),intl(ms),new Date(ms).toISOString());
// The minute before and the minute of every change, found with Intl alone (a jump of the wall clock between two minutes).
for(let y=2000;y<=2040;y++)for(const c of M.changes(y)){
 for(const ms of [c-MIN,c,c+MIN])assert.equal(M.format(ms),intl(ms),new Date(ms).toISOString());
 assert.notEqual(at(intl(c).replace(' ','T')+'Z')-at(intl(c-MIN).replace(' ','T')+'Z'),MIN,'a change of the clock '+y);changes++;
}
// Hand-written instants. 2026: 8 March 02:00 EST -> 03:00 EDT, 1 November 02:00 EDT -> 01:00 EST. 2006: old rule (2 April, 29 October).
for(const [utc,ny,zone] of [['2026-03-08T06:59:00Z','2026-03-08 01:59','EST'],['2026-03-08T07:00:00Z','2026-03-08 03:00','EDT'],
  ['2026-11-01T05:59:00Z','2026-11-01 01:59','EDT'],['2026-11-01T06:00:00Z','2026-11-01 01:00','EST'],['2026-12-17T21:00:00Z','2026-12-17 16:00','EST'],
  ['2006-04-02T07:00:00Z','2006-04-02 03:00','EDT'],['2006-04-02T06:59:00Z','2006-04-02 01:59','EST'],['2006-10-29T06:00:00Z','2006-10-29 01:00','EST'],['2027-01-01T04:59:00Z','2026-12-31 23:59','EST']]){
 assert.equal(M.format(at(utc)),ny);assert.equal(M.abbr(at(utc)),zone);
}
const wall=s=>M.instant(at(s+'Z'));
assert.equal(wall('2026-03-08T02:00:00'),at('2026-03-08T07:00:00Z'),'the skipped 02:00 is 03:00 EDT');
assert.equal(wall('2026-03-08T02:30:00'),at('2026-03-08T07:30:00Z'));
assert.equal(wall('2026-03-08T05:00:00'),at('2026-03-08T09:00:00Z'));
assert.equal(wall('2026-11-01T01:30:00'),at('2026-11-01T05:30:00Z'),'a repeated hour is the first one');
assert.equal(wall('2026-11-01T02:00:00'),at('2026-11-01T07:00:00Z'));
for(let ms=at('2025-01-01T00:00:00Z');ms<at('2027-01-01T00:00:00Z');ms+=15*MIN){const back=M.instant(M.wall(ms));if(back!==ms)assert.equal(ms-back,HOUR,'only the second 01:00-02:00 of November has an earlier twin');}

/* ---- the clock of a dataset ---- */
const m15={timeframe:'M15',interval_seconds:900};
{const c=M.clock({...m15,timezone:'UTC'},'2026-12-17 16:00:00+00:00');
 assert.deepEqual([c.zone,c.known,c.stamp('2026-12-17 16:00:00+00:00'),c.time('2026-12-17T16:00:00Z'),c.abbr('2026-07-17T16:00:00Z')],['file',true,'2026-12-17 11:00','11:00','EDT']);
 assert.equal(c.stamp('2026-12-17 23:00:00+07:00'),'2026-12-17 11:00','a candle in another offset');}
{const c=M.clock({...m15,timezone:null},'2026-12-17 16:00:00');
 assert.deepEqual([c.zone,c.known,c.stamp('2026-12-17 16:00:00'),c.time('2026-12-17T16:00:00'),c.abbr('2026-12-17 16:00:00'),c.instant('2026-12-17 16:00:00'),c.times([{time:'2026-12-17 16:00:00'}],900000)],
  [null,false,'2026-12-17 16:00','16:00','',null,null],'an unknown zone is never guessed');}
{const naive='2026-12-17 16:00:00',s=z=>M.clock({...m15,timezone:null},naive,z).stamp(naive);
 assert.deepEqual([s('UTC'),s('UTC+07:00'),s('UTC+05:30'),s('NY'),s('nonsense')],['2026-12-17 11:00','2026-12-17 04:00','2026-12-17 05:30','2026-12-17 16:00','2026-12-17 16:00']);
 assert.equal(M.clock({...m15,timezone:'UTC'},'2026-12-17 16:00:00+00:00','NY').stamp('2026-12-17 16:00:00+00:00'),'2026-12-17 11:00','a zone in the file wins');
 assert.equal(M.clock({...m15,timezone:'UTC'},naive).stamp(naive),'2026-12-17 11:00','a zone in the metadata counts');}
for(const [tf,sec] of [['D1',86400],['W1',604800],['MN1',0],['OHLC',86400]]){
 const c=M.clock({timeframe:tf,interval_seconds:sec,timezone:'UTC'},'2026-12-17 00:00:00+00:00');
 assert.deepEqual([c.stamp('2026-12-17 00:00:00+00:00'),c.time('2026-12-17 00:00:00+00:00'),c.stamp('2026-12-17 00:00:00+07:00')],['2026-12-17','12-17','2026-12-17'],tf+' keeps its trading date');
}
{ // New York wall clock across both changes: opens and closes as instants
 const c=M.clock({...m15,timezone:null},'2026-03-08 01:45:00','NY'),t=c.times([{time:'2026-03-08 01:45:00'},{time:'2026-03-08 03:00:00'}],900000);
 assert.deepEqual(t,{open:[at('2026-03-08T06:45:00Z'),at('2026-03-08T07:00:00Z')],close:[at('2026-03-08T07:00:00Z'),at('2026-03-08T07:15:00Z')]});
 const h=M.clock({timeframe:'H4',interval_seconds:14400,timezone:null},'2026-11-01 00:00:00','NY').times([{time:'2026-11-01 00:00:00'},{time:'2026-11-01 04:00:00'}],4*HOUR);
 assert.deepEqual(h.close,[at('2026-11-01T09:00:00Z'),at('2026-11-01T13:00:00Z')],'that H4 candle has 5 hours');}
assert.deepEqual([M.zone('Z'),M.zone('UTC+00:00'),M.zone('+0700'),M.zone('UTC-05:00'),M.zone('NY'),M.zone('America/New_York'),M.zone('UTC+15:00'),M.zone(null),M.zone('')],['UTC','UTC','UTC+07:00','UTC-05:00','NY',null,null,null,null]);
for(const z of M.ZONES)assert.equal(M.zone(z),z);
assert.deepEqual(M.parse('{"zones":{"abc":"NY","x":"Mars","__proto__":"UTC","a b":"UTC"}}'),{abc:'NY'});
for(const bad of [null,'','{','[]','{"zones":[1]}'])assert.deepEqual(M.parse(bad),{});
console.log(`PASS New York clock: ${hours} hours and ${changes} changes equal Intl; dataset clock, zones, dates`);
