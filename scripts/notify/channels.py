"""Alert channels of MSAS (Telegram, Gmail, Zalo): state, linking and a real test message. Never prints a secret.

    python scripts/notify/channels.py status
    python scripts/notify/channels.py listen telegram|zalo              (shows the chat id of whoever writes to the bot)
    python scripts/notify/channels.py test telegram|email|zalo --to <chat id or address> --i-confirm-real-send
    python scripts/notify/channels.py pair telegram|zalo                (MSAS must be running)
    python scripts/notify/channels.py pair email --to <address>         then the same with --code <code from the mail>

`test` and `listen` use the environment variables of this window and do not need the server. `status` and `pair` ask the running server
(--url, default from msas.config.json; MSAS_API_TOKEN is sent when set). Guide: docs/notify/SETUP_CHANNELS_VI.md"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from market_gateway import config as gateway_config  # noqa: E402
from notifications import ENV, api, create_transport, env_problem, section  # noqa: E402
from notifications.telegram import TransportError, redact  # noqa: E402

CHANNELS = tuple(ENV)
HINTS = {'auth': 'The token / App Password is wrong or was revoked. Create a new one and set the environment variable again.',
         'quota': 'The sending limit of this account is used up. Wait, or use another channel.',
         'unreachable': 'No connection to the service. Check the network, firewall or whether your provider blocks it.',
         'blocked': 'The user blocked the bot or never wrote to it first.',
         'uncertain': 'No answer came back: look at the phone / inbox before you send again.'}


def ask_server(url, action, body=None):
    """(status, JSON) or None when no server answers."""
    headers = {'Content-Type': 'application/json'}
    if os.environ.get('MSAS_API_TOKEN'):
        headers['Authorization'] = 'Bearer ' + os.environ['MSAS_API_TOKEN']
    req = urllib.request.Request(f'{url}/api/notify/{action}', data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:  # noqa: S310 - the owner's own server
            return r.status, json.load(r)
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.load(exc)
        except ValueError:
            return exc.code, {'error': f'HTTP {exc.code}'}
    except (OSError, ValueError):
        return None


def status(a, cfg) -> int:
    got = ask_server(a.url, 'status')
    if got and got[0] == 200 and got[1].get('available'):
        st = got[1]
        print(f"server {a.url}: alerts {'RUNNING' if st['running'] else 'NOT RUNNING (' + str(st['reason']) + ')'}")
    else:
        why = 'does not answer' if got is None else got[1].get('error') or got[1].get('reason')
        print(f'server {a.url}: {why}. State of this window and of the config file only:')
        st = api.status(cfg, None)
    for name, c in st['channels'].items():
        print(f"\n{name}: enabled={c['enabled']} secrets={'ok' if c['configured'] else c['problem']}")
        if c['held']:
            print(f"  ON HOLD ({c['hold_reason']}). {HINTS.get(c['hold_reason'], '')}")
        for key in ('last_error', 'poll_error'):
            if c[key]:
                print(f'  {key}: {c[key]}')
        if st['running']:
            ok = c['last_success_ms']
            print(f"  waiting={c['pending']} uncertain={c['uncertain']} dead={c['dead']} last success="
                  + (time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ok / 1000)) if ok else 'never'))
    for d in st['destinations']:
        print(f"\nlinked: {d['channel']} {d['address']}{' PAUSED' if d['paused'] else ''} kinds={','.join(d['rules']['kinds'])} lang={d['rules']['language']}")
    if st['running']:
        print('\nseries watched without a browser:', ', '.join(st['series']) or 'none')
    for p in st['problems']:
        print(f"PROBLEM {p['series']}: {p['error']}")
    return 0


def pair(a, cfg) -> int:
    body = {'channel': a.channel}
    if a.channel == 'email':
        if not a.to:
            print('refused: pass --to <address>')
            return 2
        body['address'] = a.to
    if a.code:
        if a.channel != 'email':
            print('refused: --code is for e-mail; send the code to the bot instead')
            return 2
        body['code'] = a.code
    got = ask_server(a.url, 'pair/confirm' if a.code else 'pair', body)
    if got is None:
        print(f'MSAS does not answer at {a.url}. Start it first (python run.py), then run this again.')
        return 1
    code, r = got
    if code != 200 or r.get('ok') is False:
        print('failed:', redact(r.get('error') or f"{r.get('kind')}: {r.get('detail')}"), HINTS.get(r.get('reason') or r.get('kind'), ''))
        return 1
    if a.code:
        print('linked.')
    elif a.channel == 'email':
        print(f"A code was sent to {r['address']}. Within 10 minutes run:\n  python scripts/notify/channels.py pair email --to <address> --code <code>")
    else:
        print(f"Send this to your {a.channel} bot within 10 minutes:\n  /start {r['code']}")
    return 0


def transport(channel, cfg):
    problem = env_problem(channel)
    if problem:
        print('refused:', problem, '(open a NEW PowerShell window after setting it)')
        return None
    return create_transport(channel, section(cfg)[channel])


def test(a, cfg) -> int:
    if not a.to or not a.i_confirm_real_send:
        print('refused: pass --to <chat id or address> and --i-confirm-real-send')
        return 2
    tx = transport(a.channel, cfg)
    if tx is None:
        return 2
    try:
        extra = {'subject': 'MSAS test'} if a.channel == 'email' else {}
        tx.send(a.to, api.TEST_TEXT['vi'] + '\n' + api.TEST_TEXT['en'], **extra)
    except TransportError as exc:
        print('send failed:', exc.reason or exc.kind, redact(exc.detail), '\n' + HINTS.get(exc.reason or exc.kind, ''))
        return 1
    print('sent: the service accepted the message. Check the phone / inbox (for e-mail also Spam).')
    return 0


def listen(a, cfg) -> int:
    if a.channel == 'email':
        print('refused: MSAS never reads a mailbox. Link an address with: pair email --to <address>')
        return 2
    tx = transport(a.channel, cfg)
    if tx is None:
        return 2
    print(f'Write any message to your {a.channel} bot now. Stop with Ctrl+C. (Stop MSAS first: only one program can read the bot.)', flush=True)
    offset, seen, end = None, set(), time.monotonic() + a.seconds
    while time.monotonic() < end:
        try:
            updates = tx.get_updates(offset, 10)
        except TransportError as exc:
            print('failed:', exc.reason or exc.kind, redact(exc.detail), '\n' + HINTS.get(exc.reason or exc.kind, ''))
            return 1
        for u in updates:
            if isinstance(u.get('update_id'), int):
                offset = u['update_id'] + 1
            chat = (u.get('message') or {}).get('chat') or {}
            if chat.get('id') is not None and chat['id'] not in seen:
                seen.add(chat['id'])
                print('chat id:', chat['id'], '| type:', chat.get('type') or chat.get('chat_type') or '-', flush=True)
        if not updates:
            time.sleep(0.5)
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):      # a cp1252 console cannot print Vietnamese
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--config', help='path to a config JSON (default: msas.config.json)')
    ap.add_argument('--url', help='address of the running MSAS server')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status')
    for name in ('pair', 'test', 'listen'):
        p = sub.add_parser(name)
        p.add_argument('channel', choices=CHANNELS)
        if name != 'listen':
            p.add_argument('--to', help='chat id or e-mail address')
        if name == 'pair':
            p.add_argument('--code', help='code from the mail')
        if name == 'test':
            p.add_argument('--i-confirm-real-send', action='store_true', help='required: a real message is sent')
        if name == 'listen':
            p.add_argument('--seconds', type=int, default=300)
    a = ap.parse_args(argv)
    try:
        cfg = gateway_config.load(a.config)
    except (ValueError, OSError) as exc:
        print('msas.config.json:', redact(exc))
        return 2
    host = cfg['server']['host']
    a.url = (a.url or f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{cfg['server']['port']}").rstrip('/')
    try:
        return {'status': status, 'pair': pair, 'test': test, 'listen': listen}[a.cmd](a, cfg)
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    sys.exit(main())
