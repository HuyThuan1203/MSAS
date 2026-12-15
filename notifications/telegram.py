"""Telegram Bot API transport (sendMessage / getUpdates) + scriptable FakeTransport.

The real transport is only built by `attach()` when env MSAS_TELEGRAM_BOT_TOKEN is set AND
notifications.telegram.enabled is true. Nothing here logs or stores a token."""
from __future__ import annotations

import json
import re
import socket
import urllib.error
import urllib.request

TOKEN_RE = re.compile(r'(?:bot)?\d{6,}:[A-Za-z0-9_-]{20,}')
MD2_SPECIAL = '_*[]()~`>#+-=|{}.!\\'


def redact(text, token=None) -> str:
    s = str(text)
    if token:
        s = s.replace(token, '***')
    return TOKEN_RE.sub('***', s)


def escape_mdv2(text: str) -> str:
    return ''.join('\\' + ch if ch in MD2_SPECIAL else ch for ch in text)


class TransportError(Exception):
    """kind: retry | rate_limited | dead | blocked | uncertain."""

    def __init__(self, kind, detail='', retry_after=None):
        super().__init__(f'{kind}: {detail}')
        self.kind, self.detail, self.retry_after = kind, str(detail), retry_after


def default_fetch(url: str, data: bytes, timeout: float):
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https api.telegram.org URL)
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def classify(status: int, body: dict) -> TransportError:
    desc = str(body.get('description', ''))
    params = body.get('parameters') or {}
    if status == 429:
        return TransportError('rate_limited', desc, float(params.get('retry_after', 1)))
    if status == 403:
        return TransportError('blocked', desc)
    if status in (400, 404) and ('chat not found' in desc.lower() or 'user is deactivated' in desc.lower()):
        return TransportError('dead', desc)
    if status >= 500:
        return TransportError('retry', f'HTTP {status} {desc}')
    return TransportError('dead', f'HTTP {status} {desc}')  # other 4xx: the request itself is wrong


class TelegramTransport:
    API = 'https://api.telegram.org'

    def __init__(self, token: str, fetch=default_fetch, timeout: float = 10.0):
        if not token:
            raise ValueError('token required')
        self._token, self._fetch, self.timeout = token, fetch, timeout

    def _call(self, method: str, payload: dict, timeout=None) -> dict:
        url = f'{self.API}/bot{self._token}/{method}'
        try:
            status, raw = self._fetch(url, json.dumps(payload).encode(), timeout or self.timeout)
        except urllib.error.URLError as exc:
            reason = exc.reason
            # connection never established -> the request was not sent -> safe to retry
            if isinstance(reason, (socket.gaierror, ConnectionRefusedError)):
                raise TransportError('retry', redact(reason, self._token)) from None
            raise TransportError('uncertain', redact(reason, self._token)) from None
        except (socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            # request may have reached Telegram: ambiguous, never auto-resent
            raise TransportError('uncertain', redact(f'{type(exc).__name__}: {exc}', self._token)) from None
        try:
            body = json.loads(raw.decode('utf-8'))
        except ValueError:
            body = {}
        if status == 200 and body.get('ok'):
            return body.get('result')
        raise classify(status, body)

    def send(self, chat_id, text, reply_to=None, parse_mode=None) -> str:
        payload = {'chat_id': chat_id, 'text': text[:4096], 'disable_web_page_preview': True}
        if parse_mode:
            payload['parse_mode'] = parse_mode
        if reply_to:
            payload['reply_to_message_id'] = int(reply_to)
            payload['allow_sending_without_reply'] = True
        return str(self._call('sendMessage', payload)['message_id'])

    def get_updates(self, offset=None, timeout: int = 25) -> list:
        payload = {'timeout': timeout, 'allowed_updates': ['message']}
        if offset is not None:
            payload['offset'] = offset
        return self._call('getUpdates', payload, timeout=timeout + 10) or []


class FakeTransport:
    """Records calls. `script`: list consumed per send(); None = success, TransportError = raise it,
    callable(call) = custom. Exhausted script = success."""

    def __init__(self, script=None, clock=None):
        self.script = list(script or [])
        self.calls: list[dict] = []
        self.updates: list[dict] = []
        self.clock = clock
        self._next_id = 1000
        self.photos: list = []

    def send(self, chat_id, text, reply_to=None, parse_mode=None) -> str:
        call = {'chat_id': str(chat_id), 'text': text, 'reply_to': reply_to, 'parse_mode': parse_mode,
                'at': self.clock() if self.clock else None}
        self.calls.append(call)
        step = self.script.pop(0) if self.script else None
        if isinstance(step, BaseException):
            call['result'] = step.kind if isinstance(step, TransportError) else 'error'
            raise step
        if callable(step):
            step(call)
        self._next_id += 1
        call['message_id'] = str(self._next_id)
        call['result'] = 'ok'
        return call['message_id']

    def send_photo(self, chat_id, image, reply_to=None):
        self.photos.append((str(chat_id), image))

    def get_updates(self, offset=None, timeout=0) -> list:
        out = [u for u in self.updates if offset is None or u['update_id'] >= offset]
        self.updates = [u for u in self.updates if u not in out]
        return out
