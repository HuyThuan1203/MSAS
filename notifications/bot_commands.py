"""Telegram bot commands: /start <code>, /status, /watchlist, /pause, /resume. No trading, no other commands.

Unknown chats (not linked) get no reply at all, except /start which answers a generic pairing result."""
from __future__ import annotations

from .rules import Rules


class BotCommands:
    def __init__(self, destinations, pairing, transport, pending_count=None):
        self.dest, self.pairing, self.transport = destinations, pairing, transport
        self.pending_count = pending_count or (lambda destination: 0)

    def handle_update(self, update: dict) -> str | None:
        """Process one getUpdates item; returns the reply text sent (or None)."""
        msg = update.get('message') or {}
        text = (msg.get('text') or '').strip()
        chat_id = (msg.get('chat') or {}).get('id')
        if chat_id is None or not text.startswith('/'):
            return None
        parts = text.split()
        cmd = parts[0].split('@')[0].lower()
        reply = self._dispatch(cmd, parts[1:], chat_id)
        if reply:
            self.transport.send(chat_id, reply)
        return reply

    def _dispatch(self, cmd, args, chat_id) -> str | None:
        if cmd == '/start':
            if not args:
                return 'Send /start <pairing code> from the MSAS app.'
            ok = self.pairing.redeem(args[0], chat_id)
            return 'Linked. Default alerts: S+ (MSS reversal) only.' if ok else 'Invalid or expired code.'
        d = self.dest.get(f'telegram:{chat_id}')
        if d is None or d['state'] != 'active':
            return None  # unknown chat: silence, no data
        if cmd == '/pause':
            self.dest.set_paused(d['destination'], True)
            return 'Alerts paused. /resume to continue.'
        if cmd == '/resume':
            self.dest.set_paused(d['destination'], False)
            return 'Alerts resumed.'
        rules = Rules.from_dict(d['rules'])
        if cmd == '/status':
            return (f"{'PAUSED' if d['paused'] else 'ACTIVE'} | kinds: {', '.join(rules.kinds)} | "
                    f"lang: {rules.language} | queued: {self.pending_count(d['destination'])}")
        if cmd == '/watchlist':
            if not rules.watchlist:
                return 'Watchlist: all series.'
            return 'Watchlist: ' + ', '.join(f"{w.get('provider', '*')}/{w.get('symbol', '*')}/{w.get('timeframe', '*')}"
                                             for w in rules.watchlist)
        return None


def poll_loop(bot: BotCommands, transport, stop, timeout: int = 25, offset=None, on_error=None) -> None:
    """getUpdates long-poll loop. Disabled unless the integrator starts it (notifications.telegram.poll_commands)."""
    while not stop.is_set():
        try:
            updates = transport.get_updates(offset, timeout)
        except Exception as exc:  # noqa: BLE001 - keep polling
            if on_error:
                on_error(exc)
            stop.wait(2.0)
            continue
        for u in updates:
            offset = u['update_id'] + 1
            try:
                bot.handle_update(u)
            except Exception as exc:  # noqa: BLE001
                if on_error:
                    on_error(exc)
