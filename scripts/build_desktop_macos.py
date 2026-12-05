#!/usr/bin/env python3
"""Build and exercise both the native engine and a drag-to-Applications DMG."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from build_desktop_windows import BASE_JS, BASELINE, NATIVE_TAIL, ROOT, VERSION, parity, run, stage_payload

QUICKJS_COMMIT = "d7215b0ad3fc2c562e8317fd9bca058fd4863804"
MIN_MACOS = "13.0"


@dataclass(frozen=True)
class Signing:
    identity: str
    notary_profile: str

    @classmethod
    def from_keychain(cls, identity: str, notary_profile: str) -> Signing:
        identities = run(
            ["security", "find-identity", "-v", "-p", "codesigning"], capture_output=True, text=True,
        ).stdout
        for fingerprint, name in re.findall(r'^\s*\d+\) ([0-9A-Fa-f]{40}) "([^"]+)"', identities, re.M):
            if name.startswith("Developer ID Application: ") and (
                name == identity or fingerprint.upper() == identity.upper()
            ):
                return cls(fingerprint, notary_profile)
        raise SystemExit("Developer ID Application certificate and private key were not found in Keychain.")

    def notarize(self, dmg: Path, report: Path) -> None:
        run(["codesign", "--timestamp", "--sign", self.identity, dmg])
        result = subprocess.run(
            ["xcrun", "notarytool", "submit", str(dmg), "--keychain-profile", self.notary_profile,
             "--wait", "--timeout", "30m", "--output-format", "json"],
            capture_output=True, text=True, timeout=1860,
        )
        if result.stdout:
            report.write_text(result.stdout, encoding="utf-8")
        try:
            response = json.loads(result.stdout)
        except ValueError:
            response = {}
        if result.returncode or response.get("status") != "Accepted":
            if response.get("id"):
                run(["xcrun", "notarytool", "log", response["id"],
                     "--keychain-profile", self.notary_profile, report.with_name("notary-log.json")])
            raise RuntimeError("Apple notarization was not accepted. Check the keychain profile and notary report.")
        run(["xcrun", "stapler", "staple", dmg], timeout=180)
        run(["xcrun", "stapler", "validate", dmg], timeout=120)
        run(["codesign", "--verify", "--strict", dmg])


def compile_native(work: Path, stage: Path) -> Path:
    source = work / "quickjs"
    build = work / "quickjs-build"
    run(["git", "init", "--quiet", source])
    run(["git", "-C", source, "fetch", "--depth=1", "https://github.com/quickjs-ng/quickjs.git", QUICKJS_COMMIT])
    run(["git", "-C", source, "checkout", "--quiet", "--detach", "FETCH_HEAD"])
    run(["cmake", "-S", source, "-B", build, "-DCMAKE_BUILD_TYPE=Release", "-DQJS_BUILD_LIBC=ON"])
    run(["cmake", "--build", build, "--config", "Release", "--target", "qjsc", "--parallel", "3"])

    sources = [(ROOT / "static" / name).read_text("utf-8") for name in ("engine.js", "advanced_engine.js")]
    module = work / "compile-only.mjs"
    module.write_text("\n".join([*sources, BASE_JS, NATIVE_TAIL]), encoding="utf-8")
    generated = work / "msas_engine.c"
    run([build / "qjsc", "-e", "-s", "-s", "-n", "msas_engine", "-o", generated, module])
    engine = stage / "msas_engine"
    run(["cc", "-Os", "-I", source, generated, build / "libqjs.a", "-lm", "-lpthread", "-o", engine])
    subprocess.run(["strip", "-x" if sys.platform == "darwin" else "--strip-all", engine], check=True)
    binary = engine.read_bytes()
    assert all(js.encode("utf-8") not in binary for js in sources)
    shutil.copy2(source / "LICENSE", stage / "QUICKJS-LICENSE.txt")
    return engine


def bundle_app(work: Path, stage: Path, engine: Path, arch: str, signing: Signing | None) -> Path:
    signing_args = ["--codesign-identity", signing.identity] if signing else []
    run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", "MSAS", "--osx-bundle-identifier", "com.msas.desktop",
        "--target-architecture", arch, *signing_args,
        "--distpath", work / "dist", "--workpath", work / "pyinstaller", "--specpath", work,
        "--paths", ROOT, "--paths", ROOT / "app",
        "--collect-all", "webview", "--collect-data", "certifi",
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
    if signing:
        run(["codesign", "--force", "--timestamp", "--options", "runtime", "--sign", signing.identity, app])
    else:
        run(["codesign", "--force", "--sign", "-", app])
    run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", app])
    for path in (app / "Contents" / "MacOS" / "MSAS", app / "Contents" / "Frameworks" / "msas_engine"):
        run(["lipo", path, "-verify_arch", arch])
    return app


def create_and_test_dmg(
    app: Path, work: Path, release: Path, arch: str, signing: Signing | None, verify_rejection: bool,
) -> Path:
    staging = work / "image"
    staging.mkdir()
    run(["ditto", app, staging / app.name])
    (staging / "Applications").symlink_to("/Applications")
    release_note = ("Signed with Developer ID and submitted to Apple for notarization."
                    if signing else "Ad-hoc test build. Apple notarization is required before distribution.")
    (staging / "Install.txt").write_text(
        f"MSAS {VERSION} for macOS {MIN_MACOS}+ ({arch})\n\n"
        "Drag MSAS to Applications, then open MSAS from Applications.\n"
        "Python, the analysis engine and all application dependencies are included.\n"
        "Live mode starts with BTCUSDT M15. Public market endpoints require internet access.\n"
        "App data and logs: ~/Library/Application Support/MSAS/\n\n"
        f"{release_note}\n",
        encoding="utf-8",
    )
    suffix = "" if signing else "_UNNOTARIZED"
    dmg = work / f"MSAS_{VERSION}_macOS_{arch}{suffix}.dmg"
    run(["hdiutil", "create", "-fs", "HFS+", "-format", "UDZO",
         "-volname", f"MSAS {VERSION}", "-srcfolder", staging, dmg])
    if signing:
        signing.notarize(dmg, release / "notary-submission.json")
    run(["hdiutil", "verify", dmg])
    mount = work / "mounted"
    run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, dmg])
    try:
        assert (mount / "Applications").readlink() == Path("/Applications")
        installed = work / "Installed Apps" / app.name
        installed.parent.mkdir()
        run(["ditto", mount / app.name, installed])
        run(["codesign", "--verify", "--deep", "--strict", installed])
        if signing or verify_rejection:
            gate = subprocess.run(
                ["spctl", "--assess", "--type", "execute", "--verbose=4", str(installed)],
                capture_output=True, text=True, timeout=90,
            )
            details = (gate.stdout + gate.stderr).strip()
            (release / "gatekeeper.txt").write_text(details + "\n", encoding="utf-8")
            print(details, flush=True)
            if signing:
                if gate.returncode or "source=Notarized Developer ID" not in details:
                    raise RuntimeError("Gatekeeper did not accept the installed copy as notarized.")
            elif gate.returncode != 3 or "rejected" not in details:
                raise RuntimeError("Expected Gatekeeper to reject the non-notarized test build.")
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
    final_dmg = release / dmg.name
    shutil.move(dmg, final_dmg)
    return final_dmg


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--notarize", action="store_true", help="produce a signed, notarized release")
    mode.add_argument("--verify-gatekeeper-rejection", action="store_true",
                      help="verify Gatekeeper rejects an ad-hoc build on a test Mac")
    parser.add_argument("--signing-identity", help="Developer ID Application certificate name or SHA-1")
    parser.add_argument("--notary-profile", help="notarytool profile already stored in Keychain")
    args = parser.parse_args()
    if args.notarize and not (args.signing_identity and args.notary_profile):
        parser.error("--notarize requires --signing-identity and --notary-profile")
    if not args.notarize and (args.signing_identity or args.notary_profile):
        parser.error("--signing-identity and --notary-profile require --notarize")
    arch = platform.machine()
    if sys.platform != "darwin" or arch not in ("arm64", "x86_64"):
        raise SystemExit("Build on a native arm64 or x86_64 Mac with Xcode Command Line Tools.")
    signing = Signing.from_keychain(args.signing_identity, args.notary_profile) if args.notarize else None
    os.environ["MACOSX_DEPLOYMENT_TARGET"] = MIN_MACOS
    release = ROOT / "desktop-macos-release"
    release.mkdir()
    run(["git", "diff", "--exit-code", BASELINE, "--", "static/engine.js", "static/advanced_engine.js"], cwd=ROOT)
    with tempfile.TemporaryDirectory(prefix="msas-macos-") as directory:
        work = Path(directory)
        stage = work / "stage"
        stage_payload(stage)
        engine = compile_native(work, stage)
        parity(engine, work, stage, release)
        app = bundle_app(work, stage, engine, arch, signing)
        dmg = create_and_test_dmg(app, work, release, arch, signing, args.verify_gatekeeper_rejection)
        (release / "SHA256SUMS.txt").write_text(
            hashlib.sha256(dmg.read_bytes()).hexdigest() + f"  {dmg.name}\n", encoding="ascii",
        )


if __name__ == "__main__":
    main()
