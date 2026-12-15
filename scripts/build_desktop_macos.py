#!/usr/bin/env python3
"""Build and exercise both the native engine and a drag-to-Applications DMG."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from build_desktop_windows import BASE_JS, BASELINE, NATIVE_TAIL, ROOT, parity, run, stage_payload

QUICKJS_COMMIT = "d7215b0ad3fc2c562e8317fd9bca058fd4863804"
VERSION = "7.0.0"
RELEASE_VERSION = "7.0.0-rc.1"
SOURCE_COMMIT = "bf10deba08134c9faa4eb8244a67c21738c0a917"
MIN_MACOS = "13.0"


def target_arches(arch: str) -> tuple[str, ...]:
    return ("x86_64", "arm64") if arch == "universal2" else (arch,)


def compile_native(work: Path, stage: Path, arch: str) -> Path:
    source = work / "quickjs"
    build = work / "quickjs-build"
    run(["git", "init", "--quiet", source])
    run(["git", "-C", source, "fetch", "--depth=1", "https://github.com/quickjs-ng/quickjs.git", QUICKJS_COMMIT])
    run(["git", "-C", source, "checkout", "--quiet", "--detach", "FETCH_HEAD"])
    arches = target_arches(arch)
    run(["cmake", "-S", source, "-B", build, "-DCMAKE_BUILD_TYPE=Release", "-DQJS_BUILD_LIBC=ON",
         "-DCMAKE_OSX_ARCHITECTURES=" + ";".join(arches)])
    run(["cmake", "--build", build, "--config", "Release", "--target", "qjsc", "--parallel", "3"])

    sources = [(ROOT / "static" / name).read_text("utf-8") for name in ("engine.js", "advanced_engine.js")]
    module = work / "compile-only.mjs"
    module.write_text("\n".join([*sources, BASE_JS, NATIVE_TAIL]), encoding="utf-8")
    generated = work / "msas_engine.c"
    run([build / "qjsc", "-e", "-s", "-s", "-n", "msas_engine", "-o", generated, module])
    engine = stage / "msas_engine"
    compiler_arches = [value for target in arches for value in ("-arch", target)]
    run(["cc", *compiler_arches, "-Os", "-I", source, generated, build / "libqjs.a",
         "-lm", "-lpthread", "-o", engine])
    subprocess.run(["strip", "-x" if sys.platform == "darwin" else "--strip-all", engine], check=True)
    binary = engine.read_bytes()
    assert all(js.encode("utf-8") not in binary for js in sources)
    shutil.copy2(source / "LICENSE", stage / "QUICKJS-LICENSE.txt")
    return engine


def bundle_app(work: Path, stage: Path, engine: Path, arch: str) -> Path:
    run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", "MSAS", "--osx-bundle-identifier", "com.msas.desktop",
        "--target-architecture", arch,
        "--distpath", work / "dist", "--workpath", work / "pyinstaller", "--specpath", work,
        "--paths", ROOT, "--paths", ROOT / "app",
        "--collect-all", "webview", "--collect-data", "certifi",
        "--collect-submodules", "market_gateway",
        "--add-data", f"{ROOT / 'market_gateway' / 'db' / 'migrations'}:market_gateway/db/migrations",
        "--add-data", f"{stage / 'static'}:static", "--add-data", f"{stage / 'samples'}:samples",
        "--add-binary", f"{engine}:.", "--add-data", f"{stage / 'QUICKJS-LICENSE.txt'}:.",
        ROOT / "scripts" / "desktop_macos_entry.py",
    ], cwd=ROOT)
    app = work / "dist" / "MSAS.app"
    info = app / "Contents" / "Info.plist"
    with info.open("rb") as stream:
        metadata = plistlib.load(stream)
    metadata.update(
        CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION,
        LSMinimumSystemVersion=MIN_MACOS, NSHighResolutionCapable=True,
        NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
    )
    with info.open("wb") as stream:
        plistlib.dump(metadata, stream)
    assert not any(
        p.name in {"engine.js", "advanced_engine.js", "MSAS_Standalone_Offline.html"}
        for p in app.rglob("*")
    )
    # PyInstaller already signs the nested Mach-O files. Updating Info.plist
    # invalidates the outer seal, so re-sign the app and verify recursively.
    run(["codesign", "--force", "--sign", "-", app])
    run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", app])
    for path in (app / "Contents" / "MacOS" / "MSAS", app / "Contents" / "Frameworks" / "msas_engine"):
        run(["lipo", path, "-verify_arch", *target_arches(arch)])
    return app


def create_and_test_dmg(app: Path, work: Path, release: Path, arch: str) -> Path:
    staging = work / "image"
    staging.mkdir()
    run(["ditto", app, staging / app.name])
    (staging / "Applications").symlink_to("/Applications")
    (staging / "Install.txt").write_text(
        f"MSAS {RELEASE_VERSION} for macOS {MIN_MACOS}+ ({arch})\n\n"
        "Drag MSAS to Applications, then open MSAS from Applications.\n"
        "Python, the chart analysis engine and desktop dependencies are included.\n"
        "V7 desktop candidate: WebSocket gateway, gap recovery, settings and optional SQLite.\n"
        "Server-side Node engine, Telegram/APNs and plugin lifecycle require the separate service; not included in this desktop candidate.\n"
        "The chart uses the existing native prefix bridge; desktop latency is not certified against browser benchmarks.\n"
        "Live mode starts with BTCUSDT M15. Public market endpoints require internet access.\n"
        "App data and logs: ~/Library/Application Support/MSAS/\n\n"
        "This build has an ad-hoc signature and no Apple notarization. "
        "Gatekeeper may require a per-app approval in Privacy & Security.\n",
        encoding="utf-8",
    )
    dmg = release / f"MSAS_{RELEASE_VERSION}_macOS_{arch}.dmg"
    run(["hdiutil", "create", "-fs", "HFS+", "-format", "UDZO",
         "-volname", f"MSAS {VERSION}", "-srcfolder", staging, dmg])
    run(["hdiutil", "verify", dmg])
    mount = work / "mounted"
    run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, dmg])
    try:
        assert (mount / "Applications").readlink() == Path("/Applications")
        installed = work / "Installed Apps" / app.name
        installed.parent.mkdir()
        run(["ditto", mount / app.name, installed])
        run(["codesign", "--verify", "--deep", "--strict", installed])
        binary = installed / "Contents" / "MacOS" / "MSAS"
        for test in ("self-test", "live-test", "gui-test", "provider-test"):
            report = release / f"{test}.json"
            try:
                run([binary, f"--{test}", report], timeout=100)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                log = release / f"smoke-{test}" / "desktop.log"
                if log.exists():
                    print(log.read_text(encoding="utf-8"), flush=True)
                raise
            result = json.loads(report.read_text(encoding="utf-8"))
            assert result["status"] == "PASS" or (test == "provider-test" and result["status"] == "UNVERIFIED")
            print(f"{test}: {result}", flush=True)
            shutil.rmtree(release / f"smoke-{test}")
    finally:
        run(["hdiutil", "detach", mount])
    return dmg


def main() -> None:
    host_arch = platform.machine()
    if sys.platform != "darwin" or host_arch not in ("arm64", "x86_64"):
        raise SystemExit("Build on a native arm64 or x86_64 Mac with Xcode Command Line Tools.")
    arch = os.environ.get("MSAS_MACOS_ARCH", host_arch)
    if arch not in (host_arch, "universal2"):
        raise SystemExit(f"Unsupported build architecture {arch} on {host_arch}")
    os.environ["MACOSX_DEPLOYMENT_TARGET"] = MIN_MACOS
    release = ROOT / "desktop-macos-release"
    release.mkdir()
    run(["git", "diff", "--exit-code", BASELINE, "--", "static/engine.js", "static/advanced_engine.js"], cwd=ROOT)
    with tempfile.TemporaryDirectory(prefix="msas-macos-") as directory:
        work = Path(directory)
        stage = work / "stage"
        stage_payload(stage)
        engine = compile_native(work, stage, arch)
        parity(engine, work, stage, release)
        app = bundle_app(work, stage, engine, arch)
        dmg = create_and_test_dmg(app, work, release, arch)
        (release / "BUILD_MANIFEST.json").write_text(json.dumps({
            "version": RELEASE_VERSION, "source_commit": SOURCE_COMMIT,
            "build_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "architecture": arch, "minimum_macos": MIN_MACOS,
            "scope": "V7 desktop candidate; server-side Node engine, Telegram/APNs and plugin lifecycle excluded",
            "signing": "ad-hoc; not notarized", "desktop_latency": "not certified",
        }, indent=2), encoding="utf-8")
        (release / "SHA256SUMS.txt").write_text(
            hashlib.sha256(dmg.read_bytes()).hexdigest() + f"  {dmg.name}\n", encoding="ascii",
        )


if __name__ == "__main__":
    main()
