'use strict';
/* Illustrative SYNTHETIC OHLC fixtures for the feedback lane E tests.
 * Not market data, not PPT ground truth. Arbitrary price units, M15 UTC times,
 * every candle CLOSED. The structure each case produces is asserted against the
 * real engines in test_fb_projection.js / test_fb_engine_edges.js; run this file
 * directly to print the engine events of every case.
 *
 * Shared base (Main UP): SL-1 95 (known @2), SH-4 111 (@5), SL-6 98 (@7),
 * SH-9 118 (@10) -> major_established UP @10 with MH 118 / ML 98.
 */
const T0=Date.UTC(2026,0,5,0,0);
const bar=(i,open,high,low,close)=>({time:new Date(T0+i*900000).toISOString().slice(0,19)+'Z',open,high,low,close});
const mk=rows=>rows.map((r,i)=>bar(i,...r));
const mirror=cs=>cs.map(c=>({...c,open:200-c.open,close:200-c.close,high:200-c.low,low:200-c.high}));
const BASE=[[100,101,99,100],[100,100.5,95,96],[96,104,96,103],[103,110,102,109],[109,111,105,106],
 [106,107,100,101],[101,102,98,99],[99,106,99,105],[105,116,104,115],[115,118,113,114],[114,115,108,109]];
const F={
 // bar 12 closes 97 < ML 98: S+ down on that bar.
 breakDown:mk([...BASE,[109,110,104,105],[105,106,96,97],[97,98,93,94],[94,95,90,91],[91,92,88,89]]),
 // bar 12: Low 96 < 98 but Open 105 / Close 99 stay above: wick-only C, Main stays UP.
 wickOnly:mk([...BASE,[109,110,104,105],[105,106,96,99],[99,103,98.5,102],[102,104,100,103]]),
 // bar 12 closes exactly 98 = ML: tolerance 0, nothing fires.
 equality:mk([...BASE,[109,110,104,105],[105,106,96,98],[98.3,101,98.2,100.5],[100.5,102,99,101]]),
 // Internal UP inside 98..118, protected internal low 103; bar 19 is a BULLISH candle
 // (gap-down open 101, close 102.5) closing below 103: internal_reversal only, no B / no S+.
 internalOnly:mk([...BASE,[109,109.5,100,101],[101,110,100.5,106],[106,111,105,109],[109,110,103.5,104],
  [104,105,103,104.5],[104.5,108,104,107.5],[107.5,113,107,112],[112,112.5,106,106.5],[101,103,100.5,102.5],[102.5,104,101,103.5]]),
 // S+ down @12, B up @14, S+ up @15, B down @17.
 upDownUp:mk([...BASE,[109,110,104,105],[105,106,96,97],[97,105,96.5,104],[104,112,103,111],[111,120,110,119],
  [119,119.5,112,113],[113,114,108,109]]),
 // S+ down @12 then S+ up @13 straight away: MH and ML both empty afterwards.
 whipsaw:mk([...BASE,[109,110,104,105],[105,106,96,97],[97,120,97,119],[119,119.5,90,91],[91,92,85,86],[86,87,80,81]]),
 // S+ down @12, S+ up @13 (bar 13 is a mother), 14-15 inside, 16 breaks it down: SH-13 known @16,
 // ML SL-12 96 becomes active @16 while bar 16 closes 86 < 96 -> S+ only @17.
 rollThenBreak:mk([...BASE,[109,110,104,105],[105,106,96,97],[97,120,97,119],[119,119.5,97.5,100],[100,119,97.2,98],[98,99,85,86],[86,87,84,85]]),
};
F.breakUp=mirror(F.breakDown);F.wickOnlyMirror=mirror(F.wickOnly);F.upDownUpMirror=mirror(F.upDownUp);
for(const [k,rows] of Object.entries(F))rows.forEach((c,i)=>{ // fail fast on an impossible candle
 if(!(c.high>=Math.max(c.open,c.close)&&c.low<=Math.min(c.open,c.close)))throw Error(`fixture ${k}[${i}] is not valid OHLC`);
});
module.exports={...F,mk,bar,mirror,LABEL:'illustrative synthetic OHLC'};
if(require.main===module){
 const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
 for(const [k,rows] of Object.entries(F)){
  const a=A.analyzeAdvancedPrefix(rows,rows.length-1,E.analyzePrefix(rows,rows.length-1));
  console.log(k.padEnd(16),a.events.map(e=>e.id).join(' '));
 }
}
