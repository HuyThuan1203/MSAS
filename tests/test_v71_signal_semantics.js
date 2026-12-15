'use strict';
/* V7.1 G2 (I05): independent oracle for S+ / C / B on the four approved datasets.
 *
 * At every closed candle t, using ONLY the state of prefix t-1 (active Major before t):
 *   S+  exists at t  <=>  Main(t-1) DOWN and close[t] >  MH(t-1)  or  Main(t-1) UP and close[t] < ML(t-1)
 *       (strict, tolerance 0) and then Main(t) is the opposite direction.
 *   C   at t => wick strictly beyond the opposing Major, Close strictly inside, Open on the inner
 *       side (REV4 interpretation), and Main(t) == Main(t-1).
 *   B   at t => Main(t) == Main(t-1); candle colour against the old direction (REV5-8).
 *   No event of prefix t has at > t; events of prefix t are exactly the full-run events with at <= t.
 * Plus synthetic equality: Close == Major never gives S+ (tolerance exactly 0).
 */
const assert=require('node:assert/strict'),path=require('node:path');
const E=require('../static/engine.js'),A=require('../static/advanced_engine.js');
const {load}=require('../scripts/live_causal_check.js');
const DATASETS=['BTCUSD_M15_sample.csv','XAUUSD_M15_10Hours.csv',
 'normalized/BTCUSD_M15_12h_2025-06-18_UTC.json','normalized/XAUUSD_M15_12h_2025-06-18_UTC.json'];
const adv=(rows,t)=>A.analyzeAdvancedPrefix(rows,t,E.analyzePrefix(rows,t));
const tally={S:0,C:0,B:0,prefixes:0};
for(const name of DATASETS){
 const rows=load(path.join(__dirname,'../samples',name)),n=rows.length,full=adv(rows,n-1);
 let prev=null;
 for(let t=0;t<n;t++){
  const cur=adv(rows.slice(0,t+1),t),c=rows[t];tally.prefixes++;
  assert(cur.events.every(e=>e.at<=t),`${name} future event @${t}`);
  assert.deepEqual(cur.events,full.events.filter(e=>e.at<=t),`${name} event history @${t}`);
  const at=k=>cur.events.filter(e=>e.at===t&&e.kind===k);
  const S=at('major_reversal'),C=at('mss_weak'),B=at('cisd');
  if(prev){
   const ex=prev.external,mainBefore=ex.trend;
   const up=mainBefore==='down'&&ex.majorHigh&&c.close>ex.majorHigh.price;
   const down=mainBefore==='up'&&ex.majorLow&&c.close<ex.majorLow.price;
   assert.equal(S.length,(up||down)?1:0,`${name} S+ oracle @${t} (main ${mainBefore}, close ${c.close})`);
   if(S.length){
    assert.equal(cur.external.trend,up?'up':'down',`${name} S+ flips Main @${t}`);
    assert.equal(S[0].data.direction,up?'up':'down');tally.S++;
   }
   for(const e of C){
    tally.C++;
    assert.equal(cur.external.trend,mainBefore,`${name} C must not flip Main @${t}`);
    if(mainBefore==='down'){const L=ex.majorHigh.price;assert(c.high>L&&c.close<L&&c.open<=L,`${name} C geometry @${t}`);}
    else if(mainBefore==='up'){const L=ex.majorLow.price;assert(c.low<L&&c.close>L&&c.open>=L,`${name} C geometry @${t}`);}
    else assert.fail(`${name} C without a Main direction @${t}`);
   }
   for(const e of B){
    tally.B++;
    assert(!S.length,`${name} B and S+ on the same candle @${t}`);
    assert.equal(cur.external.trend,mainBefore,`${name} B must not flip Main @${t}`);
    if(mainBefore==='down')assert(c.close>c.open,`${name} B colour @${t}`);
    else if(mainBefore==='up')assert(c.close<c.open,`${name} B colour @${t}`);
   }
  }
  prev=cur;
 }
}
// Tolerance 0: Close exactly at the Major is not a break; one tick beyond is.
for(const [trend,level,close,expect] of [['down',110,110,'down'],['down',110,110.000001,'up'],['up',90,90,'up'],['up',90,89.999999,'down']]){
 const s=A.makeState();
 s.external={trend,phase:'confirmed',majorHigh:{id:'SH-m',index:0,type:'SH',price:110,confirmedAt:0},
  majorLow:{id:'SL-m',index:0,type:'SL',price:90,confirmedAt:0},breakAt:null,breakLevel:null};
 A.advance(s,0,{open:100,high:Math.max(100,close)+.5,low:Math.min(100,close)-.5,close});
 assert.equal(s.external.trend,expect,`equality/tolerance ${trend} ${level} close ${close}`);
}
assert(tally.S>0&&tally.C>0&&tally.B>0,'datasets exercise S+, C and B');
console.log('PASS V7.1 S+/C/B oracle on',tally.prefixes,'prefixes of 4 datasets: S+',tally.S,'C',tally.C,'B',tally.B,'; tolerance 0 equality');
