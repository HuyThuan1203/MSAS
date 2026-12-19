'use strict';
/* Feedback 2: Live, Replay and Offline must consume ONE projection. The projections live in static/ and are loaded by the single page
 * (server, desktop, standalone offline all serve/bundle the same studio.js); the engine worker / push channel emit only RAW events.
 * This test fails if a new module is missing from any delivery path, if the page draws from the raw FVG ledger again, if a B / C /
 * Internal event can reach a primary surface, or if the push opt-in contract is changed silently.
 * Run: node tests/test_fb2_ui_wiring.js
 */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const R=p=>fs.readFileSync(path.join(__dirname,'..',p),'utf8');
const MODS=['reversal_projection.js','fvg_projection.js'];

// 1. the page loads both before studio.js, in dependency order
const html=R('static/index.html'),order=[...html.matchAll(/src="\/([a-z_\-]+\.js)"/g)].map(m=>m[1]);
for(const m of MODS)assert.ok(order.includes(m),`index.html does not load ${m}`);
assert.ok(order.indexOf('advanced_engine.js')<order.indexOf('reversal_projection.js')&&order.indexOf('fvg_projection.js')<order.indexOf('studio.js'),'script order: engines, projections, studio');
assert.equal((html.match(/id="fvgSection"/g)||[]).length,1,'FVG panel present once');

// 2. every delivery path ships them: standalone offline builder, desktop installer staging
const std=R('scripts/build_standalone.py'),win=R('scripts/build_desktop_windows.py');
for(const m of MODS){assert.ok(std.includes(`'${m}'`),`build_standalone.py misses ${m}`);assert.ok(win.includes(`"${m}"`),`build_desktop_windows.py misses ${m}`);}
const dist=R('dist/MSAS_Standalone_Offline.html');
for(const m of MODS)assert.ok(dist.includes(`<script data-module="${m}">`),`dist/MSAS_Standalone_Offline.html is stale: ${m} missing (rebuild: python scripts/build_standalone.py)`);
const pol=R('static/fvg_projection.js').match(/id:'(feedback2_candidate_v1)'/)[1];
assert.ok(dist.includes(pol)&&dist.includes("POLICY_ID='fb2-major-slot-v1'"),'dist carries the same policy ids as static/');

// 3. studio.js: one projection feeds every primary surface
const st=R('static/studio.js');
assert.ok(!/of\s+analysis\.advanced\.fvgs/.test(st),'studio.js draws from the RAW FVG ledger again');
assert.ok(/for\(const f of fvgProjection\(\)\.visible\)/.test(st),'chart zones must come from fvgProjection().visible');
assert.ok(/PROJ\.selectActiveReversal\(evs,current\+1,\{scope:scopeOf\(\),candles\}\)/.test(st),'reversal projection must receive the closed candles');
// B / C appear exactly once each: the audit-row colour in severity(); announce / hero / banner / chart never branch on them
assert.equal((st.match(/ev\.kind===["']cisd["']/g)||[]).length,1,'B may only be coloured in the audit rows');
assert.equal((st.match(/ev\.kind===["']mss_weak["']/g)||[]).length,1,'C may only be coloured in the audit rows');
assert.ok(!/analysis\.advanced\.events\.find\(e=>e\.at===a\.at&&\(e\.kind===/.test(st),'badge FVG must be resolved by the active event id, not by candle + kind');
assert.ok(/eventText\(active,\{primary:true\}\)/.test(st),'hero text must drop the raw FVG sentence');
// the projection's own scope key includes venue + lineage so another venue / series never inherits state
assert.ok(/venue:m\.provider/.test(st)&&/lineage:/.test(st));

// 4. nothing in the engine worker / notification path imports the view projections (raw events only; no second slot rule)
for(const f of ['engine_worker/worker.js','engine_worker/desktop_session.js','scripts/notify/extract_signals.js'])
 for(const m of MODS)assert.ok(!R(f).includes(m),`${f} must not depend on the view projection ${m}`);

// 5. push channel contract unchanged: S+ only by default; B / C stay opt-in and separately named
const rules=R('notifications/rules.py');
assert.ok(rules.includes("DEFAULT_KINDS = ('mss_reversal',)"),'default push kinds changed');
assert.ok(rules.includes("OPT_IN_KINDS = ('main_trend_flip', 'cisd_wick', 'cisd_delivery', 'major_levels', 'feed_status')"),'opt-in push kinds changed');
console.log('test_fb2_ui_wiring PASS: both projections reach page, standalone, desktop; no raw-ledger / B / C path to a primary surface; push opt-ins unchanged');
