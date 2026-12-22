'use strict';
/* Feedback 2 acceptance (REV-01..10 and FVG-01..19), ported VERBATIM from the owner kit verifiers
 * (verify_reversal_feedback2.cjs / verify_fvg_feedback2.cjs). Only the repo root and fixture paths changed.
 * The fixtures in fixtures/feedback2/ are hand-labelled synthetic expectations: fix the app, never these labels.
 * The sha256 pin below fails the suite if anybody edits an expectation to make a test pass.
 * Run: node tests/test_fb2_kit_acceptance.js
 */
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),FX=path.join(root,'fixtures/feedback2');
const PIN={'reversal_cases.json':'6c78fee943f3539218959ec74c3932b73d4167c5af3ebba476625f88a51a306b',
           'fvg_cases.json':'5c2cc9cc95e1dca719e006b9f226da317dd311ccfe615dbf99fbcaed138d1eeb'};
for(const [f,h] of Object.entries(PIN))
 assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path.join(FX,f))).digest('hex'),h,`${f}: owner expectations were modified`);
const E=require(path.join(root,'static/engine.js'));
const A=require(path.join(root,'static/advanced_engine.js'));
// Feedback 3: these owner-kit cases pin the V7.1 Major selection. They run with the pullback filter open (deltaMin 0, deltaMax 2 = V7.1);
// the Inside-Bar gate stays on. The expectations (sha256-pinned above) are unchanged.
const OPEN={deltaMin:0,deltaMax:2};
function runKit(P,FP,{quiet=false}={}){
const say=quiet?()=>{}:console.log,shout=quiet?()=>{}:console.error;
let failed=0,total=0;

// ---- REV-01..10 -------------------------------------------------------------------------------------------------------------------
const {cases}=JSON.parse(fs.readFileSync(path.join(FX,'reversal_cases.json'),'utf8'));
for(const c of cases){
 total++;
 try{
  const a=A.analyzeAdvancedPrefix(c.candles,c.cursor,E.analyzePrefix(c.candles,c.cursor),OPEN);
  const x=c.expected,evs=a.events.filter(e=>e.at===c.cursor);
  assert.equal(a.external.trend,x.main,'Main');
  if(x.majorHigh!==undefined)assert.equal(a.external.majorHigh?.price,x.majorHigh,'active MH');
  if(x.majorLow!==undefined)assert.equal(a.external.majorLow?.price,x.majorLow,'active ML');
  for(const k of x.rawEvents||[])assert(evs.some(e=>e.kind===k),'audit lost '+k);
  for(const k of x.forbiddenRawEvents||[])assert(!evs.some(e=>e.kind===k),'unexpected '+k);
  const pr=P.selectActiveReversal(a.events,c.cursor+1,{scope:{symbol:'SYNTHETIC',timeframe:'15m',dataset:c.id},external:a.external,candles:c.candles.slice(0,c.cursor+1)});
  const noti=P.primaryNotification(pr,{});
  if(x.newMajorAnnotation===null)assert.notEqual(pr.active?.at,c.cursor,'unqualified new slot at current candle');
  if(x.newMajorAnnotation===null&&a.events.every(e=>e.kind!=='major_reversal'))assert.equal(pr.active,null,'unqualified active slot');
  if(x.activeEventAt!==undefined)assert.equal(pr.active?.at,x.activeEventAt,'active event time');
  if(x.annotation==='MSS')assert.equal(pr.active?.kind,'major_reversal','confirmed slot');
  if(x.brokenLevel!==undefined)assert.equal(pr.anchor?.level,x.brokenLevel,'anchor uses broken pre-close Major threshold');
  assert.equal(noti.notify,x.primaryNotify,'primary notification');
  if(noti.notify)assert.equal(P.primaryNotification(pr,noti.state).notify,false,'duplicate notification');
  say('PASS',c.id,c.description);
 }catch(e){failed++;shout('FAIL',c.id,c.description,'::',e.message);}
}

// ---- FVG-01..19 -------------------------------------------------------------------------------------------------------------------
const fixture=JSON.parse(fs.readFileSync(path.join(FX,'fvg_cases.json'),'utf8'));
for(const c of fixture.cases){
 total++;
 try{
  const candidate=A.classifyFVG(...c.bars,c.at,900000);
  if(c.expected.rawStrength===null){
   assert.equal(candidate,null,'invalid triplet must not generate a candidate');
  }else{
   assert.equal(candidate?.strength,c.expected.rawStrength,'preserve old raw strength; do not redefine to fit filter');
   const candles=Array(c.cursor+1).fill(null);
   c.bars.forEach((b,i)=>{let j=c.at-2+i;if(j<=c.cursor)candles[j]=b;});
   const output=FP.projectVisibleFvgs({fvgs:[candidate],candles,external:c.external,cursor:c.cursor,policy:fixture.policy});
   assert.equal(output.visible.some(f=>f.at===c.at),c.expected.visible,'visible decision');
   const decision=output.decisions.find(d=>d.at===c.at);
   assert.equal(decision?.reason,c.expected.reason,'explicit eligibility reason');
   if(c.expected.visible){
    const gap=candidate.top-candidate.bottom, r2=c.bars[1].high-c.bars[1].low;
    assert.equal(decision.metrics.gap,gap,'gap');assert.equal(decision.metrics.range2,r2,'middle range');
    assert(Math.abs(decision.metrics.gapRange2-gap/r2)<1e-12,'gap/range2');
    assert(Number.isFinite(decision.metrics.body3Ratio),'finite C3 ratio');
   }
  }
  say('PASS',c.id,c.description);
 }catch(e){failed++;shout('FAIL',c.id,c.description,'::',e.message);}
}
return {total,pass:total-failed,fail:failed};
}
module.exports={runKit};
if(require.main===module){
 const r=runKit(require(path.join(root,'static/reversal_projection.js')),require(path.join(root,'static/fvg_projection.js')));
 console.log('FEEDBACK2 KIT ACCEPTANCE',JSON.stringify(r));
 process.exitCode=r.fail?1:0;
}
