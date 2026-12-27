"""Owner API behind /api/notify/* (app/server.py applies the existing token, Host and Origin checks first).

Answers never contain a secret or a full address: destinations are named by an opaque id and a masked address."""
from __future__ import annotations

import hashlib
import threading
import time

from . import env_problem, section, sync_series
from .email_smtp import clean_address
from .outbox import CHANNELS
from .rules import ALL_KINDS, Rules
from .telegram import TransportError, redact

OWNER = 'owner'
TEST_TEXT = {'en': 'MSAS test message. Alerts for this destination work. (Structural replay only, no trading advice.)',
             'vi': 'Tin thử từ MSAS. Kênh này đã nhận được cảnh báo. (Chỉ mô tả cấu trúc giá, không phải lời khuyên giao dịch.)'}
CODE_TEXT = {'en': 'Your MSAS linking code: {code}\nEnter it in MSAS > Settings > Notifications within 10 minutes.\nIf you did not ask for it, ignore this mail.',
             'vi': 'Mã liên kết MSAS của bạn: {code}\nNhập mã vào MSAS > Cài đặt > Thông báo trong vòng 10 phút.\nNếu bạn không yêu cầu, hãy bỏ qua thư này.'}


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class Limit:
    """At most `n` calls per `seconds` and key (process memory)."""

    def __init__(self, n, seconds):
        self.n, self.seconds, self.calls, self.lock = n, seconds, {}, threading.Lock()

    def take(self, key=''):
        now = time.monotonic()
        with self.lock:
            recent = [t for t in self.calls.get(key, ()) if now - t < self.seconds]
            if len(recent) >= self.n:
                raise ApiError(429, 'SLOW_DOWN', f'Too many requests. Try again in {int(self.seconds - (now - recent[0])) + 1} s.')
            if len(self.calls) > 1000:
                self.calls.clear()
            self.calls[key] = recent + [now]


def _limits():
    return {'test_one': Limit(1, 30), 'test_all': Limit(20, 3600), 'mail': Limit(1, 60), 'mail_all': Limit(10, 3600),
            'confirm': Limit(10, 600), 'pair': Limit(20, 600)}


LIMITS = _limits()


def dest_id(destination: str) -> str:
    return hashlib.sha256(destination.encode()).hexdigest()[:16]


def mask(channel: str, address) -> str:
    a = str(address)
    if channel == 'email' and '@' in a:
        name, host = a.split('@', 1)
        return f'{name[0]}***@{host}'
    return '***' + a[-3:] if len(a) > 5 else '***'


def _destination(notifier, wanted) -> dict:
    for d in notifier.destinations.active():
        if dest_id(d['destination']) == wanted:
            return d
    raise ApiError(404, 'NO_DESTINATION', 'Unknown destination.')


def status(cfg: dict, notifier, reason=None, env=None) -> dict:
    n, out = section(cfg), {}
    env = env if env is not None else getattr(notifier, 'env', None)
    counts, last = {}, {}
    if notifier:
        for ch, state, k, at in notifier.db.query("SELECT substr(destination, 1, instr(destination, ':') - 1), state, COUNT(*), MAX(updated_ms) "
                                                  'FROM notification_outbox GROUP BY 1, 2'):
            counts[ch, state] = k
            if state == 'sent':
                last[ch] = at
    for c in CHANNELS:
        ch = notifier.channels[c] if notifier else None
        held = bool(ch and ch.hold_reason)
        out[c] = {'enabled': bool(n['enabled'] and n[c]['enabled']), 'configured': env_problem(c, env) is None, 'problem': env_problem(c, env),
                  'running': bool(ch and ch.transport), 'poll': bool(n[c].get('poll_commands')) if c != 'email' else None,
                  'held': held, 'hold_reason': ch.hold_reason if held else None, 'hold_until_ms': ch.hold_until if held else None,
                  'last_success_ms': max(filter(None, (ch and ch.last_ok_ms, last.get(c))), default=None),
                  'last_error': ch.last_error if ch else None, 'last_error_ms': ch.last_error_ms if ch else None,
                  'poll_error': ch.poll_error if ch else None,
                  'pending': counts.get((c, 'pending'), 0) + counts.get((c, 'sending'), 0),
                  'uncertain': counts.get((c, 'uncertain'), 0), 'dead': counts.get((c, 'dead'), 0)}
    result = {'available': True, 'running': notifier is not None, 'reason': reason, 'kinds': [k for k in ALL_KINDS if k != 'feed_status'],     # nothing produces feed_status records yet
              'channels': out,
              'destinations': [], 'uncertain': [], 'series': [], 'problems': []}
    if notifier:
        result.update(series=sorted(notifier.keeper.manager.pinned), problems=[{**p, 'error': redact(p['error'])} for p in notifier.keeper.problems])
        for d in notifier.destinations.active():
            rules = Rules.from_dict(d['rules']).to_dict()
            rules.pop('parse_mode')
            result['destinations'].append({'id': dest_id(d['destination']), 'channel': d['channel'], 'address': mask(d['channel'], d['chat_id']),
                                           'paused': d['paused'], 'rules': rules})
        for it in notifier.uncertain_items()[:50]:
            c, address = it['destination'].split(':', 1)
            result['uncertain'].append({'id': it['id'], 'channel': c, 'address': mask(c, address), 'error': redact(it['last_error'] or ''),
                                        'text': it['payload']['record']['text']['en']['short']})
    return result


def _transport(notifier, channel):
    if channel not in CHANNELS:
        raise ApiError(422, 'BAD_CHANNEL', 'channel must be one of: ' + ', '.join(CHANNELS))
    ch = notifier.channels[channel]
    if ch.transport is None:
        raise ApiError(409, 'CHANNEL_NOT_READY', env_problem(channel, notifier.env) or f'notifications.{channel}.enabled is false')
    return ch


def _send(notifier, ch, address, text, subject):
    """One direct message (test, linking code): outside the outbox, never repeated."""
    now = notifier.clock()
    try:
        ch.transport.send(address, text, **({'subject': subject} if getattr(ch.transport, 'wants_subject', False) else {}))
    except TransportError as exc:
        ch.error(now, exc)
        return {'ok': False, 'kind': exc.kind, 'reason': exc.reason, 'detail': redact(exc.detail)}
    ch.ok(now)            # the owner fixed it: waiting alerts go out now
    return {'ok': True}


def pair(notifier, body):
    ch = _transport(notifier, body.get('channel'))
    if ch.name != 'email':
        if not notifier.config[ch.name]['poll_commands']:
            raise ApiError(409, 'POLL_OFF', f'notifications.{ch.name}.poll_commands is false: MSAS does not read messages sent to the bot')
        LIMITS['pair'].take()
        return {'code': notifier.pairing.create(OWNER), 'expires_ms': notifier.clock() + notifier.pairing.ttl_ms}
    address = _address(notifier, body)
    LIMITS['mail'].take(address)
    LIMITS['mail_all'].take()
    lang = notifier.destinations.default_rules.get('language', 'en')
    code = notifier.pairing.create(OWNER, bound_to=f'email:{address}')
    sent = _send(notifier, ch, address, CODE_TEXT[lang].format(code=code), 'MSAS: mã liên kết / linking code')
    return {**sent, 'address': mask('email', address), 'expires_ms': notifier.clock() + notifier.pairing.ttl_ms}


def _address(notifier, body):
    try:
        address = clean_address(body.get('address'))
    except ValueError as exc:
        raise ApiError(422, 'BAD_ADDRESS', str(exc)) from None
    if not notifier.destinations.allowed(address, 'email'):
        raise ApiError(403, 'NOT_ALLOWED', 'This address is not in notifications.email.address_allowlist.')
    return address


def confirm(notifier, body):
    address = _address(notifier, body)
    LIMITS['confirm'].take()
    dest = notifier.pairing.redeem(str(body.get('code') or ''), address, 'email', bound=True)
    if not dest:
        raise ApiError(422, 'BAD_CODE', 'Invalid or expired code.')
    sync_series(notifier)
    return {'ok': True, 'id': dest_id(dest)}


def change(notifier, body):
    d, action = _destination(notifier, body.get('id')), body.get('action')
    if action in ('pause', 'resume'):
        notifier.destinations.set_paused(d['destination'], action == 'pause')
    elif action == 'unlink':
        notifier.destinations.unlink(d['destination'])
    elif action == 'rules':
        new = body.get('rules')
        if not isinstance(new, dict):
            raise ApiError(422, 'BAD_RULES', 'rules must be an object')
        try:      # only the named parts change
            rules = Rules.checked({**Rules.from_dict(d['rules']).to_dict(), **new}).to_dict()
        except (ValueError, TypeError) as exc:
            raise ApiError(422, 'BAD_RULES', str(exc)) from None
        notifier.destinations.set_rules(d['destination'], rules)
    else:
        raise ApiError(422, 'BAD_ACTION', 'action must be pause, resume, unlink or rules')
    sync_series(notifier)
    return {'ok': True}


def test(notifier, body):
    d = _destination(notifier, body.get('id'))
    ch = _transport(notifier, d['channel'])
    LIMITS['test_one'].take(d['destination'])
    LIMITS['test_all'].take()
    return _send(notifier, ch, d['chat_id'], TEST_TEXT[Rules.from_dict(d['rules']).language], 'MSAS test')


def uncertain(notifier, body):
    item, action = body.get('id'), body.get('action')
    if type(item) is not int or action not in ('sent', 'resend', 'dead'):
        raise ApiError(422, 'BAD_ACTION', 'id (number) and action sent, resend or dead are required')
    if item not in {i['id'] for i in notifier.uncertain_items()}:
        raise ApiError(404, 'NO_ITEM', 'This message is not waiting for a decision.')
    notifier.resolve_uncertain(item, action)
    return {'ok': True}


ACTIONS = {'pair': pair, 'pair/confirm': confirm, 'destination': change, 'test': test, 'uncertain': uncertain}


def respond(method: str, action: str, body, cfg: dict, notifier, reason=None):
    """(HTTP status, JSON object) of one request."""
    if method == 'GET':
        return (200, status(cfg, notifier, reason)) if action == 'status' else (404, {'error': 'Unknown API.', 'code': 'NOT_FOUND'})
    fn = ACTIONS.get(action)
    if fn is None:
        return 404, {'error': 'Unknown API.', 'code': 'NOT_FOUND'}
    if notifier is None:
        return 409, {'error': 'Notifications are not running.', 'code': 'NOT_RUNNING', 'reason': reason}
    try:
        return 200, fn(notifier, body)
    except ApiError as exc:
        return exc.status, {'error': redact(exc), 'code': exc.code}


