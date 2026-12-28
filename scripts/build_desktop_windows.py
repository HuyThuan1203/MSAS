#!/usr/bin/env python3
"""Windows x64 desktop build (version from the VERSION file). Build-only file, not distributed."""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "1b28dea0e713c5f325a538b6ecf998a7483b6dd4"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
WORK = Path(os.environ.get("MSAS_DESKTOP_WORK") or ROOT / "desktop-build-work")   # generated, never committed
STAGE = WORK / "stage"
RELEASE = ROOT / "desktop-release"
QJS_URL = "https://github.com/quickjs-ng/quickjs/releases/download/v0.18.0/qjs-windows-x86_64.exe"
QJS_SHA = "ff03398d74ea6e6bd3a8e58058f7003225abcac229d7d57775b7aaae812a49c7"
BASE_JS = """const E=globalThis.MarketStructureEngine,A=globalThis.AdvancedStructureEngine;
function calculate(q) {
 const {candles,end}=q;
 if(!Array.isArray(candles)||!Number.isInteger(end)||end!==candles.length-1||end<0||candles.length>25000)throw Error('Invalid closed prefix');
 const result=E.analyzePrefix(candles,end);
 const advanced=A.analyzeAdvancedPrefix(candles,end,result,q.policy);
 result.advanced=advanced;
 result.events=[...result.events,...advanced.events].sort((a,b)=>a.at-b.at);
 return result;
}
"""
# QuickJS std I/O tail of the persistent session (engine_worker/desktop_session.js has the protocol).
SESSION_TAIL = """import * as std from 'qjs:std';
for(let line;(line=std.in.getline())!==null;){
 if(!line.trim())continue;
 const r=globalThis.MSASNativeSession.processLine(line);
 std.out.puts(r[0]+'\\n'+r[1]+'\\n');std.out.flush();
}
"""
# Page side of the desktop engine (replaces studio.js getAnalysis in the STAGED copy only).
# Asynchronous: no blocking request; one request in flight per page; presentation requests coalesce
# (only the newest wanted index is sent); closed-candle mutations are derived from `candles` itself
# (open / append / rebase from the first changed candle) so none can be lost. A reply is used only if
# its session and request id match and the closed prefix it was computed from is still identical.
BRIDGE = """/*MSAS native bridge (G5): persistent native engine session, asynchronous*/
const NB=(()=>{
 const PAGE=((window.crypto&&crypto.randomUUID)?crypto.randomUUID():Math.random().toString(36).slice(2))+'-'+Date.now().toString(36);
 let seq=0,rid=0,S=null,inflight=null,want=null,backoff=0,timer=null,shownError=false,resyncs=0;
 /*Feedback 3: the MSS pullback policy (studio.js structPolicy) belongs to the session. A different policy is a new session revision (a full `open`),
   never an append / rebase, and every request carries it, so the native side refuses (STALE) any result computed under another policy.*/
 const polKey=()=>{const p=structPolicy();return p?p.deltaMin+'/'+p.deltaMax:'default';};
 const st={sent:0,ok:0,late:0,resync:0,superseded:0,errors:0,bytes:0,rt:[],parse:[],paint:[],native:[],painted:[]};
 const rec=(a,v)=>{a.push(v);if(a.length>512)a.shift();};
 /*nbRebuild*/function nbRebuild(e,base,rows){
  const r=e.result;
  for(const k of Object.keys(e.delta||{})){
   const p=k.split('.'),name=p[p.length-1],dst=p.length===1?r:r.advanced,src=p.length===1?base:base.advanced;
   dst[name]=src[name].slice(0,e.delta[k]).concat(dst[name]);
  }
  r.candles=rows.slice(0,e.index+1);r.path=r.confirmed;
  return r;
 }/*end nbRebuild*/
 const EMPTY=()=>({pending:true,candles:[],zones:[],insideByIndex:[],swings:[],path:[],confirmed:[],accepted:[],events:[],trend:'unknown',reason:'',
  summary:{raw:0,insideRejected:0,ambiguous:0,superseded:0,ignored:0,isbRejected:0,confirmed:0,pending:0,insideCandles:0},lastH:null,lastL:null,end:-1,
  advanced:{end:-1,external:{trend:'unknown',phase:'uninitialized',majorHigh:null,majorLow:null,breakAt:null,breakLevel:null,pullback:null},
   internal:{trend:'unknown',phase:'uninitialized',internalHigh:null,internalLow:null,protectedHigh:null,protectedLow:null,pendingDirection:null,pendingBreakAt:null,confirmed:false},
   mss:{tolerance:0,last:null,lastWeak:null,pending:null},cisd:{reference:null,last:null},events:[],roleChanges:[],fvgs:[],acceptedCount:0,policy:{}}});
 const lineage=()=>{const m=(datasetDetails&&datasetDetails.meta)||{};return String(m.lineage_id||m.series_key||datasetId||'');};
 const lensOf=r=>({'events':r.events.length,'advanced.events':r.advanced.events.length,'advanced.roleChanges':r.advanced.roleChanges.length,'advanced.fvgs':r.advanced.fvgs.length});
 function plan(){
  if(!S||S.arr!==candles||S.lineage!==lineage())S={session:PAGE+':'+(++seq),arr:candles,lineage:lineage(),revision:0,acked:null,pol:polKey()};
  if(S.pol!==polKey()){S.acked=null;S.pol=polKey();}   // policy changed: the native session is re-opened under the new policy, at a higher revision
  if(!S.acked)return {op:'open',candles:candles.slice()};
  const a=S.acked,n=Math.min(a.length,candles.length);let d=0;while(d<n&&a[d]===candles[d])d++;
  if(d===a.length&&d===candles.length)return null;
  if(d===a.length)return {op:'append',base:d,candles:candles.slice(d)};
  return {op:'rebase',from:d,candles:candles.slice(d)};
 }
 function put(i,r){cache.set(i,r);if(cache.size>(liveMode?4:140))cache.delete(cache.keys().next().value);}
 function fail(msg){
  st.errors++;if(S)S.acked=null;
  setError('MSAS native engine unavailable ('+msg+')');shownError=true;stop();
  backoff=Math.min(4000,backoff?backoff*2:250);
  timer=setTimeout(()=>{timer=null;pump();},backoff);
 }
 function pump(){
  if(inflight||timer||want===null||!candles.length)return;
  const i=Math.min(want,candles.length-1);
  if(cache.has(i)){want=null;return;}
  const sync=plan();let b=-1;
  for(const k of cache.keys())if(k<i&&k>b)b=k;
  const baseResult=b>=0?cache.get(b):null,rev=sync?S.revision+1:S.revision;
  const sent={id:++rid,session:S.session,snap:candles.slice(),sync,rev,i,base:b,baseResult,pol:S.pol,t0:performance.now()};
  inflight=sent;st.sent++;
  const body={request_id:sent.id,session:S.session,lineage:S.lineage,revision:rev,sync,policy:structPolicy(),
   analyze:{index:i,count:playing&&!liveMode?Math.min(8,candles.length-i):1,view:'ui',base:baseResult?{index:b,lens:lensOf(baseResult)}:null}};
  fetch('/api/desktop/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
   .then(r=>r.text().then(t=>done(sent,r.status,t)),err=>done(sent,0,String(err&&err.message||err)));
 }
 function done(sent,status,text){
  inflight=null;const t1=performance.now();
  if(sent.id!==rid||!S||sent.session!==S.session||sent.pol!==polKey()){st.late++;return pump();}   // late, or computed under a policy that is no longer the chosen one
  let reply=null;try{reply=JSON.parse(text);}catch(_){}
  const t2=performance.now();st.bytes+=text.length;
  if(!reply||reply.session!==sent.session||reply.request_id!==sent.id)return fail(status||'network');
  if(!reply.ok){
   if(reply.code==='SUPERSEDED'){st.superseded++;return pump();}
   if(['NOT_OPEN','STALE','NOT_NEXT','BAD_INDEX'].includes(reply.code)&&++resyncs<=3){S.acked=null;st.resync++;return pump();}
   return fail(reply.code||status);
  }
  backoff=0;resyncs=0;if(shownError){setError('');shownError=false;}
  if(sent.sync){S.revision=sent.rev;S.acked=sent.snap;}
  const lim=Math.min(sent.i+reply.entries.length,candles.length);let d=0;
  while(d<lim&&candles[d]===sent.snap[d])d++;
  let prev=sent.baseResult,prevI=sent.base,show=false;
  for(const e of reply.entries){
   if(e.base!==prevI||e.index>=d)break;
   const r=nbRebuild(e,prev,sent.snap);prev=r;prevI=e.index;
   put(e.index,r);if(e.index===current)show=true;
  }
  st.ok++;rec(st.rt,t1-sent.t0);rec(st.parse,t2-t1);if(reply.native_ms!=null)rec(st.native,reply.native_ms);
  if(show){analysis=cache.get(current);transition=null;updateTop();updateFeed(false);schedule();
   const at=current;requestAnimationFrame(()=>{const t=performance.now();rec(st.paint,t-sent.t0);st.painted.push([at,performance.timeOrigin+t]);if(st.painted.length>64)st.painted.shift();});}
  if(want!==null&&cache.has(Math.min(want,candles.length-1)))want=null;
  pump();
 }
 const pct=(a,q)=>{if(!a.length)return null;const s=[...a].sort((x,y)=>x-y);return +s[Math.min(s.length-1,Math.floor(q*(s.length-1)))].toFixed(3);};
 return {request(i){want=i;pump();let b=-1;for(const k of cache.keys())if(k<=i&&k>b)b=k;return b>=0?cache.get(b):EMPTY();},
  stats(){const o={...st,painted:st.painted.slice(),inflight:!!inflight,session:S&&S.session,revision:S&&S.revision};
   for(const k of ['rt','parse','paint','native']){o[k+'_p50']=pct(st[k],.5);o[k+'_p95']=pct(st[k],.95);o[k+'_n']=st[k].length;delete o[k];}return o;}};
})();
window.MSASNativeBridge={stats:()=>NB.stats()};
function getAnalysis(i){
 if(cache.has(i))return cache.get(i);
 return NB.request(i);
}
"""
ENTRY = r'''from __future__ import annotations
import argparse, os, sys
from pathlib import Path

HOME = Path(os.environ["LOCALAPPDATA"]) / "MSAS"
BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
ENGINE = [str(BUNDLE / "msas_engine.exe")]

def main():
    ap=argparse.ArgumentParser()
    m=ap.add_mutually_exclusive_group()
    m.add_argument("--self-test",type=Path,help="Lifecycle self-test JSON report (replay, no network)")
    m.add_argument("--live-test",type=Path,help="Lifecycle self-test with the offline simulated feed")
    m.add_argument("--replay",action="store_true",help="Disable live network explicitly")
    a=ap.parse_args()
    report=a.self_test or a.live_test
    home=HOME if not report else report.resolve().parent/("smoke-"+report.stem)
    home.mkdir(parents=True,exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log=(home/"desktop.log").open("a",encoding="utf-8",buffering=1)
        sys.stdout=log;sys.stderr=log
    import desktop_service as D
    if report:
        D.run_self_test(BUNDLE,home,ENGINE,report,mode="simulated" if a.live_test else "replay")
        return
    svc=D.DesktopService(BUNDLE,home,ENGINE,mode="replay" if a.replay else "gui")
    try:
        url=svc.start()
    except D.AlreadyRunning:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,"MSAS is already running.","MSAS",0x40)
        return
    try:
        import webview
        webview.create_window("MSAS "+svc.version,url,width=1440,height=900,min_size=(900,560))
        webview.start(gui="edgechromium",debug=False,private_mode=False,storage_path=str(home/"webview"))
    finally:
        svc.stop()

if __name__=="__main__":
    try: main()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        if sys.platform=="win32" and "--self-test" not in sys.argv and "--live-test" not in sys.argv:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,str(exc),"MSAS startup error",0x10)
        raise
'''
INNO = r'''[Setup]
AppId=MSAS.Desktop
AppName=MSAS
AppVersion=@VERSION@
VersionInfoVersion=@NUMERIC@
DefaultDirName={localappdata}\Programs\MSAS
DefaultGroupName=MSAS
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=desktop-release
OutputBaseFilename=MSAS_@VERSION@_Setup_x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\MSAS.exe
CloseApplications=yes
[Files]
Source: "@DIST@\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\MSAS"; Filename: "{app}\MSAS.exe"
Name: "{autodesktop}\MSAS"; Filename: "{app}\MSAS.exe"
[Run]
Filename: "{app}\MSAS.exe"; Description: "Launch MSAS"; Flags: nowait postinstall skipifsilent
'''
def run(args, **kw):
    print("+",str(args[0])," ".join(map(str,args[1:4])),flush=True)
    return subprocess.run(list(map(str,args)),check=True,**kw)

def write_build_info(stage, arch):
    """BUILD_INFO.json (commit, dirty flag, arch, UTC time) shipped inside the app and shown by /api/health."""
    import datetime
    git=lambda *a: subprocess.check_output(["git",*a],cwd=ROOT,text=True).strip()
    info={"commit":git("rev-parse","HEAD"),"dirty":bool(git("status","--porcelain","--untracked-files=no")),"arch":arch,
          "built_utc":datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    (stage/"BUILD_INFO.json").write_text(json.dumps(info,indent=1),encoding="utf-8")
    return info

def stage_payload(destination):
    destination.mkdir(parents=True)
    static=destination/"static";static.mkdir()
    for name in ("chart-theme.js","i18n.js","reversal_projection.js","fvg_projection.js","chart_labels.js","resample.js","market_time.js","sessions.js","layout.js","layout.css","live_controller.js","drawing_core.js","drawings.js","drawings.css","settings.js","notify_panel.js","help.js","help.css","help_catalog.js","news_catalog.js","news.js","news.css","studio.css","index.html","studio.js"):
        shutil.copy2(ROOT/"static"/name,static/name)
    html=(static/"index.html").read_text("utf-8")
    for name in ("engine.js","advanced_engine.js"):
        marker='<script defer="" src="/'+name+'"></script>'
        assert html.count(marker)==1,name
        html=html.replace(marker,"")
    (static/"index.html").write_text(html,encoding="utf-8")
    js=(static/"studio.js").read_text("utf-8")
    for marker in ("const E=window.MarketStructureEngine;\n","const ADV=window.AdvancedStructureEngine;\n"):
        assert js.count(marker)==1
        js=js.replace(marker,"")
    start=js.index("function getAnalysis(i){")
    end=js.index("function setError(",start)
    cut=js[start:end]
    js=js[:start]+BRIDGE+js[end:]
    # A helper defined inside the replaced part would be missing in the desktop page only (1.2.0: `runs`, the live chart stayed empty).
    lost=[n for n in re.findall(r"^(?:async )?(?:function|const|let|class) (\w+)",cut,re.M) if n!="getAnalysis" and re.search(r"(?<![\w.$])"+n+r"\b",js)]
    assert not lost,f"defined between getAnalysis and setError but used elsewhere: {lost}"
    # Live head: the browser has no JS engine here, so the head is the native
    # cold prefix (same result the incremental stream is tested to equal).
    # Live opens at the head. Avoid starting an extra native engine for bar zero.
    for old,new in (("current=0;analysis=getAnalysis(0);","current=liveMode?initialIndex:0;analysis=getAnalysis(current);"),
                    ("stream=ADV.createStream(structPolicy());\n for(const candle of candles)stream.append(candle);\n headAnalysis=stream.current();\n",""),
                    ("headAnalysis=stream.append(c);","headAnalysis=null;")):
        assert js.count(old)==1,old
        js=js.replace(old,new)
    for name in ("ADV.","E.analyzePrefix","window.AdvancedStructureEngine","window.MarketStructureEngine"):
        assert name not in js,name+" left in staged studio.js"
    (static/"studio.js").write_text(js,encoding="utf-8")
    samples=destination/"samples"
    for name in ("BTCUSD_M15_sample.csv","XAUUSD_M15_10Hours.csv",
                 "raw/BTCUSD_M15_12h_2025-06-18_UTC.csv","raw/XAUUSD_M15_12h_2025-06-18_UTC.csv"):
        dest=samples/name;dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/"samples"/name,dest)
    shutil.copy2(ROOT/"VERSION",destination/"VERSION")

def stage():
    stage_payload(STAGE)
    write_build_info(STAGE,"x64")
    (STAGE/"desktop_entry.py").write_text(ENTRY,encoding="utf-8")
    (ROOT/"desktop-build.iss").write_text(INNO.replace("@DIST@",str(WORK/"dist"/"MSAS")).replace("@VERSION@",VERSION).replace("@NUMERIC@",".".join((VERSION.split("-")[0].split(".")+["0"]*4)[:4])),encoding="utf-8")

def stage_plugins(stage: Path) -> Path:
    """Clean copy of plugins/builtin. The git-ignored __pycache__/*.pyc in the source tree embed the build host's absolute
    paths (G10 finding), so they must never be bundled."""
    dest = stage / "plugins_builtin"
    shutil.copytree(ROOT / "plugins" / "builtin", dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    return dest

def assert_no_build_paths(payload: Path) -> None:
    """Fail the build when a loose payload file carries the build host's checkout path (compiled code cannot be scanned here)."""
    needles = [str(ROOT).encode("utf-8"), str(ROOT).replace("\\", "/").encode("utf-8")]
    hits = [str(p.relative_to(payload)) for p in payload.rglob("*")
            if p.is_file() and p.suffix.lower() not in (".exe", ".dll", ".pyd", ".so", ".dylib") and p.stat().st_size < (20 << 20)
            and any(n in p.read_bytes() for n in needles)]
    if hits:
        raise SystemExit("build-host path found in the payload: " + ", ".join(hits[:10]))

CORE = ("static/engine.js","static/advanced_engine.js","engine_worker/desktop_session.js")

def native_source():
    """One ES module: the two frozen engines, the session protocol and the QuickJS std I/O tail."""
    return "\n".join((ROOT/f).read_text("utf-8") for f in CORE)+"\n"+SESSION_TAIL

def fetch_qjs(dest):
    if not dest.is_file():
        urllib.request.urlretrieve(QJS_URL,dest)
    assert hashlib.sha256(dest.read_bytes()).hexdigest()==QJS_SHA,"QuickJS checksum mismatch"
    return dest

def compile_engine(qjs=None,work=WORK,stage_dir=STAGE,license=True):
    qjs=fetch_qjs(Path(qjs) if qjs else work/"qjs.exe")
    source=work/"compile-only.mjs"
    source.write_text(native_source(),encoding="utf-8")
    engine=stage_dir/"msas_engine.exe"
    run([qjs,"-c",source,"-o",engine])
    raw=engine.read_bytes()
    assert raw[:2]==b"MZ" and b"quickjs2" in raw[-12:]
    for f in CORE:
        # Reject exact raw source embedded in the distribution. Bytecode is still reversible.
        assert (ROOT/f).read_text("utf-8").encode("utf-8") not in raw,f
    if license:
        urllib.request.urlretrieve("https://raw.githubusercontent.com/quickjs-ng/quickjs/v0.18.0/LICENSE",stage_dir/"QUICKJS-LICENSE.txt")
    return engine

def parity(engine, work=WORK, stage_dir=STAGE, release=RELEASE):
    """Persistent native session == Node cold analysis at every prefix (4 approved datasets, revisions,
    16 synthetic sets): replay forward/backward, live appends, corrections, crash-free reuse."""
    report=release/"engine-parity.json"
    run(["node",ROOT/"tests"/"test_v71_desktop_parity.js","--engine",engine,"--report",report],timeout=900)
    result=json.loads(report.read_text("utf-8"))
    assert result["status"]=="PASS",result
    result.update(baseline=BASELINE,engine_build="QuickJS-NG 0.18.0 bytecode (persistent session)")
    report.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(result,flush=True)

def main():
    if sys.platform!="win32" or sys.maxsize<2**32: raise SystemExit("Windows x64 builder required")
    for path in (WORK,RELEASE):
        if path.exists(): raise SystemExit("Remove previous generated build directory explicitly: "+str(path))
        path.mkdir()
    # engine.js stays frozen at the baseline. advanced_engine.js changed on purpose in Feedback 3 (Inside Bar gate + pullback filter, v7.2):
    # it is no longer pinned to the old commit; parity() below proves the native build equals the Node engine at every prefix.
    run(["git","diff","--exit-code",BASELINE,"--","static/engine.js"],cwd=ROOT)
    stage()
    engine=compile_engine()
    parity(engine)
    run([sys.executable,"-m","PyInstaller","--noconfirm","--clean","--windowed","--onedir","--name","MSAS",
         "--distpath",WORK/"dist","--workpath",WORK/"pyinstaller","--specpath",WORK,
         "--paths",ROOT,"--paths",ROOT/"app","--hidden-import","server","--hidden-import","importer","--hidden-import","desktop_service",
         "--collect-submodules","market_gateway","--collect-submodules","engine_worker","--collect-submodules","plugins","--collect-all","webview",
         "--add-data",str(stage_plugins(STAGE))+";plugins/builtin","--add-data",str(ROOT/"plugins"/"manifest.schema.json")+";plugins",
         "--add-data",str(ROOT/"market_gateway"/"db"/"migrations")+";market_gateway/db/migrations","--add-data",str(ROOT/"VERSION")+";.","--add-data",str(STAGE/"BUILD_INFO.json")+";.",
         "--add-data",str(STAGE/"static")+";static","--add-data",str(STAGE/"samples")+";samples",
         "--add-binary",str(engine)+";.","--add-data",str(STAGE/"QUICKJS-LICENSE.txt")+";.",
         STAGE/"desktop_entry.py"],cwd=ROOT)
    dist=WORK/"dist"/"MSAS"
    assert_no_build_paths(dist)
    assert not any(p.name in ("engine.js","advanced_engine.js","desktop_session.js","worker.js","MSAS_Standalone_Offline.html") for p in dist.rglob("*"))
    for test in ("self-test","live-test"):
        smoke=RELEASE/f"packaged-{test}.json"
        run([dist/"MSAS.exe","--"+test,smoke],timeout=180,cwd=ROOT)
        assert json.loads(smoke.read_text("utf-8"))["status"]=="PASS"
        shutil.rmtree(RELEASE/("smoke-"+smoke.stem),ignore_errors=True)
    candidates=[os.environ.get("MSAS_ISCC",""),
                str(Path(os.environ.get("ProgramFiles(x86)",r"C:\Program Files (x86)"))/"Inno Setup 6"/"ISCC.exe"),
                str(Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"Inno Setup 6"/"ISCC.exe"),
                str(Path(os.environ.get("LOCALAPPDATA",""))/"Programs"/"Inno Setup 6"/"ISCC.exe")]
    iscc=next((Path(c) for c in candidates if c and Path(c).is_file()),None)
    assert iscc,"Inno Setup 6 ISCC.exe not found; set MSAS_ISCC to its full path"
    run([iscc,ROOT/"desktop-build.iss"],cwd=ROOT)
    setup=RELEASE/f"MSAS_{VERSION}_Setup_x64.exe"
    assert setup.is_file() and setup.read_bytes()[:2]==b"MZ"
    (RELEASE/"SHA256SUMS.txt").write_text(hashlib.sha256(setup.read_bytes()).hexdigest()+"  "+setup.name+"\n",encoding="ascii")
    (RELEASE/"STATUS.txt").write_text("Windows x64 candidate; persistent native session parity and packaged lifecycle self-tests (replay + simulated live) passed. Unsigned. WebView2 GUI, clean-machine install, real exchange connectivity and updater NOT VERIFIED. Requires Edge WebView2 runtime. Native executable contains recoverable bytecode, not machine-code algorithm. No public release.\\n",encoding="utf-8")
    print("BUILT",setup,flush=True)
if __name__=="__main__":
    main()
