'use strict';
/* Feedback 2 PRESERVE gate: the raw engines (swings, Inside Bar, Major/Internal, S+/C/B, FVG ledger) must produce byte-identical
 * analyses at EVERY prefix of the four approved samples and the synthetic fixtures. The digests were generated from the unchanged
 * baseline commit e5bd6e1 (scripts/qa/feedback2_chronology.js). Feedback 2 changes only the VIEW projections, never this ledger.
 * Run: node tests/test_fb2_engine_chronology.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {digest}=require('../scripts/qa/feedback2_chronology.js');
const golden=JSON.parse(fs.readFileSync(path.join(__dirname,'../fixtures/feedback2/engine_chronology.json'),'utf8'));
const now=digest(path.resolve(__dirname,'..'));
assert.deepEqual(Object.keys(now),Object.keys(golden),'same series');
let prefixes=0;
for(const k of Object.keys(golden)){
 assert.deepEqual(now[k],golden[k],`${k}: raw engine chronology changed (events/FVG/swings/Major state differ from baseline e5bd6e1)`);
 prefixes+=golden[k].prefixes;
}
console.log(`test_fb2_engine_chronology PASS: ${Object.keys(golden).length} series, ${prefixes} prefixes byte-identical to baseline e5bd6e1`);
