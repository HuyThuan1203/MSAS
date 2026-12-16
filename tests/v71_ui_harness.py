"""Shared real-browser harness for the V7.1 G6 UI tests (I20/I21/I22).

Real Chromium through Playwright, a real ``app/server.py`` (replay datasets, real-time off) in a temp DATA_DIR, and
deterministic synthetic M15 history imported through the real ``/api/import``. A test that needs the browser calls
``require_browser()`` in ``setUpModule``; without Playwright/Chromium the module is skipped, never silently passed.
"""
from __future__ import annotations

import json
import math
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require_browser():
    """Return a started Playwright and Chromium, or raise unittest.SkipTest."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise unittest.SkipTest('playwright not installed: ' + str(exc))
    pw = sync_playwright().start()
    try:
        exe = os.environ.get('MSAS_BROWSER_EXECUTABLE') or shutil.which('chromium') or shutil.which('google-chrome')
        browser = pw.chromium.launch(executable_path=exe if exe else None, args=['--no-sandbox'])
    except Exception as exc:  # pragma: no cover - environment dependent
        pw.stop()
        raise unittest.SkipTest('chromium not launchable: ' + str(exc)[:120])
    return pw, browser


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


class Server:
    """app/server.py as a child process on a free port (replay mode)."""

    def __enter__(self):
        self.port = free_port()
        self.base = f'http://127.0.0.1:{self.port}'
        self.data = tempfile.mkdtemp(prefix='msas_g6_')
        env = {**os.environ, 'HOST': '127.0.0.1', 'PORT': str(self.port), 'DATA_DIR': self.data, 'MSAS_REALTIME': 'false'}
        self.proc = subprocess.Popen([sys.executable, 'app/server.py'], cwd=ROOT, env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(120):
            if self.proc.poll() is not None:
                raise RuntimeError('server exited early')
            try:
                with urllib.request.urlopen(self.base + '/api/health', timeout=1) as r:
                    if r.status == 200:
                        return self
            except OSError:
                time.sleep(.15)
        raise RuntimeError('server health timeout')

    def __exit__(self, *exc):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.data, ignore_errors=True)


def synthetic_csv(n: int, seed: int = 7) -> bytes:
    """Deterministic random walk with swings, volume and 15-minute timestamps."""
    rng = random.Random(seed)
    price, t, out = 3000.0, datetime(2025, 1, 1), ['Timestamp,Open,High,Low,Close,Volume']
    for i in range(n):
        o = price
        c = o + rng.gauss(0, 4) + math.sin(i / 37) * 1.5
        h = max(o, c) + abs(rng.gauss(0, 2))
        low = min(o, c) - abs(rng.gauss(0, 2))
        out.append(f'{t:%Y-%m-%d %H:%M:%S},{o:.2f},{h:.2f},{low:.2f},{c:.2f},{rng.randint(100, 900)}')
        price, t = c, t + timedelta(minutes=15)
    return '\n'.join(out).encode()


def import_dataset(base: str, n: int) -> str:
    name = f'g6_{n}.csv'
    q = urllib.parse.urlencode({'filename': name, 'label': name[:-4], 'date_order': 'auto'})
    req = urllib.request.Request(base + '/api/import?' + q, data=synthetic_csv(n), method='POST',
                                 headers={'Content-Type': 'application/octet-stream'})
    return json.load(urllib.request.urlopen(req, timeout=120))['dataset']['id']


def open_page(browser, base, w=1440, h=900, path='/?diagnostics=1', touch=False, storage=None, locale='en-US'):
    """New context + page with console errors collected in ``page.errs``. ``storage`` is a JS snippet run once
    before the page scripts (seed localStorage)."""
    ctx = browser.new_context(viewport={'width': w, 'height': h}, has_touch=touch, reduced_motion='reduce', locale=locale)
    page = ctx.new_page()
    page.errs = []
    page.on('pageerror', lambda e: page.errs.append('pageerror: ' + str(e)))
    page.on('console', lambda m: page.errs.append('console: ' + m.text)
            if m.type == 'error' and 'favicon' not in m.text else None)
    if storage:
        page.add_init_script("if(!sessionStorage.getItem('g6seed')){%s;sessionStorage.setItem('g6seed','1');}" % storage)
    page.goto(base + path, wait_until='networkidle')
    page.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&document.querySelector('#progressCount').textContent.includes('/ 40')")
    page.wait_for_timeout(200)
    return ctx, page


def load_dataset(page, dataset_id, index=None):
    page.select_option('#datasetSelect', dataset_id)
    page.wait_for_function("id=>!document.getElementById('datasetSelect').disabled&&MSASStudio.datasetId()===id", arg=dataset_id)
    page.wait_for_timeout(250)
    if index is not None:
        page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", index)
        page.wait_for_function("i=>MSASStudio.snapshot().current===i", arg=index)
        page.wait_for_timeout(250)


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(q * (len(s) - 1)))]
