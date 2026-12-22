'use strict';
/* Illustrating fixtures for docs/v7/FEEDBACK_ENGINE_NOTES.md. They PIN the CURRENT
 * frozen-engine behaviour; they are not approval of it. Two edge cases where a
 * reversal waits are OWNER DECISION PENDING; do not change the engine to make the
 * alternative pass without that decision.
 * Also T05/T06 (LOG-02): Main flips on the first closed candle beyond the active
 * Major level, in both directions, with no later swing needed.
 * Run: node tests/test_fb_engine_edges.js
 */
const assert=require('node:assert/strict');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const P=require('../static/reversal_projection.js'),F=require('./test_fb_fixtures.js');
// Feedback 3: pins the V7.1 Major selection on hand-built fixtures -> run with the pullback filter open (deltaMin 0, deltaMax 2 = V7.1);
// the Inside-Bar gate stays on. Expectations are unchanged.
const OPEN={deltaMin:0,deltaMax:2};
const adv=(rows,t)=>A.analyzeAdvancedPrefix(rows,t,E.analyzePrefix(rows,t),OPEN);
const ext=(rows,t)=>{const x=adv(rows,t).external;return [x.trend,x.phase,x.majorHigh?.price??null,x.majorLow?.price??null];};
const ids=(rows,kind)=>adv(rows,rows.length-1).events.filter(e=>e.kind===kind).map(e=>e.id);

// T05 / T06: immediate confirmation on the breaking candle, both directions
assert.deepEqual(ext(F.breakDown,11),['up','confirmed',118,98],'T05 before the break');
assert.deepEqual(ext(F.breakDown,12),['down','awaiting_major_low',118,null],'T05 DOWN on the break candle');
for(let t=13;t<F.breakDown.length;t++)assert.equal(ext(F.breakDown,t)[0],'down',`T05 stays DOWN @${t}, no later wait`);
assert.deepEqual(ext(F.breakUp,12),['up','awaiting_major_high',null,82],'T06 UP on the break candle (mirror)');
assert.deepEqual(ext(F.wickOnly,12).slice(0,1),['up'],'T07 wick-only: no reversal');
assert.deepEqual(ext(F.equality,12).slice(0,1),['up'],'T07 equal close: no reversal');
console.log('T05/T06/T07 PASS: Main flips on the first closed candle beyond the active Major level; wick-only and equality do not.');

// EDGE-1: S+ down then S+ up on consecutive candles -> both MH and ML are empty.
{
 const r=F.rollThenBreak;
 assert.deepEqual(ids(r,'major_reversal').slice(0,2),['major_reversal:12:1','major_reversal:13:2']);
 for(const t of [13,14,15])assert.deepEqual(ext(r,t),['up','awaiting_major_high',null,null],`EDGE-1 no Major level @${t}`);
 // closes 100 and 98 on 14/15 are at/below the former ML 98 region, but there is no active level to break
 assert.deepEqual([r[14].close,r[15].close],[100,98]);
 for(const t of [14,15])assert.equal(P.selectActiveReversal(adv(r,t).events,t+1).active.id,'major_reversal:13:2',`EDGE-1 slot keeps S+ up @${t}`);
 assert.deepEqual(ext(F.whipsaw,13),['up','awaiting_major_high',null,null],'EDGE-1 whipsaw @13');
 console.log('EDGE-1 PINNED (owner decision pending): after S+ down @12 and S+ up @13, MH and ML stay null on 13-15; no reversal can be evaluated until a new swing is accepted.');
}
// EDGE-2: a level that becomes active on the candle that closes beyond it fires S+ one candle later.
{
 const r=F.rollThenBreak;
 const at16=adv(r,16);
 assert.ok(at16.events.some(e=>e.id==='major_updated:16:4'),'EDGE-2 ML rolls at 16');
 assert.deepEqual(ext(r,16),['up','confirmed',120,96],'EDGE-2 MH 120 / ML 96 active from 16');
 assert.equal(r[16].close,86,'EDGE-2 candle 16 already closes below the new ML 96');
 assert.ok(!at16.events.some(e=>e.kind==='major_reversal'&&e.at===16),'EDGE-2 no S+ on 16 (pair first tested by the NEXT candle)');
 const s=adv(r,17).events.find(e=>e.kind==='major_reversal'&&e.at===17);
 assert.ok(s&&s.data.brokenLevel===96&&s.data.direction==='down','EDGE-2 S+ down on 17 against ML 96');
 // whipsaw: same pattern, roll on 14 with close 91 < 96, S+ on 15
 const w=F.whipsaw;
 assert.deepEqual(ext(w,14).slice(2),[120,96]);assert.equal(w[14].close,91);
 assert.ok(adv(w,15).events.some(e=>e.id==='major_reversal:15:5'&&e.data.brokenLevel===96),'EDGE-2 whipsaw S+ on 15');
 console.log('EDGE-2 PINNED (owner decision pending): ML 96 becomes active on candle 16 that closes 86; S+ is emitted on candle 17 (1-candle deferral). Same in whipsaw (roll 14, S+ 15).');
}
// P-2 (CLOSED by owner Feedback 2, slide 4 / R2): the ORIGINAL internal-only case, where bar 19 is a BEARISH candle [106.5,107,102,102.5]
// (Close below the internal low 103 AND below the reference Open of the last up group). The ENGINE still emits internal_reversal and a
// CISD B on bar 19 (raw audit is immutable); the PROJECTION must not let that B take the Major slot or raise the primary notification.
// The lane fixture avoids this (bullish bar 19, no B); this block is the discriminator that proves the projection, not the fixture.
{
 const r=F.internalOnly.map(c=>({...c}));
 Object.assign(r[19],{open:106.5,high:107,low:102,close:102.5});
 const ev=adv(r,19).events;
 assert.ok(ev.some(e=>e.kind==='internal_reversal'&&e.at===19),'P-2 internal_reversal @19');
 const b=ev.find(e=>e.kind==='cisd'&&e.at===19);
 assert.ok(b,'P-2 the engine emits a CISD B on that candle');
 assert.ok(!ev.some(e=>e.kind==='major_reversal'),'P-2 and no S+: Main stays UP');
 const pr=P.selectActiveReversal(ev,20);
 assert.equal(pr.active,null,'P-2 CLOSED: the B does not take the Major slot');
 assert.deepEqual(pr.rejected.map(r=>[r.id,r.reason]),[[b.id,'EARLY_DELIVERY_AUDIT_ONLY']],'P-2 the B is listed as audit-only');
 assert.equal(P.primaryNotification(pr,{}).notify,false,'P-2 no primary notification');
 console.log('P-2 CLOSED (Feedback 2): the engine still emits internal_reversal + B on that candle; the projection keeps the Major slot empty and does not notify.');
}
console.log('test_fb_engine_edges PASS (current engine behaviour pinned; P-2 closed by Feedback 2; EDGE-1/EDGE-2 still pending)');
