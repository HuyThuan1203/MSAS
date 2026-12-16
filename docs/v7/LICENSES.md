# MSAS V7.1 source and licence manifest of the desktop artifacts

Scope: what ships in the Windows x64 installer / portable folder and the macOS DMG, plus the web/Docker
runtime. Evidence level is stated per row. This is an engineering inventory, not legal advice; rows marked
**OWNER** need a person to confirm the licence text before a public release.

Method (no installs, no network): versions and licences were read read-only from the dist-info `METADATA` of
the owner's PyInstaller venv (`.msas-stabilize/venv`, Python 3.10.6) and from the pins in
`.github/workflows/desktop-*.yml` and `scripts/build_desktop_*.py`. Regenerate with
`python -I` over `*.dist-info/METADATA` (fields `Name`, `Version`, `License`, `License-Expression`, `Classifier`).

## 1. Repository code

| Item | Licence | Evidence |
|---|---|---|
| MSAS source (`app/`, `static/`, `market_gateway/`, `engine_worker/`, `notifications/`, `plugins/`, ...) | the repository's own terms; **no `LICENSE` file is tracked** | **OWNER**: the repo is public without a licence file, which by default grants no reuse rights. Decide and add one; this software does not change visibility or licence. |
| Python runtime dependencies of the server / gateway / Docker image | none: standard library only (`requirements.txt` lists no package) | `requirements.txt` |
| QA-only: `playwright>=1.53,<2` (Apache-2.0, from knowledge) | not shipped in any artifact | `requirements-qa.txt` |
| Node.js (engine worker in the private service image, `node:22-bookworm-slim` copy) | MIT (Node) plus bundled third-party notices in the official image | `ops/Dockerfile.service` (tag, not digest pinned) |
| Market-data samples `samples/` | provider CSV bytes and synthetic sets, not code | rights: see `SECURITY_AND_DATA_RIGHTS.md` "Market data rights" (**OWNER**) |

## 2. Windows desktop (PyInstaller 6.16.0, pywebview 6.1, Python 3.10 locally / 3.12 in CI)

| Component | Version | Licence | Evidence | Note |
|---|---|---|---|---|
| CPython runtime (inside the exe) | 3.12.x CI (3.10.6 local) | PSF-2.0 | python.org (from knowledge) | |
| PyInstaller bootloader (inside the exe) | 6.16.0 | GPL-2.0-or-later **with the PyInstaller exception** (bundling non-GPL programs allowed) | `pyinstaller-6.16.0.dist-info` (`COPYING.txt`) | the exception, not the GPL, governs the produced exe |
| pyinstaller-hooks-contrib | 2026.11 | Apache-2.0 and GPL-2.0 (hooks) | METADATA classifiers | build-time hooks |
| pywebview | 6.1 | BSD-3-Clause | METADATA + `licenses/LICENSE` | `--collect-all webview` also ships its `lib/` (below) |
| pythonnet | 3.1.0 | MIT | METADATA + LICENSE | pywebview dependency on Windows |
| clr_loader | 0.3.1 | MIT | `licenses/LICENSE` (METADATA has no field) | |
| cffi | 2.1.1 | MIT-0 | METADATA | |
| pycparser | 3.11 | BSD-3-Clause | METADATA | |
| bottle | 0.13.5 | MIT | METADATA | pywebview dependency |
| proxy_tools | 0.1.0 | MIT | METADATA | |
| typing_extensions | 4.16.0 | PSF-2.0 | METADATA | |
| pywin32-ctypes, altgraph, pefile, packaging, setuptools, pip | 0.2.3 / 0.17.5 / 2023.2.7 / 26.4 / 63.2.0 / 22.2.1 | BSD-3 / MIT / MIT / Apache-2.0 OR BSD-2 / MIT / MIT | METADATA | PyInstaller toolchain, not shipped as app code |
| .NET assemblies under `pythonnet/runtime` and `webview/lib` (`System.*.dll`, `Python.Runtime.dll`) | as vendored | MIT (.NET Foundation / pythonnet) | **OWNER**: no licence file next to them in site-packages | |
| `Microsoft.Web.WebView2.Core.dll`, `...WinForms.dll` (WebView2 SDK, via pywebview) | as vendored | Microsoft WebView2 SDK licence terms (NuGet package licence) | **OWNER**: not shipped as a file; confirm redistribution terms and add the notice | |
| `WebBrowserInterop.x64/x86.dll` | as vendored | pywebview (BSD-3-Clause) | pywebview `LICENSE` | |
| **QuickJS-NG** `qjs-windows-x86_64.exe` v0.18.0 (compiles the core to bytecode; its runtime is embedded in `msas_engine.exe`) | 0.18.0 | MIT | download SHA-256 pinned in `build_desktop_windows.py` (`ff03398d...49c7`); licence text staged as `QUICKJS-LICENSE.txt` and added to the bundle | the licence text itself is fetched by tag at build time, not hash-pinned |
| Inno Setup (installer compiler) | 6.4.3 (choco, CI) | Inno Setup licence (free for commercial use of the generated installer) | **OWNER**: confirm at jrsoftware.org; no Inno code beyond the setup stub is shipped | |
| **WebView2 Runtime** | evergreen, **not bundled** | Microsoft Evergreen Runtime terms | `STATUS.txt` states it is required | installer does not install it; a clean machine without it cannot show the GUI (NOT VERIFIED, G9) |

## 3. macOS desktop (additional, `desktop-macos.yml`)

certifi 2025.11.12 (MPL-2.0, from knowledge), pyobjc-core / -Cocoa / -Quartz / -WebKit / -Security /
-UniformTypeIdentifiers 11.1 (MIT, from knowledge), Python.framework 3.12.10 (PSF-2.0; the workflow checks the
python.org installer signature `DJ3H93M7VJ`). QuickJS-NG on macOS is built from source at the pinned commit
`d7215b0ad3fc` (`build_desktop_macos.py`, git commit pin, MIT) and linked statically. Evidence
is the pin list only; no macOS host was available here (NOT_RUN).

## 4. Provenance findings

1. Only the QuickJS binary is checksum-pinned. `pip install pyinstaller==6.16.0 pywebview==6.1` pins two
   packages; their transitive dependencies (pythonnet, clr_loader, cffi, pycparser, bottle, proxy_tools,
   typing_extensions, pywin32-ctypes, ...) resolve to whatever is newest on the build day, with no hash
   check. Proposal: a `requirements-desktop-windows.txt` with the versions in section 2 installed with
   `pip install --require-hashes -r ...` (owner generates the hashes with `pip hash` / `pip-compile`).
2. `QUICKJS-LICENSE.txt` is downloaded from `raw.githubusercontent.com` at tag `v0.18.0` during the build;
   commit the text and verify it instead.
3. Inno Setup comes from the Chocolatey community feed (version pinned, no checksum).
4. No `NOTICE`/third-party notices file is shipped in the installer except `QUICKJS-LICENSE.txt`. Proposal:
   generate `THIRD_PARTY_NOTICES.txt` from this table plus each package's `LICENSE` and add it with
   `--add-data` (scripts/build_* belong to the build lane).
5. Dependency licence summary: no copyleft component is linked into the app code; PyInstaller's GPL
   bootloader is covered by its exception; the only licence needing attention before a public release is the
   absence of a licence file for MSAS itself and the WebView2 SDK notice (both **OWNER**).
