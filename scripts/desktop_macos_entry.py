"""Finder entry point for the installed macOS app."""
from __future__ import annotations

import argparse
import errno
import fcntl
import json
import math
import os
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import certifi

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PORT = 18765


def analyze(query: dict) -> dict:
    candles, end = query.get("candles"), query.get("end")
    if not isinstance(candles, list) or type(end) is not int or end != len(candles) - 1 or not 1 <= len(candles) <= 25000:
        raise ValueError("Closed prefix required")
    for candle in candles:
        if not isinstance(candle, dict) or any(
            type(candle.get(key)) not in (int, float) or not math.isfinite(candle[key])
            for key in ("open", "high", "low", "close")
        ):
            raise ValueError("Invalid OHLC")
    process = subprocess.run(
        [BUNDLE / "msas_engine"],
        input=json.dumps(query, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8", capture_output=True, check=True, timeout=30,
    )
    result = json.loads(process.stdout)
    if not result["ok"]:
        raise RuntimeError("Native analysis failed")
    return result["result"]


def bind(handler, smoke: bool) -> ThreadingHTTPServer:
    try:
        return ThreadingHTTPServer(("127.0.0.1", 0 if smoke else PORT), handler)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        return ThreadingHTTPServer(("127.0.0.1", 0), handler)


def http_smoke(url: str, simulated: bool) -> dict:
    def get(path: str) -> dict:
        with urllib.request.urlopen(url + path, timeout=10) as response:
            return json.load(response)

    health = get("/api/health")
    assert health["ok"] and health["datasets"] >= 4 and health["realtime"] == simulated
    assert health["version"] == "7.0.0-rc.1"
    candles = get("/api/datasets/btcusd-sample")["candles"][:12]
    request = urllib.request.Request(
        url + "/api/desktop/analyze",
        data=json.dumps({"candles": candles, "end": len(candles) - 1}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)
    assert result["end"] == len(candles) - 1 and "advanced" in result
    for path in ("/engine.js", "/advanced_engine.js"):
        try:
            with urllib.request.urlopen(url + path, timeout=10):
                raise AssertionError("Core source served")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0
    if simulated:
        assert get("/api/live/config")["enabled"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            history = get("/api/live/history?subscription_id=simulated:BTCUSDT:M15")
            if history["candles"]:
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("Packaged live gateway returned no simulated candles")
        assert history["meta"]["provider"] == "simulated"
        with urllib.request.urlopen(
            url + "/api/live/events?subscription_id=simulated:BTCUSDT:M15&after=0", timeout=10,
        ) as response:
            assert response.headers.get_content_type() == "text/event-stream"
            assert response.readline() == b"retry: 3000\n"
            assert response.readline() == b"\n"
            assert response.readline().startswith(b"id: ")
    return {"status": "PASS", "health": health, "native_prefix": len(candles), "simulated_live": simulated}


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


def show_window(url: str, home: Path, smoke: Path | None) -> None:
    import webview

    window = webview.create_window("MSAS 7.0.0 RC1", url, width=1440, height=900, min_size=(900, 560))

    def gui_smoke() -> None:
        try:
            if not window.events.loaded.wait(20):
                raise RuntimeError("WKWebView did not load MSAS")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if window.evaluate_js("""
                    Boolean(window.MSASStudio?.isLive() &&
                    window.MSASStudio.datasetId() === 'live:simulated:BTCUSDT:M15' &&
                    document.querySelector('#lastClose')?.textContent !== '--')
                """):
                    smoke.write_text(json.dumps({"status": "PASS", "gui": "WKWebView", "simulated_live": True}))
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
    os.environ["DATA_DIR"] = str(home / "market_data" / "uploads")
    os.environ["SSL_CERT_FILE"] = certifi.where()
    import server
    from market_gateway import config
    from market_gateway.manager import LiveManager

    server.STATIC = BUNDLE / "static"
    samples = BUNDLE / "samples"
    server.BUILTIN = {
        key: (title, samples / path.relative_to(server.SAMPLES))
        for key, (title, path) in server.BUILTIN.items()
    }
    server.SAMPLES = samples
    server.LEGACY_DATA = home / "legacy_data"
    simulated = bool(args.gui_test or args.live_test)
    providers = "simulated" if simulated else "binance"
    cfg = config.load(home / "msas.config.json", {
        "realtime": {
            "enabled": simulated or not (args.replay or args.self_test),
            "simulator": simulated, "default_provider": providers,
            "autostart": [{"provider": providers, "symbol": "BTCUSDT", "timeframes": ["M15"]}],
        },
        "storage": {"data_dir": str(home / "market_data"), **({"backend": "shadow"} if args.live_test else {})},
    }, env={})
    # Offer other venues on first install. Only the selected source is polled.
    if not (simulated or args.self_test or args.replay) and not (home / "msas.config.json").exists():
        cfg["realtime"]["additional_providers"] = [
            "okx", "coinbase", "kraken", "binance_usdm", "bybit_linear"
        ]
        config.validate(cfg)
    # The desktop ships the protected native chart engine, not the Node service worker.
    # Do not start a missing JS worker even when Node happens to be installed on the host.
    cfg["realtime"]["engine_worker"] = "off"
    if (cfg.get("notifications") or {}).get("enabled") or (cfg.get("plugins") or {}).get("enabled"):
        print("V7 desktop candidate: notifications and plugins require the separate MSAS service.", flush=True)
    cfg["notifications"]["enabled"] = False
    cfg["plugins"]["enabled"] = []
    server.APP_VERSION = "7.0.0-rc.1"
    server.configure(cfg)

    class Handler(server.Handler):
        def allowed(self):
            host = "127.0.0.1:" + str(self.server.server_address[1])
            origin = self.headers.get("Origin")
            if (self.headers.get("Host") != host or origin not in (None, "http://" + host)
                    or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
                self.reply_json(403, {"error": "Local same-origin requests only"})
                return False
            return True

        def do_GET(self):
            if self.allowed():
                super().do_GET()

        def do_DELETE(self):
            if self.allowed():
                super().do_DELETE()

        def do_POST(self):
            if not self.allowed():
                return
            if urlparse(self.path).path != "/api/desktop/analyze":
                return super().do_POST()
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 32 * 1024 * 1024 or self.headers.get_content_type() != "application/json":
                    return self.reply_json(413, {"error": "Invalid analysis request"})
                query = json.loads(self.rfile.read(size))
                if not isinstance(query, dict):
                    raise ValueError("Expected JSON object")
                result = analyze(query)
            except (ValueError, TypeError, OverflowError):
                return self.reply_json(422, {"error": "Invalid closed candle prefix"})
            except Exception:
                traceback.print_exc()
                return self.reply_json(500, {"error": "Native engine unavailable"})
            self.reply_json(200, result)

    report = args.self_test or args.live_test or args.gui_test
    with bind(Handler, bool(report)) as http:
        url = "http://127.0.0.1:" + str(http.server_port)
        try:
            if cfg["realtime"]["enabled"]:
                server.LIVE = LiveManager(cfg)
                server.LIVE.start()
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            try:
                if args.gui_test:
                    show_window(url, home, report)
                elif report:
                    report.write_text(json.dumps(http_smoke(url, simulated)), encoding="utf-8")
                else:
                    show_window(url, home, None)
            finally:
                http.shutdown()
                thread.join()
        finally:
            if server.LIVE:
                server.LIVE.stop()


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
        with (home / "desktop.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            try:
                if args.provider_test:
                    provider_smoke(args.provider_test)
                else:
                    serve(args, home)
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
