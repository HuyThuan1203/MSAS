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

const COMPACT={mhml:true,internal:false,fvg:false,fvgZones:false,inside:false,raw:false,reversal:true,sessions:true,volume:false,priceLabels:true,drawTools:false,advancedPanels:false};
const V7={mhml:true,internal:true,fvg:true,fvgZones:false,inside:true,raw:false,reversal:true,sessions:true,volume:false,priceLabels:true,drawTools:true,advancedPanels:true};
assert.deepEqual({...Core.DEFAULTS},COMPACT,'first-install defaults are the compact view');
// UI-04: the Structure feature (swings / zigzag / HH-HL-LH-LL) is gone from the schema; the engine still computes the swings.
assert(!Core.KEYS.includes('swings')&&!('swings' in Core.DEFAULTS)&&!('swings' in Core.LEGACY_DEFAULTS),'the removed swings key is not part of the schema');
assert.deepEqual({...Core.LEGACY_DEFAULTS},V7,'LEGACY_DEFAULTS is what V7 (schema 1) showed');
assert.equal(Core.SCHEMA,3);
assert.equal(Core.KEY,'msas.prefs.v1','the storage key never moves (older builds and the first-paint script read it)');
assert(Object.isFrozen(Core.DEFAULTS)&&Object.isFrozen(Core.LEGACY_DEFAULTS));
// compact: Main levels + S+ only; every advanced layer opt-in
for(const k of ['internal','inside','fvg','fvgZones','raw','volume','drawTools','advancedPanels'])assert.equal(Core.DEFAULTS[k],false,k+' must be opt-in');
// Owner decision (feedback UI-05 / LOG-01): ONE active Major reversal annotation (MSS S+ / CISD B) is on the chart by default; the old
// per-kind layers S+ / C / B are gone from the schema (C lives in the audit list only).
assert.equal(Core.DEFAULTS.reversal,true,'the reversal layer is ON in the compact default');
for(const k of ['major_reversal','mss_weak','cisd']){assert(!Core.KEYS.includes(k)&&!(k in Core.DEFAULTS)&&!(k in Core.LEGACY_DEFAULTS),k+' is not part of the schema');}
for(const k of ['mhml','reversal','sessions','priceLabels'])assert.equal(Core.DEFAULTS[k],true,k);

const oldV7=o=>{const x={...V7};delete x.reversal;return {...x,...o};};   // a schema-1 file: no `reversal` key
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
 ['v2 only explicit choices (read as before, no legacy defaults merged)',JSON.stringify({v:2,layers:{internal:true}}),{...COMPACT,internal:true},'migrated'],
 ['v2 empty',JSON.stringify({v:2,layers:{}}),COMPACT,'migrated'],
 ['v2 junk ignored',JSON.stringify({v:2,layers:{mhml:'yes',volume:1,bogus:true,inside:true,raw:null}}),{...COMPACT,inside:true},'migrated'],
 ['v3 only explicit choices',JSON.stringify({v:3,layers:{internal:true}}),{...COMPACT,internal:true},'ok'],
 ['v3 empty',JSON.stringify({v:3,layers:{}}),COMPACT,'ok'],
 ['v3 reversal off',JSON.stringify({v:3,layers:{reversal:false}}),{...COMPACT,reversal:false},'ok'],
 // UI-05: the three old reversal layers (S+, C, B) fold into the single `reversal` layer; the old keys load and are dropped
 ['v2 S+ off, C on, B on -> reversal stays ON (B is a slot kind)',JSON.stringify({v:2,layers:{major_reversal:false,mss_weak:true,cisd:true}}),COMPACT,'migrated'],
 ['v2 S+ on, B off -> reversal ON',JSON.stringify({v:2,layers:{major_reversal:true,cisd:false}}),COMPACT,'migrated'],
 ['v2 S+ off and B off -> reversal OFF (the user hid the on-chart reversal)',JSON.stringify({v:2,layers:{major_reversal:false,cisd:false,volume:true}}),{...COMPACT,reversal:false,volume:true},'migrated'],
 ['v2 only S+ stored false, B never hidden -> reversal stays ON',JSON.stringify({v:2,layers:{major_reversal:false}}),COMPACT,'migrated'],
 ['v2 C off only -> reversal ON (C never owned the slot)',JSON.stringify({v:2,layers:{mss_weak:false}}),COMPACT,'migrated'],
 ['v2 an explicit new key beats the old ones',JSON.stringify({v:2,layers:{reversal:true,major_reversal:false,cisd:false}}),COMPACT,'migrated'],
 ['v1 Full profile with every old key on',JSON.stringify({v:1,layers:oldV7({major_reversal:true,mss_weak:true,cisd:true})}),V7,'migrated'],
 ['v1 with S+ and B off',JSON.stringify({v:1,layers:oldV7({major_reversal:false,mss_weak:true,cisd:false})}),{...V7,reversal:false},'migrated'],
 ['newer schema best-effort, removed key dropped',JSON.stringify({v:7,layers:{swings:true,volume:true,future:true}}),{...COMPACT,volume:true},'newer'],
 ['v2 stored swings and the old reversal keys: all dropped, neighbours kept',JSON.stringify({v:2,layers:{swings:true,major_reversal:false,cisd:false,internal:true}}),{...COMPACT,reversal:false,internal:true},'migrated'],
 ['v1 Full profile that stored swings=true (the removed Structure key) loads; the key is dropped, every other choice kept',JSON.stringify({v:1,layers:{...V7,swings:true,volume:true,mhml:false}}),{...V7,volume:true,mhml:false},'migrated'],
 ['v1 swings=false (user had hidden the zigzag) loads unchanged otherwise',JSON.stringify({v:1,layers:{...V7,swings:false}}),V7,'migrated'],
 ['v2 stored swings choice is ignored, neighbours kept',JSON.stringify({v:2,layers:{swings:true,internal:true}}),{...COMPACT,internal:true},'migrated'],
 ['not json','{not json',COMPACT,'corrupt'],
 ['json string',JSON.stringify('x'),COMPACT,'corrupt'],
 ['json null','null',COMPACT,'corrupt'],
 ['json number','5',COMPACT,'corrupt'],
 ['array','[]',COMPACT,'corrupt'],
 ['layers missing',JSON.stringify({v:2}),COMPACT,'corrupt'],
 ['layers array',JSON.stringify({v:2,layers:[true]}),COMPACT,'corrupt'],
 ['layers string',JSON.stringify({v:2,layers:'x'}),COMPACT,'corrupt'],
 ['v3 layers missing',JSON.stringify({v:3}),COMPACT,'corrupt'],
 ['prototype pollution is inert',JSON.stringify({v:2,layers:{'__proto__':{mhml:false},constructor:{}}}),COMPACT,'migrated'],
];
for(const [name,raw,want,status] of cases){
 assert.equal(Core.parse(raw).status,status,name+' status');
 assert.deepEqual(eff(raw),want,name+' effective layers');
}
assert.equal({}.mhml,undefined,'Object.prototype untouched');
// serialize: only known boolean keys, always the current schema, never the effective defaults
assert.equal(Core.serialize({}),'{"v":3,"layers":{}}');
assert.equal(Core.serialize({volume:true,bogus:true,mhml:'x'}),'{"v":3,"layers":{"volume":true}}');
assert.equal(Core.serialize({swings:true,volume:true}),'{"v":3,"layers":{"volume":true}}','a later change drops the removed key from storage');
assert.equal(Core.serialize({major_reversal:false,mss_weak:true,cisd:false,volume:true}),'{"v":3,"layers":{"volume":true}}','the old reversal keys are dropped from storage on the next write');
// a v1 / v2 -> v3 round trip keeps the visible view exactly
for(const raw of [JSON.stringify({v:1,layers:V7}),JSON.stringify({v:1,layers:{...V7,swings:false}}),JSON.stringify({v:1,layers:{volume:true}}),
  JSON.stringify({v:1,layers:oldV7({major_reversal:false,cisd:false})}),JSON.stringify({v:2,layers:{major_reversal:false,cisd:false,internal:true}}),JSON.stringify({v:2,layers:{internal:true}})]){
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
assert.equal(L({'msas.feedCollapsed':'0',[Core.KEY]:JSON.stringify({v:3,layers:{}})}).status,'ok','stored prefs win over legacy traces');
assert.equal(L({'msas.feedCollapsed':'0',[Core.KEY]:JSON.stringify({v:2,layers:{}})}).status,'migrated','an older stored schema is still stored prefs');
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
// the new strings exist in EN and VI
for(const k of ['lyReversal','toggleReversal']){
 assert(typeof I.UI.en[k]==='string'&&I.UI.en[k].length>2,'EN '+k);
 assert(/[À-ỹ]/.test(I.UI.vi[k]),'VI '+k+' is not translated');
}
console.log('PASS display preferences v3: '+cases.length+' migration cases, install detection, first-paint parity ('+scenarios.length+' scenarios), EN/VI');
