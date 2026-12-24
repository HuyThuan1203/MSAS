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
import time
from pathlib import Path

from build_desktop_windows import BASELINE, CORE, ROOT, assert_no_build_paths, native_source, parity, run, stage_payload, stage_plugins, write_build_info

QUICKJS_COMMIT = "d7215b0ad3fc2c562e8317fd9bca058fd4863804"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
BUNDLE_VERSION = VERSION.split("-")[0]  # CFBundle*Version must be numeric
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

    sources = [(ROOT / name).read_text("utf-8") for name in CORE]
    module = work / "compile-only.mjs"
    module.write_text(native_source(), encoding="utf-8")   # engines + persistent session protocol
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
        "--collect-submodules", "market_gateway", "--collect-submodules", "engine_worker",
        "--collect-submodules", "plugins",
        "--add-data", f"{stage_plugins(stage)}:plugins/builtin",
        "--add-data", f"{ROOT / 'plugins' / 'manifest.schema.json'}:plugins",
        "--hidden-import", "desktop_service",
        "--add-data", f"{ROOT / 'market_gateway' / 'db' / 'migrations'}:market_gateway/db/migrations",
        "--add-data", f"{ROOT / 'VERSION'}:.", "--add-data", f"{stage / 'BUILD_INFO.json'}:.",
        "--add-data", f"{stage / 'static'}:static", "--add-data", f"{stage / 'samples'}:samples",
        "--add-binary", f"{engine}:.", "--add-data", f"{stage / 'QUICKJS-LICENSE.txt'}:.",
        ROOT / "scripts" / "desktop_macos_entry.py",
    ], cwd=ROOT)
    app = work / "dist" / "MSAS.app"
    assert_no_build_paths(app)
    info = app / "Contents" / "Info.plist"
    with info.open("rb") as stream:
        metadata = plistlib.load(stream)
    metadata.update(
        CFBundleShortVersionString=BUNDLE_VERSION, CFBundleVersion=BUNDLE_VERSION, MSASReleaseVersion=VERSION,
        LSMinimumSystemVersion=MIN_MACOS, NSHighResolutionCapable=True,
        NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
    )
    with info.open("wb") as stream:
        plistlib.dump(metadata, stream)
    assert not any(
        p.name in {"engine.js", "advanced_engine.js", "desktop_session.js", "worker.js", "MSAS_Standalone_Offline.html"}
        for p in app.rglob("*")
    )
    # PyInstaller already signs the nested Mach-O files. Updating Info.plist
    # invalidates the outer seal, so re-sign the app and verify recursively.
    run(["codesign", "--force", "--sign", "-", app])
    run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", app])
    for path in (app / "Contents" / "MacOS" / "MSAS", app / "Contents" / "Frameworks" / "msas_engine"):
        run(["lipo", path, "-verify_arch", *target_arches(arch)])
    return app


def create_dmg_with_retry(staging: Path, work: Path, dmg: Path) -> None:
    """Retry only transient DiskImages contention; never accept an unverified image."""
    delays = (5, 10, 20, 30)
    for attempt in range(len(delays) + 1):
        # Each attempt uses a fresh destination so an incomplete image cannot
        # poison the next attempt or appear in the release directory.
        candidate = work / f"candidate-{attempt + 1}.dmg"
        command = ["hdiutil", "create", "-fs", "HFS+", "-format", "UDZO",
                   "-volname", f"MSAS {VERSION}", "-srcfolder", staging, candidate]
        print("+", " ".join(map(str, command)), flush=True)
        result = subprocess.run(list(map(str, command)), capture_output=True, text=True)
        print(result.stdout, end="", flush=True)
        print(result.stderr, end="", file=sys.stderr, flush=True)
        if result.returncode == 0:
            run(["hdiutil", "verify", candidate])
            shutil.move(candidate, dmg)
            return
        candidate.unlink(missing_ok=True)
        busy = "resource busy" in (result.stdout + result.stderr).lower()
        if not busy or attempt == len(delays):
            raise subprocess.CalledProcessError(result.returncode, command, result.stdout, result.stderr)
        delay = delays[attempt]
        print(f"DiskImages resource busy; retrying in {delay}s ({attempt + 1}/{len(delays)})", flush=True)
        time.sleep(delay)


def create_and_test_dmg(app: Path, work: Path, release: Path, arch: str) -> Path:
    staging = work / "image"
    staging.mkdir()
    run(["ditto", app, staging / app.name])
    (staging / "Applications").symlink_to("/Applications")
    (staging / "Install.txt").write_text(
        f"MSAS {VERSION} for macOS {MIN_MACOS}+ ({arch})\n\n"
        "Drag MSAS to Applications, then open MSAS from Applications.\n"
        "Python, the analysis engine and all application dependencies are included.\n"
        "Live mode starts with BTCUSDT M15. Public market endpoints require internet access.\n"
        "App data and logs: ~/Library/Application Support/MSAS/\n\n"
        "This build has an ad-hoc signature and no Apple notarization. "
        "Gatekeeper may require a per-app approval in Privacy & Security.\n",
        encoding="utf-8",
    )
    dmg = release / f"MSAS_{VERSION}_macOS_{arch}.dmg"
    create_dmg_with_retry(staging, work, dmg)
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
    run(["git", "diff", "--exit-code", BASELINE, "--", "static/engine.js"], cwd=ROOT)   # advanced_engine.js changed in Feedback 3 (v7.2); parity() proves the native build equals Node
    with tempfile.TemporaryDirectory(prefix="msas-macos-") as directory:
        work = Path(directory)
        stage = work / "stage"
        stage_payload(stage)
        write_build_info(stage, arch)
        engine = compile_native(work, stage, arch)
        parity(engine, work, stage, release)
        app = bundle_app(work, stage, engine, arch)
        dmg = create_and_test_dmg(app, work, release, arch)
        (release / "SHA256SUMS.txt").write_text(
            hashlib.sha256(dmg.read_bytes()).hexdigest() + f"  {dmg.name}\n", encoding="ascii",
        )


if __name__ == "__main__":
    main()
