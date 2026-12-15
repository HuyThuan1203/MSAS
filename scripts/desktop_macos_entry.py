"""Finder entry point for the installed macOS app."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

import certifi

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
ENGINE = [str(BUNDLE / "msas_engine")]


def provider_smoke(report: Path) -> None:
    from market_gateway.adapters import BinanceSpot, BybitSpot, ProviderError

    os.environ["SSL_CERT_FILE"] = certifi.where()
    errors = {}
    for provider in (BinanceSpot(timeout=7), BybitSpot(timeout=7)):
        try:
            rows = provider.klines("BTCUSDT", "M15", 10)
            closed = sum(row.closed for row in rows)
            if closed:
                report.write_text(json.dumps({"status": "PASS", "provider": provider.id, "closed_rows": closed}))
                return
            errors[provider.id] = "No closed candles returned"
        except ProviderError as exc:
            errors[provider.id] = str(exc)
    report.write_text(json.dumps({"status": "UNVERIFIED", "provider_errors": errors}))


def show_window(url: str, home: Path, version: str, smoke: Path | None) -> None:
    import webview

    window = webview.create_window("MSAS " + version, url, width=1440, height=900, min_size=(900, 560))

    def gui_smoke() -> None:
        try:
            if not window.events.loaded.wait(20):
                raise RuntimeError("WKWebView did not load MSAS")
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if window.evaluate_js("""
                    Boolean(window.MSASStudio?.isLive() &&
                    window.MSASStudio.datasetId() === 'live:simulated:BTCUSDT:M1' &&
                    document.querySelector('#lastClose')?.textContent !== '--' &&
                    (window.MSASNativeBridge?.stats().ok || 0) > 0)
                """):
                    stats = window.evaluate_js("JSON.stringify(window.MSASNativeBridge.stats())")
                    smoke.write_text(json.dumps({"status": "PASS", "gui": "WKWebView", "simulated_live": True,
                                                 "bridge": json.loads(stats)}))
                    return
                time.sleep(0.2)
            raise RuntimeError("WKWebView did not display the simulated live chart")
        except Exception:
            traceback.print_exc()
        finally:
            window.destroy()

    webview.start(gui_smoke if smoke else None, gui="cocoa", debug=False,
                  private_mode=bool(smoke), storage_path=str(home / "webview"))
    if smoke and not smoke.is_file():
        raise RuntimeError("Packaged GUI smoke failed")


def serve(args, home: Path) -> None:
    os.environ["SSL_CERT_FILE"] = certifi.where()
    import desktop_service as D
    if args.self_test or args.live_test:
        D.run_self_test(BUNDLE, home, ENGINE, args.self_test or args.live_test,
                        mode="simulated" if args.live_test else "replay")
        return
    mode = "simulated" if args.gui_test else "replay" if args.replay else "gui"
    # Offer other venues (a default; msas.config.json still wins). Only the selected source is polled.
    extra = {"realtime": {"additional_providers": ["okx", "coinbase", "kraken", "binance_usdm", "bybit_linear"]}}
    service = D.DesktopService(BUNDLE, home, ENGINE, mode=mode, port=0 if args.gui_test else None,
                               defaults=extra if mode == "gui" else None)
    try:
        url = service.start()
    except D.AlreadyRunning:
        return
    try:
        show_window(url, home, service.version, args.gui_test)
    finally:
        service.stop()


def main() -> None:
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--self-test", type=Path)
    modes.add_argument("--live-test", type=Path)
    modes.add_argument("--gui-test", type=Path)
    modes.add_argument("--provider-test", type=Path)
    modes.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    report = args.self_test or args.live_test or args.gui_test or args.provider_test
    home = report.resolve().parent / ("smoke-" + report.stem) if report else Path.home() / "Library/Application Support/MSAS"
    home.mkdir(parents=True, exist_ok=True)
    with (home / "desktop.log").open("a", encoding="utf-8", buffering=1) as log:
        if not report or sys.stdout is None:
            sys.stdout = log
        if not report or sys.stderr is None:
            sys.stderr = log
        try:
            if args.provider_test:
                provider_smoke(args.provider_test)
            else:
                serve(args, home)   # the single-instance lock lives in desktop_service.DesktopService
        except Exception as exc:
            traceback.print_exc()
            if not report:
                from AppKit import NSAlert
                alert = NSAlert.alloc().init()
                alert.setMessageText_("MSAS could not start")
                alert.setInformativeText_(f"{exc}\n\nLog: {home / 'desktop.log'}")
                alert.runModal()
            raise


if __name__ == "__main__":
    main()
