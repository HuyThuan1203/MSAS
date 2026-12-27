"""Telegram Bot API transport (sendMessage / sendPhoto / getUpdates), the HTTP base it shares with Zalo, and a scriptable FakeTransport.

The real transport is only built by `attach()` when env MSAS_TELEGRAM_BOT_TOKEN is set AND
notifications.telegram.enabled is true. Nothing here logs or stores a token."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
import uuid

SECRET_ENVS = ('MSAS_TELEGRAM_BOT_TOKEN', 'MSAS_ZALO_BOT_TOKEN', 'MSAS_GMAIL_APP_PASSWORD', 'MSAS_API_TOKEN')
TOKEN_RE = re.compile(r'(?:bot)?\d{6,}:[A-Za-z0-9_-]{20,}')
BOT_URL_RE = re.compile(r'/bot[^/\s"\']+')                                   # Zalo publishes no token format: hide whatever is there
APP_PASSWORD_RE = re.compile(r'\b[a-z]{4}([ \u00a0]?)[a-z]{4}\1[a-z]{4}\1[a-z]{4}\b')  # Gmail App Password
EMAIL_RE = re.compile(r"([A-Za-z0-9])[A-Za-z0-9._%+'-]*@([A-Za-z0-9.-]+)")
MD2_SPECIAL = '_*[]()~`>#+-=|{}.!\\'


def redact(text, *secrets) -> str:
    """Text that may go to a log, the database, the API or a console: no credential, no full e-mail address."""
    s = str(text)
    for v in (*secrets, *(os.environ.get(n) for n in SECRET_ENVS)):
        for form in {v, ''.join(v.split())} if v else ():
            if len(form) >= 6:
                s = s.replace(form, '***')
    s = APP_PASSWORD_RE.sub('***', BOT_URL_RE.sub('/bot***', TOKEN_RE.sub('***', s)))
    return EMAIL_RE.sub(r'\1***@\2', s)[:500]


def escape_mdv2(text: str) -> str:
    return ''.join('\\' + ch if ch in MD2_SPECIAL else ch for ch in text)


def fit(text: str, limit: int) -> str:
    """At most `limit` characters. Whole lines are dropped from the end; the first line (the signal) is kept."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 2]
    nl = cut.rfind('\n')
    return (cut[:nl] if nl > 0 else cut).rstrip() + '\n…'


class TransportError(Exception):
    """About one message: retry | rate_limited | dead | blocked | uncertain.
    About the whole channel: hold, with reason unreachable | auth | quota. A held message was certainly not delivered."""

    def __init__(self, kind, detail='', retry_after=None, reason=None):
        super().__init__(f'{kind}: {detail}')
        self.kind, self.detail, self.retry_after, self.reason = kind, str(detail), retry_after, reason


def default_fetch(url: str, data: bytes, timeout: float, ctype: str = 'application/json'):
    req = urllib.request.Request(url, data=data, headers={'Content-Type': ctype})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https URL of the bot platform)
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def foreign(status: int, body: dict) -> TransportError | None:
    """3xx/4xx without the platform's own answer came from something in between (provider block page, proxy, login page of a network):
    the message was not delivered and nothing is wrong with it or with the chat."""
    if 300 <= status < 500 and status != 408 and not body.keys() & {'ok', 'description', 'error_code'}:
        return TransportError('hold', f'HTTP {status}, not an answer of the bot platform', reason='unreachable')
    return None


def classify(status: int, body: dict) -> TransportError:
    if other := foreign(status, body):
        return other
    desc, params = str(body.get('description', '')), body.get('parameters')
    if status == 429:
        wait = params.get('retry_after') if isinstance(params, dict) else None
        ok = isinstance(wait, (int, float)) and not isinstance(wait, bool) and 0 < wait < 86_400
        return TransportError('rate_limited', desc, float(wait) if ok else 1.0)
    if status == 401 or (status == 404 and desc.strip().lower() == 'not found'):   # revoked / malformed token
        return TransportError('hold', f'HTTP {status} {desc}', reason='auth')
    if status == 403:
        return TransportError('blocked', desc)
    if status in (400, 404) and ('chat not found' in desc.lower() or 'user is deactivated' in desc.lower()):
        return TransportError('dead', desc)
    if status >= 500:
        return TransportError('retry', f'HTTP {status} {desc}')
    return TransportError('dead', f'HTTP {status} {desc}')  # other 4xx: the request itself is wrong


class HttpBot:
    API = ''

    def __init__(self, token: str, fetch=default_fetch, timeout: float = 10.0, api: str | None = None):
        if not token:
            raise ValueError('token required')
        self._token, self._fetch, self.timeout, self.api = token, fetch, timeout, api or self.API

    def _post(self, method: str, data: bytes, timeout=None, ctype=None):
        """(HTTP status, JSON object). Raises TransportError when there is no usable answer."""
        url, extra = f'{self.api}/bot{self._token}/{method}', (ctype,) if ctype else ()
        try:
            status, raw = self._fetch(url, data, timeout or self.timeout, *extra)
        except urllib.error.URLError as exc:
            # urllib raises URLError only while connecting or while still handing over the request (http.client getresponse() errors
            # come through as they are): the service cannot have received a complete request, so sending it again is safe.
            raise TransportError('hold', redact(exc.reason, self._token), reason='unreachable') from None
        except OSError as exc:
            # request may have arrived: ambiguous, never auto-resent
            raise TransportError('uncertain', redact(f'{type(exc).__name__}: {exc}', self._token)) from None
        except Exception as exc:  # noqa: BLE001 - http.client.IncompleteRead, BadStatusLine ...: same ambiguity
            raise TransportError('uncertain', redact(f'{type(exc).__name__}: {exc}', self._token)) from None
        try:
            body = json.loads(raw.decode('utf-8'))
        except ValueError:
            body = None
        if not isinstance(body, dict):
            if status < 300:
                raise TransportError('uncertain', f'HTTP {status} with an unreadable answer')
            body = {}
        if 'description' in body:
            body['description'] = redact(body['description'], self._token)
        return status, body

    @staticmethod
    def _multipart(fields: dict, name: str, png: bytes):
        """(body, content type) of a form with one PNG file."""
        mark = uuid.uuid4().hex
        out = b''.join(f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
        out += (f'--{mark}\r\nContent-Disposition: form-data; name="{name}"; filename="chart.png"\r\n'
                'Content-Type: image/png\r\n\r\n').encode() + png + f'\r\n--{mark}--\r\n'.encode()
        return out, f'multipart/form-data; boundary={mark}'


MAX_PHOTO = 10 * 1024 * 1024   # Telegram and Zalo both state 10 MB


def check_photo(image: bytes) -> None:
    if len(image) > MAX_PHOTO:
        raise TransportError('dead', 'image larger than 10 MB')


class TelegramTransport(HttpBot):
    API = 'https://api.telegram.org'

    def _call(self, method: str, data, timeout=None, ctype=None):
        status, body = self._post(method, data if ctype else json.dumps(data).encode(), timeout, ctype)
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

    def send_photo(self, chat_id, image: bytes, caption='', reply_to=None) -> str:
        check_photo(image)
        fields = {'chat_id': chat_id}
        if caption:
            fields['caption'] = fit(caption, 1024)
        if reply_to:
            fields.update(reply_to_message_id=int(reply_to), allow_sending_without_reply='true')
        body, ctype = self._multipart(fields, 'photo', image)
        return str(self._call('sendPhoto', body, ctype=ctype, timeout=30)['message_id'])

    def get_me(self) -> dict:
        return self._call('getMe', {})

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

    def send_photo(self, chat_id, image, caption='', reply_to=None):
        self.photos.append((str(chat_id), image))

    def get_updates(self, offset=None, timeout=0) -> list:
        out = [u for u in self.updates if offset is None or u['update_id'] >= offset]
        self.updates = [u for u in self.updates if u not in out]
        return out
