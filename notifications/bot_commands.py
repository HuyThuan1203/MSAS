"""Bot commands of Telegram and Zalo: /start <code>, /status, /watchlist, /pause, /resume. No trading, no other commands.

Unknown chats (not linked) get no reply at all, except /start which answers a generic pairing result."""
from __future__ import annotations

import re
import time

from .pairing import destination_for
from .rules import Rules

BARE_CODE = re.compile(r'[A-HJ-NP-Z2-9]{8}')     # the alphabet of pairing codes; Zalo users may type the code alone
BAD_CODES, BAD_WINDOW_S = 5, 600                  # wrong codes answered per chat; then silence (every answer costs quota)
TEXT = {
    'en': {'usage': 'Send /start <pairing code> from the MSAS app.', 'linked': 'Linked. Default alerts: S+ (MSS reversal) only.',
           'bad': 'Invalid or expired code.', 'paused': 'Alerts paused. /resume to continue.', 'resumed': 'Alerts resumed.',
           'status': '{state} | kinds: {kinds} | lang: {lang} | queued: {n}', 'PAUSED': 'PAUSED', 'ACTIVE': 'ACTIVE',
           'all': 'Watchlist: all series.', 'auto': 'Watchlist: the series MSAS starts automatically: {list}', 'list': 'Watchlist: {list}'},
    'vi': {'usage': 'Hãy gửi /start <mã ghép nối> lấy trong ứng dụng MSAS.', 'linked': 'Đã liên kết. Mặc định chỉ báo S+ (đảo chiều MSS).',
           'bad': 'Mã sai hoặc đã hết hạn.', 'paused': 'Đã tạm dừng cảnh báo. Gửi /resume để nhận lại.', 'resumed': 'Đã bật lại cảnh báo.',
           'status': '{state} | loại tin: {kinds} | ngôn ngữ: {lang} | đang chờ gửi: {n}', 'PAUSED': 'TẠM DỪNG', 'ACTIVE': 'ĐANG BẬT',
           'all': 'Danh sách theo dõi: mọi chuỗi giá.', 'auto': 'Danh sách theo dõi: các chuỗi MSAS tự khởi động: {list}',
           'list': 'Danh sách theo dõi: {list}'}}


class BotCommands:
    def __init__(self, destinations, pairing, transport, pending_count=None, channel='telegram', default_series=None):
        self.dest, self.pairing, self.transport, self.channel = destinations, pairing, transport, channel
        self.pending_count = pending_count or (lambda destination: 0)
        self.default_series = default_series or (lambda: ())    # what an empty watchlist means right now
        self._bad: dict[str, list] = {}

    def handle_update(self, update: dict) -> str | None:
        """Process one getUpdates item; returns the reply text sent (or None)."""
        msg = update.get('message') or {}
        text = str(msg.get('text') or '').strip()
        chat_id = (msg.get('chat') or {}).get('id')
        if self.channel == 'zalo' and BARE_CODE.fullmatch(text.upper()):
            text = '/start ' + text
        if chat_id is None or not text.startswith('/'):
            return None
        parts = text.split()
        cmd = parts[0].split('@')[0].lower()
        reply = self._dispatch(cmd, parts[1:], chat_id)
        if reply:
            self.transport.send(chat_id, reply)
        return reply

    def _refused(self, chat_id) -> bool:
        """Count a wrong code; True once this chat has used up its answers."""
        now, key = time.monotonic(), str(chat_id)
        recent = [t for t in self._bad.get(key, ()) if now - t < BAD_WINDOW_S]
        if len(self._bad) > 1000:
            self._bad.clear()
        self._bad[key] = recent + [now]
        return len(recent) >= BAD_CODES

    def _dispatch(self, cmd, args, chat_id) -> str | None:
        t = TEXT[self.dest.default_rules.get('language', 'en')]
        if cmd == '/start':
            if args and self.pairing.redeem(args[0], chat_id, self.channel):
                return t['linked']
            if self._refused(chat_id):
                return None
            return t['bad'] if args else t['usage']
        d = self.dest.get(destination_for(chat_id, self.channel))
        if d is None or d['state'] != 'active':
            return None  # unknown chat: silence, no data
        rules = Rules.from_dict(d['rules'])
        t = TEXT[rules.language]
        if cmd == '/pause':
            self.dest.set_paused(d['destination'], True)
            return t['paused']
        if cmd == '/resume':
            self.dest.set_paused(d['destination'], False)
            return t['resumed']
        if cmd == '/status':
            return t['status'].format(state=t['PAUSED' if d['paused'] else 'ACTIVE'], kinds=', '.join(rules.kinds),
                                      lang=rules.language, n=self.pending_count(d['destination']))
        if cmd == '/watchlist':
            if not rules.watchlist:
                auto = sorted(self.default_series())
                return t['auto'].format(list=', '.join(auto)) if auto else t['all']
            return t['list'].format(list=', '.join(f"{w.get('provider', '*')}/{w.get('symbol', '*')}/{w.get('timeframe', '*')}"
                                                   for w in rules.watchlist))
        return None


def poll_loop(bot: BotCommands, transport, stop, timeout: int = 25, offset=None, on_error=None, on_ok=None) -> None:
    """getUpdates long-poll loop. Repeated failures wait longer (2 s ... 5 min), an answer resets the wait."""
    failures = 0
    while not stop.is_set():
        started = time.monotonic()
        try:
            updates = transport.get_updates(offset, timeout)
        except Exception as exc:  # noqa: BLE001 - keep polling
            if on_error:
                on_error(exc)
            stop.wait(min(300.0, 2.0 * 2 ** min(failures, 8)))
            failures += 1
            continue
        failures = 0
        if on_ok:
            on_ok()
        for u in updates:
            if not isinstance(u, dict):
                continue
            if isinstance(u.get('update_id'), int):     # Zalo has no offset; its transport drops repeats
                offset = u['update_id'] + 1
            try:
                bot.handle_update(u)
            except Exception as exc:  # noqa: BLE001
                if on_error:
                    on_error(exc)
        if not updates and time.monotonic() - started < 0.5:
            stop.wait(0.5)                              # a service that answers "nothing" at once must not be asked in a tight loop
