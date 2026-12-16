"""One configurable misbehaving plugin: behaviour comes from payload['mode']. Results go to <data dir>/res.jsonl."""
import json
import os
import time


class Multi:
    def __init__(self, ctx):
        self.ctx = ctx
        self.res = ctx.path('res.jsonl')

    def note(self, **kw):
        with open(self.res, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(kw) + '\n')

    def handle(self, kind, payload):
        mode = payload.get('mode', 'ok')
        if mode == 'ok':
            self.note(kind=kind, n=payload.get('n'), event_id=payload.get('event_id'))
        elif mode == 'sleep':
            time.sleep(payload['s'])
        elif mode == 'hang':
            while True:
                pass
        elif mode == 'crash':
            os._exit(3)
        elif mode == 'raise':
            raise RuntimeError('boom')
        elif mode == 'write_outside':
            with open(payload['path'], 'w') as fh:
                fh.write('x')
        elif mode == 'ctx_escape':
            self.ctx.path('../escape.txt')
        elif mode == 'connect':
            import socket
            socket.create_connection(('127.0.0.1', 9), timeout=1)
        elif mode == 'spawn':
            import subprocess
            subprocess.run(['cmd' if os.name == 'nt' else 'sh', '-c', 'echo x'], check=False)
        elif mode == 'env':
            self.note(env=sorted(os.environ), cwd=os.getcwd())
        elif mode == 'secret':
            self.ctx.secret('ANY_SECRET')
        elif mode == 'alloc':
            self.note(alloc=len(bytearray(payload['mb'] << 20)))
        elif mode == 'print':
            print('this must not corrupt the protocol')
            self.note(printed=True)
        else:
            raise ValueError(mode)


def create(ctx):
    return Multi(ctx)
