"""Local diagnostics: Prometheus text exposition and a JSON snapshot. No external telemetry, no network.

Every function is best-effort: a missing or failing part is skipped, never raised. Series state is read
only through `Series.status_view()` (one short lock hold per series); the ring size is a lock-free len()."""
from __future__ import annotations

import os
import re
import sys
import time

STATUSES = ('live', 'stale', 'gap', 'backfilling', 'reconnecting', 'error', 'source_changed', 'offline')
_ESC = str.maketrans({'\\': '\\\\', '"': '\\"', '\n': '\\n'})


_SECRET_VALUE = re.compile(r'(?i)(?<![A-Za-z0-9])([A-Za-z0-9_.-]*(?:token|key|secret|passw|signature|auth|credential)[A-Za-z0-9_.-]*[=:]\s*)(?:Bearer\s+)?[^\s&"\',;]+')
_BEARER = re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}')
_BOT_TOKEN = re.compile(r'(?:bot)?\d{6,}:[A-Za-z0-9_-]{20,}')
_URL_CRED = re.compile(r'(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@')
_SECRET_ENV = ('MSAS_API_TOKEN', 'MSAS_TELEGRAM_BOT_TOKEN', 'MSAS_ZALO_BOT_TOKEN', 'MSAS_GMAIL_APP_PASSWORD', 'WEBHOOK_TOKEN')


def redact(obj):
    """Copy of JSON-like `obj` with credential-looking text masked: `token=...`, `Authorization`/Bearer values,
    Telegram bot tokens, user:password@ in URLs, and the exact values of the known secret environment variables."""
    found = [v for v in (os.environ.get(k) for k in _SECRET_ENV) if v]
    exact = [v for v in (*found, *(''.join(v.split()) for v in found)) if len(v) >= 8]   # Gmail App Passwords: with and without spaces
    if isinstance(obj, str):
        for v in exact:
            obj = obj.replace(v, '***')
        obj = _URL_CRED.sub(r'\1***@', obj)
        obj = _BEARER.sub('Bearer ***', obj)
        obj = _SECRET_VALUE.sub(lambda m: m.group(1) + '***', obj)
        return _BOT_TOKEN.sub('***', obj)
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    return obj


def _lbl(**kv) -> str:
    return '{' + ','.join(f'{k}="{str(v).translate(_ESC)}"' for k, v in kv.items()) + '}'


def _num(v):
    if isinstance(v, bool):
        return int(v)
    return v if isinstance(v, (int, float)) and v == v and abs(v) != float('inf') else None


def process_rss_bytes() -> int | None:
    try:
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                            ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                            ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                            ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                            ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]
            k32 = ctypes.WinDLL('kernel32', use_last_error=True)
            psapi = ctypes.WinDLL('psapi', use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.GetCurrentProcess.argtypes = []
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return int(pmc.WorkingSetSize)
            return None
        with open('/proc/self/statm') as fh:
            return int(fh.read().split()[1]) * os.sysconf('SC_PAGE_SIZE')
    except Exception:
        return None


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def snapshot(mgr, plugin_host=None) -> dict:
    """JSON-serialisable view; keys absent when the source part is missing."""
    out: dict = {'time_ms': time.time_ns() // 1_000_000}
    series = []
    for s in _safe(lambda: list(mgr.series.values()), []):
        v = _safe(s.status_view)
        if isinstance(v, dict):
            v = dict(v)
            v['ring_size'] = _safe(lambda: len(s.ring))
            v.pop('partial', None)
            series.append(v)
    out['series'] = series
    out['hubs'] = _safe(lambda: [h.status() for h in list(mgr.hubs.values()) if hasattr(h, 'status')], [])
    eng = getattr(mgr, 'engine', None)
    out['engine'] = _safe(eng.status) if eng is not None else None
    out['signal_listeners'] = _safe(lambda: len(mgr.signal_listeners))
    out['process'] = {'rss_bytes': process_rss_bytes(), 'cpu_seconds': round(time.process_time(), 3)}
    if plugin_host is not None:
        out['plugins'] = _safe(plugin_host.health, [])
    return redact(out)


def metrics(mgr, plugin_host=None) -> str:
    """Prometheus text exposition (version 0.0.4). Never raises."""
    lines: list[str] = []
    seen: set[str] = set()

    def put(name, value, help_, typ='gauge', **labels):
        v = _num(value)
        if v is None:
            return
        if name not in seen:
            seen.add(name)
            lines.append(f'# HELP {name} {help_}')
            lines.append(f'# TYPE {name} {typ}')
        lines.append(f'{name}{_lbl(**labels) if labels else ""} {v}')

    try:
        snap = snapshot(mgr, plugin_host)
    except Exception:
        snap = {'series': [], 'hubs': [], 'engine': None, 'process': {}}
    for v in snap.get('series', []):
        sk = v.get('series_key') or v.get('subscription_id') or ''
        base = {'series': sk}
        for st in STATUSES:
            put('msas_series_status', 1 if v.get('status') == st else 0, 'One-hot series status', series=sk, status=st)
        if v.get('status') not in STATUSES and v.get('status') is not None:
            put('msas_series_status', 1, 'One-hot series status', series=sk, status=str(v['status']))
        for tr in ('ws', 'rest'):
            put('msas_series_transport', 1 if v.get('transport') == tr else 0, 'Active transport (one-hot)', series=sk, transport=tr)
        put('msas_series_freshness_ms', v.get('freshness_ms'), 'Milliseconds since newest information', **base)
        put('msas_series_closed_rows', v.get('closed_rows'), 'Closed candles retained', **base)
        put('msas_series_gaps', v.get('gaps'), 'Known gaps in closed history', **base)
        st = v.get('structure') if isinstance(v.get('structure'), dict) else {}
        put('msas_series_structure_uncertain', 1 if st.get('continuity') == 'uncertain' else 0,
            'Closed history keeps a hole next to which structure is uncertain (I08)', **base)
        put('msas_series_cached', 1 if v.get('cached') else 0, 'Chart shows stored history, provider unreachable', **base)
        put('msas_series_quarantined_rows', v.get('quarantined_rows'), 'Invalid candles rejected and never stored', **base)
        par = (v.get('native_final') or {}).get('live_parity') or {}
        for k in ('compared', 'equal', 'corrected', 'missing_reference'):
            put(f'msas_series_native_final_{k}_total', par.get(k), f'Native finals {k} vs settled REST (I10)', 'counter', **base)
        put('msas_series_stream_errors_total', v.get('stream_errors'), 'WebSocket errors', 'counter', **base)
        put('msas_series_quiet_retries', v.get('quiet_retries'), 'Consecutive quiet retries', **base)
        put('msas_series_listeners', v.get('listeners'), 'Connected SSE listeners', **base)
        put('msas_series_ring_size', v.get('ring_size'), 'Replay ring length', **base)
    for h in snap.get('hubs', []):
        lb = {'provider': h.get('provider', '')}
        put('msas_hub_up', h.get('up'), 'WebSocket hub connected', **lb)
        put('msas_hub_connects_total', h.get('connects'), 'Hub connect attempts', 'counter', **lb)
        put('msas_hub_messages_total', h.get('messages'), 'Hub messages received', 'counter', **lb)
        put('msas_hub_errors_total', h.get('errors'), 'Hub errors', 'counter', **lb)
        put('msas_hub_streams', h.get('streams'), 'Hub routed streams', **lb)
    e = snap.get('engine')
    if isinstance(e, dict):
        put('msas_engine_running', e.get('running'), 'Engine worker process alive')
        put('msas_engine_queued', e.get('queued'), 'Engine queue length')
        put('msas_engine_restarts_total', e.get('restarts'), 'Engine worker restarts', 'counter')
        put('msas_engine_errors_total', e.get('errors'), 'Engine worker errors', 'counter')
        put('msas_engine_ms_p50', e.get('engine_ms_p50'), 'Engine call time p50 (ms)')
        put('msas_engine_ms_p95', e.get('engine_ms_p95'), 'Engine call time p95 (ms)')
        put('msas_engine_roundtrip_ms_p95', e.get('roundtrip_ms_p95'), 'Engine queue+call roundtrip p95 (ms)')
    put('msas_signal_listeners', snap.get('signal_listeners'), 'Registered signal listeners')
    p = snap.get('process', {})
    put('msas_process_resident_memory_bytes', p.get('rss_bytes'), 'Resident set size')
    put('msas_process_cpu_seconds_total', p.get('cpu_seconds'), 'Process CPU seconds', 'counter')
    for ph in snap.get('plugins', []) or []:
        lb = {'plugin': ph.get('id', '')}
        for st in ('ok', 'degraded', 'open', 'stalled', 'refused'):
            put('msas_plugin_state', 1 if ph.get('state') == st else 0, 'One-hot plugin state', plugin=lb['plugin'], state=st)
        put('msas_plugin_queue', ph.get('queue'), 'Plugin queue length', **lb)
        put('msas_plugin_processed_total', ph.get('processed'), 'Plugin calls ok', 'counter', **lb)
        put('msas_plugin_failures_total', ph.get('failures'), 'Plugin failures', 'counter', **lb)
        put('msas_plugin_dropped_replaceable_total', ph.get('dropped_replaceable'), 'Dropped replaceable items', 'counter', **lb)
        put('msas_plugin_dropped_critical_total', ph.get('dropped_critical'), 'Dropped closed-candle/signal items', 'counter', **lb)
        put('msas_plugin_call_ms_p95', ph.get('call_ms_p95'), 'Plugin call time p95 (ms)', **lb)
        put('msas_plugin_delivery_lossy', 1 if ph.get('delivery') == 'lossy' else 0, 'Critical events were dropped for this plugin (best-effort delivery)', **lb)
        put('msas_plugin_process_isolated', 1 if ph.get('isolation') == 'process' else 0, 'Plugin runs in a bounded child process (not a sandbox)', **lb)
    return '\n'.join(lines) + '\n'


class Profiler:
    """Off by default. `with Profiler(dir, cpu=True, mem=False):` writes profile-<ts>.pstats / mem-<ts>.txt into `dir`."""

    def __init__(self, out_dir, cpu: bool = False, mem: bool = False, top: int = 25):
        self.dir, self.cpu, self.mem, self.top = out_dir, cpu, mem, top
        self.files: list = []
        self._prof = None

    def __enter__(self):
        if self.cpu:
            import cProfile
            self._prof = cProfile.Profile()
            self._prof.enable()
        if self.mem:
            import tracemalloc
            tracemalloc.start()
        return self

    def __exit__(self, *exc):
        from pathlib import Path
        stamp = time.strftime('%Y%m%dT%H%M%S')
        if self.cpu or self.mem:
            Path(self.dir).mkdir(parents=True, exist_ok=True)
        if self._prof is not None:
            self._prof.disable()
            f = Path(self.dir) / f'profile-{stamp}.pstats'
            self._prof.dump_stats(str(f))
            self.files.append(f)
        if self.mem:
            import tracemalloc
            snap = tracemalloc.take_snapshot()
            tracemalloc.stop()
            f = Path(self.dir) / f'mem-{stamp}.txt'
            f.write_text('\n'.join(str(s) for s in snap.statistics('lineno')[:self.top]), encoding='utf-8')
            self.files.append(f)
        return False
