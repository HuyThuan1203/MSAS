'use strict';
/* Negative controls for test_fb_projection.js: each mutant is a throwaway in-memory
 * copy of static/reversal_projection.js (vm, no file written). The real suite must
 * PASS on the original and FAIL on every mutant, proving each rule is actually tested.
 * Run: node tests/test_fb_projection_mutants.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {runAll}=require('./test_fb_projection.js');
const SRC=fs.readFileSync(path.join(__dirname,'../static/reversal_projection.js'),'utf8');
const MUTANTS=[
 ['oldest instead of newest','const top=pool.length?pool[pool.length-1]:null;','const top=pool.length?pool[0]:null;'],
 // Feedback 2: B / C are audit-only; the old 'C occupies the slot' mutant became 'B (early delivery shift) takes the slot'
 ['B takes the slot',"const why=audit||evidenceFailure(ev,opts.candles);","const why=audit?null:evidenceFailure(ev,opts.candles);"],
 ['internal layer allowed',[["if(ev.layer==='internal')return 'INTERNAL_LAYER';",''],["if(ev.layer!=='external')return 'NOT_EXTERNAL';",'']]],
 ['no de-duplication','if(seen.has(ev.id)){counts.duplicates++;return;}',''],
 ['future events visible','if(ev.at>=visibleLen){counts.future++;return;}',''],
 ['scope ignored','if(key!==null&&ev.scope!==undefined&&scopeKey(ev.scope)!==key){counts.otherScope++;return;}',''],
 ['S+ anchored to the retained level',"level:d.brokenLevel,levelSource:'brokenLevel'","level:d.retainedLevel,levelSource:'retainedLevel'"],
 ['S+ line start lost','const pivotIndex=m?Number(m[2]):null;','const pivotIndex=null;'],
 ['notify on any bar','if(!a||a.at!==projection.cursor)','if(!a)'],
 ['notify duplicates','if(seen&&(a.at<seen.at||(a.at===seen.at&&a.id===seen.id)))','if(false)'],
 ['input mutated','seen.add(ev.id);','seen.add(ev.id);d.projected=true;'],
];
function load(src){
 const ctx=vm.createContext({});
 vm.runInContext(src,ctx,{filename:'reversal_projection.mutant.js'});
 const api=ctx.MsasReversalProjection,host=v=>v===undefined?v:JSON.parse(JSON.stringify(v)); // vm realm -> host objects
 return {selectActiveReversal:(...a)=>host(api.selectActiveReversal(...a)),
         primaryNotification:(...a)=>host(api.primaryNotification(...a))};
}
runAll(load(SRC)); // the unmutated module loaded the same way must pass
let killed=0;
for(const [name,from,to] of MUTANTS){   // `from` may be a list of [from,to] pairs
 const pairs=Array.isArray(from)?from:[[from,to]];
 let mutated=SRC;
 for(const [a,b] of pairs){assert.ok(mutated.includes(a),`mutant "${name}": pattern not found (module changed?)`);mutated=mutated.replace(a,b);}
 let error=null;
 try{runAll(load(mutated));}catch(e){error=e;}
 assert.ok(error,`mutant "${name}" SURVIVED: the suite does not test this rule`);
 killed++;
 console.log(`  killed: ${name.padEnd(34)} <- ${String(error.message).split('\n')[0].slice(0,80)}`);
}
console.log(`test_fb_projection_mutants PASS: ${killed}/${MUTANTS.length} mutants killed, original passes`);
