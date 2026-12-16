"""Process isolation mode (manifest `isolation: "process"`): the plugin runs in its own `python -I` child.

What this buys: a REAL per-call timeout (the child is killed), crash/hang/memory containment, no
inherited environment (so no secrets), no network or secret capability, bounded IPC (one JSON line each
way, request <= 1 MiB, reply <= 64 KiB) and best-effort OS limits (Windows Job Object: memory, one
process, kill-on-close; POSIX rlimits). What it does NOT buy: it is not a security sandbox. The child
can still read any file the account can read and burn CPU; the audit hook in plugins/_child.py is a
deterrent for ordinary Python code only. That is why only bundled, reviewed plugins can ever load and
untrusted third-party code stays rejected (docs/v7/PLUGIN_SDK.md)."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from .registry import PluginError

CHILD = Path(__file__).resolve().parent / '_child.py'
ROOT = Path(__file__).resolve().parent.parent
MAX_REQUEST = 1 << 20
MAX_REPLY = 64 << 10
MEMORY_LIMIT = 256 << 20


class PluginReportedError(RuntimeError):
    """The plugin code raised inside a healthy child: the child stays up."""


class ProcessPlugin:
    ipc_slack_s = 0.25          # added to the manifest budget: pipe round trip is part of the measured call

    def __init__(self, manifest: dict, config: dict, data_dir, *, entry_prefixes=('plugins.builtin.',), sys_path=(),
                 startup_timeout: float = 20.0, memory_limit: int = MEMORY_LIMIT, log=print):
        if getattr(sys, 'frozen', False):
            raise PluginError('process isolation is unavailable in a frozen build (no separate interpreter)')
        if data_dir is None:
            raise PluginError('process isolation needs a data directory')
        mod, _, attr = manifest['entrypoint'].partition(':')
        if not mod.startswith(tuple(entry_prefixes)):
            raise PluginError('entrypoint outside plugins.builtin')
        self.id, self.m, self.config, self.log = manifest['id'], manifest, config, log
        self.entry, self.sys_path = manifest['entrypoint'], [str(p) for p in sys_path]
        self.data_root = Path(data_dir)
        self.dir = self.data_root / self.id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.timeout = float(manifest['budget']['max_ms_per_call']) / 1000.0 + self.ipc_slack_s
        self.startup_timeout, self.memory_limit = float(startup_timeout), int(memory_limit)
        self.proc = None
        self.rq: queue.Queue = queue.Queue()
        self.job = None
        self.limits: list[str] = []
        self.limit_error = None
        self.starts = self.kills = self.exits = 0
        self.last_pid = None
        self._seq = 0
        self._spawn_s = 0.0
        self._lock = threading.Lock()        # one call at a time (the slot worker is the only caller)
        self._klock = threading.Lock()       # _kill() may run from the watchdog thread
        self._timed_out = False

    # ---- lifecycle ---------------------------------------------------------------------------------------------
    def _env(self) -> dict:
        env = {'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1'}
        if os.name == 'nt':
            env['SYSTEMROOT'] = os.environ.get('SYSTEMROOT', r'C:\Windows')     # required to start; carries no secret
        return env

    def _spawn(self) -> None:
        t0 = time.perf_counter()
        exe = getattr(sys, '_base_executable', sys.executable) or sys.executable   # not the venv launcher: it forks a child
        kw: dict = {}
        if os.name == 'nt':
            kw['creationflags'] = 0x08000000 | 0x00000200                  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
        else:
            def limits():
                import resource
                pairs = [(resource.RLIMIT_FSIZE, 64 << 20), (resource.RLIMIT_NOFILE, 64), (resource.RLIMIT_CORE, 0)]
                if sys.platform != 'darwin':        # macOS counts the dyld shared cache in RLIMIT_AS: a 256 MiB cap kills the interpreter
                    pairs.insert(0, (resource.RLIMIT_AS, self.memory_limit))
                for res, val in pairs:
                    resource.setrlimit(res, (val, val))
            kw['preexec_fn'], kw['start_new_session'] = limits, True
        self.proc = subprocess.Popen([exe, '-I', '-B', str(CHILD)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=self._env(), cwd=str(self.dir), close_fds=True, **kw)
        self.starts += 1
        self.last_pid = self.proc.pid
        self.rq = queue.Queue()
        threading.Thread(target=self._reader, args=(self.proc, self.rq), name=f'plugin-{self.id}-io', daemon=True).start()
        self._apply_limits()
        init = {'init': {'id': self.id, 'entrypoint': self.entry, 'config': self.config, 'root': str(ROOT),
                         'sys_path': self.sys_path, 'data_root': str(self.data_root), 'data_dir': str(self.dir),
                         'fs_scope': self.m['permissions']['filesystem']['scope']}}
        self._send(init)
        ready = self._wait(None, self.startup_timeout)
        if not ready.get('ready'):
            raise RuntimeError('child init failed: ' + str(ready.get('err')))
        self._spawn_s += time.perf_counter() - t0

    def _apply_limits(self) -> None:
        self.limits, self.limit_error = [], None
        if os.name != 'nt':
            self.limits = ['rlimit:fsize=64MiB', 'rlimit:nofile=64']
            if sys.platform == 'darwin':
                self.limit_error = 'memory_limit_not_enforced_on_macos'     # honest: wall-clock kill and fsize/nofile only
            else:
                self.limits.insert(0, f'rlimit:as={self.memory_limit >> 20}MiB')
            return
        try:
            self.job = _windows_job(self.proc, self.memory_limit)
            self.limits = [f'job:memory={self.memory_limit >> 20}MiB', 'job:active_process=1', 'job:kill_on_close']
        except Exception as exc:                        # e.g. the host is already in a job that forbids nesting
            self.limit_error = type(exc).__name__
            self.log(f'[plugin:{self.id}] process limits not applied ({self.limit_error}); wall-clock kill still active')

    @staticmethod
    def _reader(proc, rq) -> None:
        try:
            for line in iter(lambda: proc.stdout.readline(MAX_REPLY + 1), b''):
                if len(line) > MAX_REPLY or not line.endswith(b'\n'):
                    rq.put({'err': 'ReplyTooLarge', 'fatal': True})
                    break
                try:
                    rq.put(json.loads(line))
                except ValueError:
                    rq.put({'err': 'BadReply', 'fatal': True})
                    break
        except (OSError, ValueError):
            pass
        rq.put(None)                                   # EOF: the child is gone

    def _send(self, obj) -> None:
        data = (json.dumps(obj, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
        if len(data) > MAX_REQUEST:
            raise ValueError('payload larger than the IPC bound')
        proc = self.proc
        if proc is None:
            raise RuntimeError('child exited')
        proc.stdin.write(data)
        proc.stdin.flush()

    def _wait(self, rid, timeout: float) -> dict:
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            try:
                msg = self.rq.get(timeout=max(left, 0.001))
            except queue.Empty:
                raise TimeoutError('plugin call timed out') from None
            if msg is None:
                raise RuntimeError('child exited')
            if 'log' in msg:
                self.log(f'[plugin:{self.id}] {str(msg["log"])[:300]}')
                continue
            if msg.get('fatal'):
                raise RuntimeError(msg['err'])
            if rid is None or msg.get('id') == rid:
                return msg                              # a stale reply of an earlier (killed) call never matches

    def _watchdog_kill(self) -> None:
        self._timed_out = True
        self._kill()

    def _kill(self) -> None:
        with self._klock:
            proc, self.proc = self.proc, None
            job, self.job = self.job, None
        if proc is None:
            return
        self.kills += 1
        try:
            proc.kill()
        except OSError:
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                stream.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        if job is not None:
            _close_handle(job)

    # ---- plugin interface (called from the slot worker thread only) ---------------------------------------------
    def handle(self, kind, payload) -> None:
        with self._lock:
            watchdog = None
            self._timed_out = False
            try:
                if self.proc is None or self.proc.poll() is not None:
                    if self.proc is not None:
                        self.exits += 1
                        self._kill()
                    watchdog = threading.Timer(self.startup_timeout + self.timeout, self._watchdog_kill)
                    watchdog.daemon = True
                    watchdog.start()
                    self._spawn()
                    watchdog.cancel()
                self._seq += 1
                rid = self._seq
                watchdog = threading.Timer(self.timeout, self._watchdog_kill)   # real timeout: also frees a blocked pipe write
                watchdog.daemon = True
                watchdog.start()
                self._send({'id': rid, 'kind': kind, 'payload': payload})
                reply = self._wait(rid, self.timeout)
                if 'err' in reply:
                    raise PluginReportedError(str(reply['err']))
            except TimeoutError:
                self._kill()
                raise
            except PluginReportedError:
                raise
            except (OSError, RuntimeError, ValueError, AttributeError) as exc:
                if self._timed_out:
                    raise TimeoutError('plugin call timed out') from None
                if not isinstance(exc, ValueError):     # ValueError = refused before anything was sent
                    self._kill()                        # EOF / broken pipe / bad reply: the next call starts a fresh child
                raise
            finally:
                if watchdog is not None:
                    watchdog.cancel()

    def take_overhead_s(self) -> float:
        """Spawn/handshake time of the last call: not part of the plugin's own call budget."""
        s, self._spawn_s = self._spawn_s, 0.0
        return s

    def close(self) -> None:
        proc = self.proc
        if proc is not None:
            try:
                proc.stdin.close()                      # EOF: a healthy child leaves by itself
                proc.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self._kill()

    def status(self) -> dict:
        return {'pid': self.last_pid, 'starts': self.starts, 'kills': self.kills, 'exits': self.exits,
                'limits': list(self.limits), 'limit_error': self.limit_error,
                'call_timeout_s': round(self.timeout, 3)}


# ---- Windows Job Object (ctypes; best effort) ------------------------------------------------------------------------
def _close_handle(h) -> None:
    try:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
    except Exception:
        pass


def _windows_job(proc, memory_limit: int):
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)

    class BASIC(ctypes.Structure):
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                    ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                    ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]

    class IOC(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ('ro', 'wo', 'oo', 'rb', 'wb', 'ob')]

    class EXT(ctypes.Structure):
        _fields_ = [('Basic', BASIC), ('Io', IOC), ('ProcessMemoryLimit', ctypes.c_size_t),
                    ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
                    ('PeakJobMemoryUsed', ctypes.c_size_t)]
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), 'CreateJobObject')
    info = EXT()
    # PROCESS_MEMORY | ACTIVE_PROCESS | KILL_ON_JOB_CLOSE | DIE_ON_UNHANDLED_EXCEPTION
    info.Basic.LimitFlags = 0x100 | 0x8 | 0x2000 | 0x400
    info.Basic.ActiveProcessLimit = 1
    info.ProcessMemoryLimit = memory_limit
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        err = ctypes.get_last_error()
        _close_handle(job)
        raise OSError(err, 'SetInformationJobObject')
    if not k32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle))):
        err = ctypes.get_last_error()
        _close_handle(job)
        raise OSError(err, 'AssignProcessToJobObject')
    return job
