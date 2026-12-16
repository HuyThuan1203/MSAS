"""Child side of process isolation (started by plugins.isolated as `python -I -B _child.py`).

Protocol: JSON lines on stdin/stdout, every line bounded. First line: {"init": {...}}; then
{"id", "kind", "payload"} -> {"id", "ok": true} | {"id", "err": "ExceptionName"}; {"log": "..."} lines
are forwarded to the host log. stdin EOF ends the child.

The audit hook below is a DETERRENT, not a sandbox: it refuses sockets, new processes, ctypes and
writes outside the plugin data directory for ordinary Python code. Native code, reads of any file the
account can read, and CPU/IO use are NOT contained here. Untrusted third-party plugins stay rejected."""
import json
import os
import sys

MAX_LINE = 1 << 20          # one request line (JSON) at most 1 MiB

_DENY_PREFIX = ('socket.', 'subprocess.', 'ctypes.dl', 'ctypes.call_function', 'ctypes.string_at', 'ctypes.wstring_at',
                'ctypes.addressof', 'ctypes.cdata', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.fork', 'os.system',
                'os.startfile', 'webbrowser.', 'msvcrt.', 'winreg.', 'winapi.', 'multiprocessing.', 'pty.spawn',
                'urllib.Request', 'http.client.', 'ftplib.', 'smtplib.', 'telnetlib.', 'imaplib.', 'poplib.')
_WRITE_PATH_EVENTS = {'os.remove': 1, 'os.rmdir': 1, 'os.mkdir': 1, 'os.chmod': 1, 'os.truncate': 1, 'os.utime': 1,
                      'os.rename': 2, 'os.symlink': 2, 'os.link': 2, 'os.chown': 1, 'os.mkfifo': 1, 'os.mknod': 1,
                      'shutil.copyfile': 2, 'shutil.copymode': 2, 'shutil.copystat': 2, 'shutil.copytree': 2,
                      'shutil.rmtree': 1, 'shutil.move': 2, 'shutil.make_archive': 2, 'shutil.unpack_archive': 2}
_WRITE_FLAGS = getattr(os, 'O_WRONLY', 1) | getattr(os, 'O_RDWR', 2) | getattr(os, 'O_CREAT', 0x40) | \
    getattr(os, 'O_APPEND', 0x400) | getattr(os, 'O_TRUNC', 0x200)


def _install_audit(data_dir: str) -> None:
    root = os.path.normcase(os.path.realpath(data_dir))

    def inside(p) -> bool:
        if isinstance(p, int):                      # an already open descriptor was audited when it was opened
            return True
        try:
            q = os.path.normcase(os.path.realpath(os.fsdecode(p)))
        except (TypeError, ValueError):
            return False
        return q == root or q.startswith(root + os.sep)

    def hook(event, args):
        if event.startswith(_DENY_PREFIX):
            raise PermissionError('plugin child: ' + event + ' is not allowed')
        n = _WRITE_PATH_EVENTS.get(event)
        if n:
            for a in args[:n]:
                if not inside(a):
                    raise PermissionError('plugin child: ' + event + ' outside the plugin data directory')
        elif event == 'open' and len(args) >= 3:
            path, mode, flags = args[0], args[1], args[2]
            writes = any(c in (mode or '') for c in 'wax+') if isinstance(mode, str) else False
            if isinstance(flags, int) and flags & _WRITE_FLAGS:
                writes = True
            if writes and not inside(path):
                raise PermissionError('plugin child: write outside the plugin data directory')
    sys.addaudithook(hook)


def main() -> int:
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = open(os.devnull, 'w')              # plugin prints must not corrupt the protocol
    sys.stdin = open(os.devnull, 'r')

    def send(obj) -> None:
        out.write((json.dumps(obj, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8'))
        out.flush()
    try:
        init = json.loads(inp.readline(MAX_LINE))['init']
        data_dir = init['data_dir']
        os.makedirs(data_dir, exist_ok=True)
        os.chdir(data_dir)
        _install_audit(data_dir)
        for p in [init['root'], *init.get('sys_path', [])]:
            sys.path.insert(0, p)
        import importlib
        from plugins.runtime import Context
        mod, _, attr = init['entrypoint'].partition(':')
        man = {'id': init['id'], 'permissions': {'network': {'hosts': []}, 'filesystem': {'scope': init['fs_scope']},
                                                 'secrets': []}}
        ctx = Context(man, init['config'], init['data_root'], {}, None, lambda m: send({'log': m}))
        plugin = getattr(importlib.import_module(mod), attr)(ctx)
        if not callable(getattr(plugin, 'handle', None)):
            raise TypeError('no handle')
        send({'ready': True, 'pid': os.getpid()})
    except BaseException as exc:                    # init failure is reported, then the child ends
        try:
            send({'ready': False, 'err': type(exc).__name__})
        except Exception:
            pass
        return 2
    while True:
        line = inp.readline(MAX_LINE + 1)
        if not line:
            break                                   # host closed stdin
        if len(line) > MAX_LINE or not line.endswith(b'\n'):
            return 4                                # the host never sends this; desynchronised: end, host restarts us
        rid = None
        try:
            msg = json.loads(line)
            rid = msg.get('id')
            plugin.handle(msg['kind'], msg['payload'])
            send({'id': rid, 'ok': True})
        except Exception as exc:                    # BaseException (SystemExit, MemoryError is an Exception) ends the child
            try:
                send({'id': rid, 'err': type(exc).__name__})
            except Exception:
                return 3
    close = getattr(plugin, 'close', None)
    if close:
        try:
            close()
        except Exception:
            pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
