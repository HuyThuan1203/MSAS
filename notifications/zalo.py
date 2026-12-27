"""Zalo Bot Platform transport (https://bot.zapps.me/docs/, read 2026-12-27): POST JSON to
https://bot-api.zaloplatforms.com/bot<TOKEN>/<method>, answer {ok, result, description, error_code}.

ASSUMPTIONS, not stated by the docs (marked again where they are used):
  A1 the error_code in the body decides; the HTTP status is only used when there is no code;
  A2 getUpdates documents ONE event object and no offset: a list is accepted too, repeats are dropped by message_id, and events older
     than 10 minutes are ignored (a redelivered old "/pause" must not run again after a restart);
  A3 408 on a send means "no answer in time", so the message may have been delivered: uncertain, never sent again automatically.
There is no reply_to: a correction is a separate message whose first word says UPDATED / RETRACTED."""
from __future__ import annotations

import json
import time
from collections import OrderedDict

from .telegram import HttpBot, TransportError, check_photo, fit, foreign

MAX_TEXT = 2000
OLD_EVENT_MS = 600_000


def classify_zalo(status: int, body: dict) -> TransportError:
    if other := foreign(status, body):
        return other
    code = str(body.get('error_code') or '')                         # a number or its digits
    code = int(code) if code.isascii() and code.isdigit() and len(code) < 9 else status        # A1
    detail = f"{code} {body.get('description') or ''}".strip()
    if code in (401, 429):       # token invalid | MONTHLY quota used up (not a short rate limit)
        return TransportError('hold', detail, reason='auth' if code == 401 else 'quota')
    if code == 503:              # maintenance
        return TransportError('hold', detail, reason='unreachable')
    if code == 408:              # A3
        return TransportError('uncertain', detail)
    if code == 403 or code >= 500:   # the docs label 403 "internal server error"
        return TransportError('retry', detail)
    # 400 bad request, 410 invalid chat_id, 422 bot not allowed to message this chat, 423 banned content.
    # 422 does not unlink the chat: whether it is permanent is not documented.
    return TransportError('dead', detail)


class ZaloTransport(HttpBot):
    API = 'https://bot-api.zaloplatforms.com'

    def __init__(self, *args, clock=time.time, **kw):
        super().__init__(*args, **kw)
        self._seen: OrderedDict = OrderedDict()
        self._clock = clock

    def _call(self, method: str, data, timeout=None, ctype=None):
        status, body = self._post(method, data if ctype else json.dumps(data).encode(), timeout, ctype)
        if body.get('ok') is True and not body.get('error_code'):
            return body.get('result')
        raise classify_zalo(status, body)

    def send(self, chat_id, text, reply_to=None, parse_mode=None) -> str:
        return self._ref(self._call('sendMessage', {'chat_id': str(chat_id), 'text': fit(text, MAX_TEXT)}))

    def send_photo(self, chat_id, image: bytes, caption='', reply_to=None) -> str:
        check_photo(image)
        body, ctype = self._multipart({'chat_id': chat_id, **({'caption': fit(caption, MAX_TEXT)} if caption else {})}, 'photo', image)
        return self._ref(self._call('sendPhoto', body, ctype=ctype, timeout=30))

    @staticmethod
    def _ref(result) -> str:
        return str((result if isinstance(result, dict) else {}).get('message_id') or '')

    def get_me(self) -> dict:
        return self._call('getMe', {})

    def get_updates(self, offset=None, timeout: int = 25) -> list:
        """Text messages in the shape BotCommands reads: [{'message': {'chat': {'id'}, 'text'}}]."""
        try:
            result = self._call('getUpdates', {'timeout': str(timeout)}, timeout=timeout + 10)
        except TransportError as exc:
            if exc.kind == 'uncertain' and exc.detail.startswith('408'):
                return []                                             # no event within the timeout
            raise
        out = []
        for ev in result if isinstance(result, list) else [result]:   # A2
            msg = ev.get('message') if isinstance(ev, dict) else None
            if not isinstance(msg, dict) or ev.get('event_name') != 'message.text.received':
                continue
            mid, date = msg.get('message_id'), msg.get('date')
            if mid in self._seen or (isinstance(date, (int, float)) and date < self._clock() * 1000 - OLD_EVENT_MS):
                continue
            if mid is not None:
                self._seen[mid] = True
                if len(self._seen) > 500:
                    self._seen.popitem(last=False)
            out.append({'message': msg})
        return out
