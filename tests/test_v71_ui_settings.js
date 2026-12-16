'use strict';
/* G6 I20: versioned display preferences (static/settings.js MSASPrefsCore) and the first-paint script in index.html.
 * Pure Node: no DOM. The browser side (drawer, presets, real canvas) is scripts/v7_ui_settings_e2e.py sections I and J. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'..');
const Core=require('../static/settings.js');
const I=require('../static/i18n.js');

const COMPACT={mhml:true,internal:false,fvg:false,fvgZones:false,inside:false,raw:false,major_reversal:true,mss_weak:true,cisd:true,volume:false,priceLabels:true,drawTools:false,advancedPanels:false};
const V7={mhml:true,internal:true,fvg:true,fvgZones:false,inside:true,raw:false,major_reversal:true,mss_weak:true,cisd:true,volume:false,priceLabels:true,drawTools:true,advancedPanels:true};
assert.deepEqual({...Core.DEFAULTS},COMPACT,'first-install defaults are the compact view');
// UI-04: the Structure feature (swings / zigzag / HH-HL-LH-LL) is gone from the schema; the engine still computes the swings.
assert(!Core.KEYS.includes('swings')&&!('swings' in Core.DEFAULTS)&&!('swings' in Core.LEGACY_DEFAULTS),'the removed swings key is not part of the schema');
assert.deepEqual({...Core.LEGACY_DEFAULTS},V7,'LEGACY_DEFAULTS is what V7 (schema 1) showed');
assert.equal(Core.SCHEMA,2);
assert.equal(Core.KEY,'msas.prefs.v1','the storage key never moves (older builds and the first-paint script read it)');
assert(Object.isFrozen(Core.DEFAULTS)&&Object.isFrozen(Core.LEGACY_DEFAULTS));
// compact: Main levels + S+ only; every advanced layer opt-in
for(const k of ['internal','inside','fvg','fvgZones','raw','volume','drawTools','advancedPanels'])assert.equal(Core.DEFAULTS[k],false,k+' must be opt-in');
// Repo rule (CLAUDE.md UI): MSS S+ / C and CISD B are shown on the closed-bar chart by default, never only in the feed.
for(const k of ['major_reversal','mss_weak','cisd'])assert.equal(Core.DEFAULTS[k],true,k+' must be ON in the compact default');
for(const k of ['mhml','major_reversal','priceLabels'])assert.equal(Core.DEFAULTS[k],true,k);

const eff=raw=>{const r=Core.parse(raw);return {...Core.effective(r.explicit)};};
// ---- parse: the migration table
const cases=[
 ['none',null,COMPACT,'none'],
 ['empty-string','',COMPACT,'none'],
 ['v1 as V7 wrote it (all keys)',JSON.stringify({v:1,layers:{...V7,volume:true,mhml:false}}),{...V7,volume:true,mhml:false},'migrated'],
 ['v1 partial = old defaults plus that key',JSON.stringify({v:1,layers:{volume:true}}),{...V7,volume:true},'migrated'],
 ['v1 empty layers = old defaults',JSON.stringify({v:1,layers:{}}),V7,'migrated'],
 ['no version = v1',JSON.stringify({layers:{internal:false}}),{...V7,internal:false},'migrated'],
 ['v:0 / v:"1" / v:1.5 are read as v1',JSON.stringify({v:'1',layers:{inside:false}}),{...V7,inside:false},'migrated'],
 ['v2 only explicit choices',JSON.stringify({v:2,layers:{internal:true}}),{...COMPACT,internal:true},'ok'],
 ['v2 empty',JSON.stringify({v:2,layers:{}}),COMPACT,'ok'],
 ['v2 junk ignored',JSON.stringify({v:2,layers:{mhml:'yes',volume:1,bogus:true,inside:true,raw:null}}),{...COMPACT,inside:true},'ok'],
 ['newer schema best-effort, removed key dropped',JSON.stringify({v:7,layers:{swings:true,volume:true,future:true}}),{...COMPACT,volume:true},'newer'],
 ['v1 Full profile that stored swings=true (the removed Structure key) loads; the key is dropped, every other choice kept',JSON.stringify({v:1,layers:{...V7,swings:true,volume:true,mhml:false}}),{...V7,volume:true,mhml:false},'migrated'],
 ['v1 swings=false (user had hidden the zigzag) loads unchanged otherwise',JSON.stringify({v:1,layers:{...V7,swings:false}}),V7,'migrated'],
 ['v2 stored swings choice is ignored, neighbours kept',JSON.stringify({v:2,layers:{swings:true,internal:true}}),{...COMPACT,internal:true},'ok'],
 ['not json','{not json',COMPACT,'corrupt'],
 ['json string',JSON.stringify('x'),COMPACT,'corrupt'],
 ['json null','null',COMPACT,'corrupt'],
 ['json number','5',COMPACT,'corrupt'],
 ['array','[]',COMPACT,'corrupt'],
 ['layers missing',JSON.stringify({v:2}),COMPACT,'corrupt'],
 ['layers array',JSON.stringify({v:2,layers:[true]}),COMPACT,'corrupt'],
 ['layers string',JSON.stringify({v:2,layers:'x'}),COMPACT,'corrupt'],
 ['prototype pollution is inert',JSON.stringify({v:2,layers:{'__proto__':{mhml:false},constructor:{}}}),COMPACT,'ok'],
];
for(const [name,raw,want,status] of cases){
 assert.equal(Core.parse(raw).status,status,name+' status');
 assert.deepEqual(eff(raw),want,name+' effective layers');
}
assert.equal({}.mhml,undefined,'Object.prototype untouched');
// serialize: only known boolean keys, always v2, never the effective defaults
assert.equal(Core.serialize({}),'{"v":2,"layers":{}}');
assert.equal(Core.serialize({volume:true,bogus:true,mhml:'x'}),'{"v":2,"layers":{"volume":true}}');
assert.equal(Core.serialize({swings:true,volume:true}),'{"v":2,"layers":{"volume":true}}','a later change drops the removed key from storage');
// a v1 -> v2 round trip keeps the visible view exactly
for(const raw of [JSON.stringify({v:1,layers:V7}),JSON.stringify({v:1,layers:{...V7,swings:false}}),JSON.stringify({v:1,layers:{volume:true}})]){
 assert.deepEqual(eff(Core.serialize(Core.parse(raw).explicit)),eff(raw),'round trip changed the view');
}

// ---- load(): install detection with a Storage stub
function store(init){
 const m=new Map(Object.entries(init||{}));
 return {getItem:k=>m.has(k)?m.get(k):null,setItem:(k,v)=>m.set(k,String(v)),get length(){return m.size;},key:i=>[...m.keys()][i]};
}
const L=init=>Core.load(store(init));
assert.equal(L({}).status,'none');
assert.deepEqual({...Core.effective(L({}).explicit)},COMPACT,'clean profile: compact');
assert.equal(L({}).write,null,'a clean profile writes nothing at load');
const up=L({'msas.feedCollapsed':'0'});
assert.equal(up.status,'legacy-kept');assert.deepEqual(up.explicit,V7);assert.equal(up.write,Core.serialize(V7),'an upgraded install keeps its view');
assert.equal(L({'msas-ui-language':'vi'}).status,'legacy-kept');
assert.equal(L({'msas.drawings.v1:btcusd-sample':'[]'}).status,'legacy-kept');
assert.equal(L({'msas.feedCollapsed':'0','msas.prefs.seen':'2'}).status,'none','seen stamp: this build ran before, so nothing is inferred');
assert.equal(L({'msas.feedCollapsed':'0',[Core.KEY]:JSON.stringify({v:2,layers:{}})}).status,'ok','stored prefs win over legacy traces');
assert.equal(L({'msas.feedCollapsed':'0',[Core.KEY]:'{bad'}).status,'corrupt');
const broken={getItem(){throw new Error('SecurityError');},length:0,key(){return null;}};
assert.equal(Core.load(broken).status,'none','unreadable storage -> defaults, no throw');

// ---- the inline first-paint script mirrors Core (drawTools / advancedPanels), for every case above
const html=fs.readFileSync(path.join(root,'static/index.html'),'utf8');
const inline=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]).find(s=>s.includes('data-hide-draw'));
assert(inline,'first-paint script present');
function firstPaint(init){
 const attrs=new Set(),s=store(init);
 vm.runInNewContext(inline,{localStorage:s,document:{documentElement:{setAttribute:a=>attrs.add(a)}}});
 return {draw:!attrs.has('data-hide-draw'),adv:!attrs.has('data-hide-adv')};
}
const scenarios=[...cases.map(c=>({[Core.KEY]:c[1]})).filter(o=>o[Core.KEY]!==null&&o[Core.KEY]!==''),{},{'msas.feedCollapsed':'1'},{'msas-ui-language':'en'},
 {'msas.drawings.v1:x':'[]'},{'msas.feedCollapsed':'1','msas.prefs.seen':'2'}];
for(const init of scenarios){
 const r=Core.load(store(init)),want=Core.effective(r.explicit),got=firstPaint(init);
 assert.deepEqual(got,{draw:want.drawTools,adv:want.advancedPanels},'first paint differs from MSASPrefsCore for '+JSON.stringify(init));
}
assert.deepEqual(firstPaint({}),{draw:false,adv:false},'clean profile first paint = compact');
// storage that throws: compact (hidden) as in Core
const attrs=new Set();
vm.runInNewContext(inline,{localStorage:{getItem(){throw new Error('x');}},document:{documentElement:{setAttribute:a=>attrs.add(a)}}});
assert(attrs.has('data-hide-draw')&&attrs.has('data-hide-adv'));

// ---- locale: every new settings string exists in EN and VI
for(const k of ['viewPreset','presetCompact','presetFull','presetNote']){
 assert(typeof I.UI.en[k]==='string'&&I.UI.en[k].length>2,'EN '+k);
 assert(typeof I.UI.vi[k]==='string'&&I.UI.vi[k].length>2,'VI '+k);
 assert(!/[À-ỹ]/.test(I.UI.en[k]),'EN '+k+' has Vietnamese text');
 assert(/[À-ỹ]/.test(I.UI.vi[k]),'VI '+k+' is not translated');
}
console.log('PASS display preferences v2: '+cases.length+' migration cases, install detection, first-paint parity ('+scenarios.length+' scenarios), EN/VI');
