'use strict';
/* Feedback 2 PRESERVE gate, kept meaningful under Feedback 3 (engine v7.2).
 * The raw engines (swings, Inside Bar, Major/Internal, S+/C/B, FVG ledger) must produce identical analyses at EVERY prefix of the four
 * approved samples and the synthetic fixtures. The baseline digests (fixtures/feedback2/engine_chronology.json) were generated from the
 * unchanged commit e5bd6e1 (scripts/qa/feedback2_chronology.js) and are NOT regenerated.
 *  1. OPEN policy {deltaMin:0,deltaMax:2} (= V7.1 Major selection) with the Inside-Bar gate on: after removing ONLY what v7.2 adds or rewords
 *     (normalizeV72 in scripts/qa/feedback2_chronology.js: pullback audit objects, mss.pending, policy fields, new S+ audit fields and the
 *     reworded major_updated detail) the digest of every prefix is byte-identical to e5bd6e1. So on the approved data the gate changes no
 *     event, level, trend, swing, FVG or role, and the V7.1 Major selection is reproduced exactly.
 *  2. DEFAULT policy (0.2 / 0.4): raw, un-normalised digests pinned in fixtures/feedback3/engine_chronology_default.json. They are expected to
 *     differ from the baseline where the pullback filter moves a Major (owner-ordered, docs/v7/FEEDBACK3_SPEC.md); they pin today's behaviour.
 * Run: node tests/test_fb2_engine_chronology.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {digest,normalizeV72,OPEN}=require('../scripts/qa/feedback2_chronology.js');
const ROOT=path.resolve(__dirname,'..');
const golden=JSON.parse(fs.readFileSync(path.join(__dirname,'../fixtures/feedback2/engine_chronology.json'),'utf8'));
const goldenDefault=JSON.parse(fs.readFileSync(path.join(__dirname,'../fixtures/feedback3/engine_chronology_default.json'),'utf8'));
const open=digest(ROOT,{policy:OPEN,normalize:true});
assert.deepEqual(Object.keys(open),Object.keys(golden),'same series');
let prefixes=0;
for(const k of Object.keys(golden)){
 assert.deepEqual(open[k],golden[k],`${k}: with the pullback filter open the engine chronology must equal baseline e5bd6e1 (events/FVG/swings/Major state differ)`);
 prefixes+=golden[k].prefixes;
}
const now=digest(ROOT);
assert.deepEqual(Object.keys(now),Object.keys(goldenDefault),'same series (default policy)');
for(const k of Object.keys(goldenDefault))assert.deepEqual(now[k],goldenDefault[k],`${k}: default-policy chronology changed (fixtures/feedback3/engine_chronology_default.json)`);
// The normaliser must not be able to hide a real change: perturb one thing it does NOT touch and the digest must move.
{
 const A=require('../static/advanced_engine.js'),E=require('../static/engine.js'),{load}=require('../scripts/live_causal_check.js');
 const rows=load(path.join(ROOT,'samples','XAUUSD_M15_10Hours.csv')),b=E.analyzePrefix(rows,rows.length-1);
 const a=normalizeV72(A.analyzeAdvancedPrefix(rows,rows.length-1,b,OPEN)),keep=JSON.stringify(a);
 for(const mutate of [x=>{x.events[0].at+=1;},x=>{x.events.find(e=>e.kind==='major_reversal').data.brokenLevel+=0.5;},x=>{x.external.majorHigh.price+=1;},
                      x=>{x.events.find(e=>e.kind==='major_updated').detail+='.';},x=>{x.fvgs.pop();}]){
  const m=JSON.parse(keep);mutate(m);assert.notEqual(JSON.stringify(m),keep);
 }
 assert.ok(a.events.some(e=>e.kind==='major_updated'),'normaliser self-test needs a major_updated event');
 assert.equal(a.policy.deltaMin,undefined,'normaliser removed the policy fields');
 assert.ok(!a.events.some(e=>e.kind==='major_reversal'&&('confirmation' in e.data)),'normaliser removed S+ audit fields');
}
const nd=digest(ROOT,{normalize:true}),changed=Object.keys(golden).filter(k=>nd[k].sha256!==golden[k].sha256);
console.log(`test_fb2_engine_chronology PASS: ${Object.keys(golden).length} series, ${prefixes} prefixes identical to baseline e5bd6e1 with the filter open; default policy pinned (after normalising the new fields ${changed.length} series differ from baseline: ${changed.join(', ')||'none'})`);
