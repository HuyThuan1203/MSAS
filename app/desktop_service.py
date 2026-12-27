"""One desktop service lifecycle (G5, I17), shared by the Windows and macOS desktop entries.

start():  single-instance lock -> server paths + config -> persistent native engine session
          -> gateway/storage (+ trusted plugins only when enabled in msas.config.json)
          -> loopback HTTP on the configured port (an ephemeral port if it is taken).
stop():   idempotent, reverse order; releases the lock. External notifications are never
          started by the desktop (server.start_services(notifications=False)).

The page talks to the native engine only through POST /api/desktop/analyze (asynchronous,
engine_worker/native_session.py). The core JS (engine.js, advanced_engine.js) is never served:
the staged static folder does not contain it and the self-test checks the routes answer 404.
"""
from __future__ import annotations

import copy
import errno
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_PORT = 18765
CORE_ROUTES = ('/engine.js', '/advanced_engine.js', '/static/engine.js', '/static/advanced_engine.js',
               '/engine_worker/desktop_session.js', '/desktop_session.js')


class AlreadyRunning(RuntimeError):
    pass


class _Lock:
    """Exclusive, non-blocking, released by the OS when the process dies."""
    def __init__(self, path: Path):
        self.path, self.fh = path, None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, 'a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise AlreadyRunning(f'MSAS is already running (lock {self.path})') from None
        self.fh = fh

    def release(self) -> None:
        fh, self.fh = self.fh, None
        if fh is None:
            return
        try:
            if os.name == 'nt':
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_UN)
        finally:
            fh.close()


def _merge(base: dict, extra: dict) -> dict:
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def desktop_config(home: Path, mode: str, port: int | None = None, extra: dict | None = None) -> dict:
    """mode: 'gui' (live Binance BTCUSDT M15 by default), 'replay' (no network), 'simulated' (offline synthetic feed).
    msas.config.json in `home` overrides the desktop defaults; the forced keys below always win."""
    from market_gateway import config
    defaults = {
        'server': {'host': '127.0.0.1', 'port': DEFAULT_PORT if port is None else port, 'open_browser': False},
        'realtime': {'enabled': True, 'simulator': False, 'engine_worker': 'off',
                     'autostart': [{'provider': 'binance', 'symbol': 'BTCUSDT', 'timeframes': ['M15']}]},
        'storage': {'data_dir': str(home / 'market_data')},
        'notifications': {'enabled': False},
        'plugins': {'enabled': [], 'config': {}},
    }
    _merge(defaults, copy.deepcopy(extra or {}))
    file = home / 'msas.config.json'
    user = json.loads(file.read_text(encoding='utf-8')) if file.is_file() else {}
    cfg = _merge(copy.deepcopy(defaults), user if isinstance(user, dict) else {})
    forced: dict = {'server': {'host': '127.0.0.1'}, 'notifications': {'enabled': False}}
    if port is not None:
        forced['server']['port'] = port
    if mode == 'replay':
        forced['realtime'] = {'enabled': False}
    elif mode == 'simulated':
        forced['realtime'] = {'enabled': True, 'simulator': True, 'default_provider': 'simulated', 'transport': 'rest',
                              'autostart': [{'provider': 'simulated', 'symbol': 'BTCUSDT', 'timeframes': ['M1']}]}
    _merge(cfg, forced)
    cfg['notifications'] = dict(forced['notifications'])     # never used here: a mistake in that section must not stop the desktop app
    out = config.load(home / '.msas-desktop-no-file', cfg, env={})
    out['_config_file'] = str(file) if file.is_file() else None
    return out


class DesktopService:
    def __init__(self, bundle: Path, home: Path, engine_cmd: list, *, mode: str = 'gui', port: int | None = None,
                 defaults: dict | None = None):
        self.defaults = defaults
        self.bundle, self.home, self.engine_cmd, self.mode, self.port = Path(bundle), Path(home), engine_cmd, mode, port
        self.lock = _Lock(self.home / 'desktop.lock')
        self.http = None
        self.engine = None
        self.thread: threading.Thread | None = None
        self.url = None
        self.state = 'new'
        self.locked = self.services = False     # stop() undoes only what THIS instance started
        self._env = False
        self.version = (self.bundle / 'VERSION').read_text(encoding='utf-8').strip()

    def start(self) -> str:
        if self.state != 'new':
            raise RuntimeError(f'desktop service cannot start from state {self.state!r}')
        self.state = 'starting'
        self.home.mkdir(parents=True, exist_ok=True)
        self.lock.acquire()
        self.locked = True
        try:
            self._env = os.environ.get('DATA_DIR')
            os.environ['DATA_DIR'] = str(self.home / 'market_data' / 'uploads')
            import server
            from engine_worker.native_session import NativeEngine
            if server.LIVE is not None or server.DESKTOP_ENGINE is not None:
                raise RuntimeError('services already running in this process')
            samples = self.bundle / 'samples'
            server.BUILTIN = {k: (title, samples / path.relative_to(server.SAMPLES)) for k, (title, path) in server.BUILTIN.items()}
            server.STATIC, server.SAMPLES = self.bundle / 'static', samples
            server.LEGACY_DATA = self.home / 'legacy_data'
            server.APP_VERSION = self.version
            try:
                server.BUILD_INFO = json.loads((self.bundle / 'BUILD_INFO.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                server.BUILD_INFO = {}
            cfg = desktop_config(self.home, self.mode, self.port, self.defaults)
            server.configure(cfg)
            self.engine = NativeEngine(self.engine_cmd).start()
            server.DESKTOP_ENGINE = self.engine
            server.start_services(cfg, notifications=False)
            self.services = True
            self.http = self._bind(server, int(cfg['server']['port']))
            self.url = 'http://127.0.0.1:' + str(self.http.server_address[1])
            self.thread = threading.Thread(target=self.http.serve_forever, kwargs={'poll_interval': 0.25},
                                           name='desktop-http', daemon=True)
            self.thread.start()
            (self.home / 'desktop.url').write_text(self.url, encoding='utf-8')
        except BaseException:
            self.stop()
            raise
        self.state = 'running'
        return self.url

    def stop(self) -> None:
        if self.state in ('stopped', 'new'):
            return
        self.state = 'stopping'
        import server
        if self.http is not None:
            if self.thread is not None:
                self.http.shutdown()
                self.thread.join(timeout=5)
            self.http.server_close()
            self.http = None
        if self.services:
            server.stop_services()
            self.services = False
        if self.engine is not None:
            self.engine.stop()
            if server.DESKTOP_ENGINE is self.engine:
                server.DESKTOP_ENGINE = None
            self.engine = None
        if self.locked:
            try:
                (self.home / 'desktop.url').unlink(missing_ok=True)
            except OSError:
                pass
            self.lock.release()
            self.locked = False
            if self._env is None:                       # restore the process environment (tests run many services)
                os.environ.pop('DATA_DIR', None)
            elif self._env is not False:
                os.environ['DATA_DIR'] = self._env
        self.state = 'stopped'

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    @staticmethod
    def _bind(server, port: int):
        class Handler(server.Handler):
            def allowed(self):
                host = '127.0.0.1:' + str(self.server.server_address[1])
                origin = self.headers.get('Origin')
                if (self.headers.get('Host') != host or origin not in (None, 'http://' + host)
                        or self.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site')):
                    self.reply_json(403, {'error': 'Local same-origin requests only'})
                    return False
                return True

            def do_GET(self):
                if self.allowed():
                    super().do_GET()

            def do_DELETE(self):
                if self.allowed():
                    super().do_DELETE()

            def do_POST(self):
                if self.allowed():
                    super().do_POST()
        try:
            return server.Server(('127.0.0.1', port), Handler)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, getattr(errno, 'WSAEADDRINUSE', -1), 10048, 10013) or port == 0:
                raise
            return server.Server(('127.0.0.1', 0), Handler)   # another program owns the port: never fight for it


# ---- self-test (no network unless mode='simulated', which is offline too) ---------------------------------------
def _canon(v):
    if isinstance(v, list):
        return [_canon(x) for x in v]
    if isinstance(v, dict):
        return {k: _canon(v[k]) for k in sorted(v)}
    return v


def rebuild(entry: dict, base: dict | None, rows: list) -> dict:
    """Python twin of the page bridge nbRebuild (build_desktop_windows.BRIDGE)."""
    r = entry['result']
    for key, n in (entry.get('delta') or {}).items():
        path = key.split('.')
        dst = r if len(path) == 1 else r['advanced']
        src = base if len(path) == 1 else base['advanced']
        dst[path[-1]] = src[path[-1]][:n] + dst[path[-1]]
    r['candles'] = rows[:entry['index'] + 1]
    r['path'] = r['confirmed']
    return r


class Client:
    """Minimal page-equivalent client of /api/desktop/analyze (tests, self-test, latency probe)."""
    def __init__(self, url: str, session: str):
        self.url, self.session, self.revision, self.rid = url, session, 0, 0
        self.rows: list = []
        self.cache: dict[int, dict] = {}
        self.last_ms = None

    def post(self, body: dict) -> tuple[int, dict]:
        self.rid += 1
        body = {'request_id': self.rid, 'session': self.session, **body}
        data = json.dumps(body, allow_nan=False).encode()
        req = urllib.request.Request(self.url + '/api/desktop/analyze', data=data, headers={'Content-Type': 'application/json'})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        self.last_ms = (time.perf_counter() - t0) * 1000
        return status, json.loads(raw)

    def sync(self, op: str, rows: list, **extra) -> dict:
        status, reply = self.post({'revision': self.revision + 1, 'sync': {'op': op, 'candles': rows, **extra}})
        assert status == 200 and reply['ok'], reply
        self.revision += 1
        return reply

    def open(self, rows: list) -> dict:
        self.rows, self.cache = list(rows), {}
        return self.sync('open', self.rows)

    def append(self, rows: list) -> dict:
        reply = self.sync('append', rows, base=len(self.rows))
        self.rows += rows
        return reply

    def rebase(self, at: int, rows: list) -> dict:
        reply = self.sync('rebase', rows, **{'from': at})
        self.rows = self.rows[:at] + rows
        self.cache = {k: v for k, v in self.cache.items() if k < at}
        return reply

    def analyze(self, index: int, count: int = 1, view: str = 'ui') -> list[dict]:
        base_i = max((k for k in self.cache if k < index), default=None) if view == 'ui' else None
        base = None
        if base_i is not None:
            b = self.cache[base_i]
            base = {'index': base_i, 'lens': {'events': len(b['events']), 'advanced.events': len(b['advanced']['events']),
                                              'advanced.roleChanges': len(b['advanced']['roleChanges']),
                                              'advanced.fvgs': len(b['advanced']['fvgs'])}}
        status, reply = self.post({'revision': self.revision, 'analyze': {'index': index, 'count': count, 'view': view, 'base': base}})
        assert status == 200 and reply['ok'], reply
        out, prev = [], self.cache.get(base_i) if base_i is not None else None
        for e in reply['entries']:
            r = e['result'] if view == 'full' else rebuild(e, prev, self.rows)
            prev = r
            if view == 'ui':
                self.cache[e['index']] = r
            out.append(r)
        return out


def comparable(result: dict) -> dict:
    r = copy.deepcopy(result)
    r.get('advanced', {}).pop('_state', None)
    return _canon(r)


def self_test(service: DesktopService, report: Path | None = None) -> dict:
    url, checks = service.url, {}

    def get(path):
        with urllib.request.urlopen(url + path, timeout=15) as r:
            return json.load(r)
    health = get('/api/health')
    assert health['ok'] and health['version'] == service.version and health['datasets'] >= 4, health
    checks['health'] = 'PASS'
    with urllib.request.urlopen(url + '/', timeout=15) as r:
        html = r.read().decode('utf-8')
    assert 'engine.js' not in html and 'advanced_engine.js' not in html
    with urllib.request.urlopen(url + '/studio.js', timeout=15) as r:
        studio = r.read().decode('utf-8')
    assert 'XMLHttpRequest' not in studio and 'createStream' not in studio and '/api/desktop/analyze' in studio
    for path in CORE_ROUTES:
        try:
            urllib.request.urlopen(url + path, timeout=15).close()
            raise AssertionError('core source served at ' + path)
        except urllib.error.HTTPError as e:
            assert e.code == 404, (path, e.code)
    checks['core_js_routes_404'] = len(CORE_ROUTES)
    rows = get('/api/datasets/btcusd-sample')['candles']
    # replay: incremental session (ui view + deltas) == native cold at every prefix, forward and backward
    c = Client(url, 'selftest:replay')
    c.open(rows)
    cold = {}
    for i in range(len(rows)):
        cold[i] = comparable(_cold(c, rows, i))
    for i in range(len(rows)):
        got = c.analyze(i)[0]
        assert comparable(got) == cold[i], f'replay prefix {i}'
    for i in (len(rows) - 1, 0, len(rows) // 2, 3):           # backward seeks restart the scrub cursor
        c.cache = {}
        assert comparable(c.analyze(i)[0]) == cold[i], f'seek {i}'
    checks['replay_prefixes'] = len(rows)
    # live (simulated append) + correction (rebase) through the same session
    live = Client(url, 'selftest:live')
    live.open(rows[:20])
    for i in range(20, len(rows)):
        live.append([rows[i]])
        assert comparable(live.analyze(i)[0]) == cold[i], f'live append {i}'
    k = len(rows) - 6
    revised = [dict(x) for x in rows]
    revised[k] = dict(revised[k], high=revised[k]['high'] + 50, revision=2)
    live.rebase(k, revised[k:])
    for i in range(k, len(rows)):
        assert comparable(live.analyze(i)[0]) == comparable(_cold(live, revised, i)), f'correction {i}'
    checks['live_appends'] = len(rows) - 20
    # late work is refused: an old revision is STALE, never applied
    status, reply = live.post({'revision': live.revision - 1, 'analyze': {'index': 0}})
    assert status == 409 and reply['code'] == 'STALE', reply
    checks['stale_revision'] = 'PASS'
    # crash recovery: kill the native process; the next request restarts it and replays the stored candles
    pid = service.engine.pid()
    _kill(pid)
    got = live.analyze(len(rows) - 1)[0]
    assert comparable(got) == comparable(_cold(live, revised, len(rows) - 1)), 'after native restart'
    assert service.engine.pid() not in (None, pid) and service.engine.restarts >= 1
    checks['crash_recovery'] = {'restarts': service.engine.restarts}
    if service.mode == 'simulated':
        key = 'simulated:BTCUSDT:M1'
        deadline = time.monotonic() + 60
        hist = None
        while time.monotonic() < deadline:
            hist = get('/api/live/history?subscription_id=' + key)
            if len(hist.get('candles') or []) >= 30:
                break
            time.sleep(0.2)
        assert hist and len(hist['candles']) >= 30, 'simulated gateway produced no history'
        g = Client(url, 'selftest:gateway')
        g.open(hist['candles'])
        first = hist['candles'][-1]['time']
        while time.monotonic() < deadline:          # a candle the gateway closes NOW (30x clock) enters as an append
            later = get('/api/live/history?subscription_id=' + key)
            fresh = [c for c in later['candles'] if c['time'] > first]
            if fresh and later['meta'].get('lineage_id') == hist['meta'].get('lineage_id'):
                break
            time.sleep(0.2)
        else:
            raise AssertionError('simulated gateway closed no new candle')
        rows = later['candles']
        g.append(fresh)
        assert [c['time'] for c in g.rows][-len(rows):] == [c['time'] for c in rows], 'gateway history is not an append'
        n = len(g.rows) - 1          # the gateway window may have slid (history_limit); the session keeps every candle
        assert comparable(g.analyze(n)[0]) == comparable(_cold(g, g.rows, n)), 'gateway live head'
        checks['gateway_simulated'] = {'history': len(hist['candles']), 'appended_live': len(fresh)}
    result = {'status': 'PASS', 'version': service.version, 'mode': service.mode, 'checks': checks,
              'engine': service.engine.status()}
    if report is not None:
        report.write_text(json.dumps(result, indent=1), encoding='utf-8')
    return result


def run_self_test(bundle: Path, home: Path, engine_cmd: list, report: Path, mode: str = 'replay') -> dict:
    """Lifecycle test used by both packaged entries: start -> self_test -> stop, then prove the stop was clean
    (native process gone, port closed, lock free), that a second instance is refused while one runs, and that a
    restart on the same data folder works."""
    first = DesktopService(bundle, home, engine_cmd, mode=mode, port=0)
    first.start()
    try:
        second = DesktopService(bundle, home, engine_cmd, mode=mode, port=0)
        try:
            second.start()
            raise AssertionError('second instance started while the first one runs')
        except AlreadyRunning:
            pass
        result = self_test(first)
        pid, port = first.engine.pid(), first.http.server_address[1]
    finally:
        first.stop()
    assert not _alive(pid), 'native engine still running after stop'
    assert port_free(port), 'HTTP port still bound after stop'
    import server
    assert server.LIVE is None and server.DESKTOP_ENGINE is None
    again = DesktopService(bundle, home, engine_cmd, mode='replay', port=0)
    again.start()
    try:
        with urllib.request.urlopen(again.url + '/api/health', timeout=15) as r:
            assert json.load(r)['ok']
    finally:
        again.stop()
    result['checks']['shutdown'] = {'native_exited': True, 'port_released': True, 'second_instance_refused': True,
                                    'restart_same_home': True}
    report.write_text(json.dumps(result, indent=1), encoding='utf-8')
    return result


def _cold(client: Client, rows: list, i: int) -> dict:
    """Reference: the native engine's original full-prefix calculate() through the same process (op cold)."""
    eng = __import__('server').DESKTOP_ENGINE
    hdr, payload = eng.call({'op': 'cold', 'candles': rows[:i + 1], 'end': i})
    assert hdr.get('ok'), hdr
    return json.loads(payload)


def _kill(pid: int) -> None:
    import signal
    if os.name == 'nt':
        import subprocess
        subprocess.run(['taskkill', '/F', '/PID', str(pid)], capture_output=True, check=False)
    else:
        os.kill(pid, signal.SIGKILL)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.05)


def _alive(pid: int) -> bool:
    if os.name == 'nt':
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259    # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def port_free(port: int) -> bool:
    import socket
    # No listener = free. A bind() probe also fails on TIME_WAIT leftovers of the connections we just served
    # (macOS/BSD), which is not a running server; connect() is refused exactly when nothing listens.
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(('127.0.0.1', port)) != 0
