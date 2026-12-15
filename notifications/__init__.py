"""MSAS V7 notifications (Telegram now; APNs interface + fake only).

Config (all optional, everything OFF by default), top-level key `notifications`:

    "notifications": {
      "enabled": false,
      "telegram": {"enabled": false, "chat_allowlist": [], "rate_per_chat_per_sec": 1,
                   "poll_commands": false},
      "max_age_timeframes": 2,
      "rules": [ {"watchlist": [{"provider": "binance", "symbol": "BTCUSDT", "timeframe": "M15"}],
                  "kinds": ["mss_reversal"], "language": "en",
                  "quiet_hours": {"utc_offset_minutes": 420, "start": "22:00", "end": "07:00", "low": "drop"}} ]
    }

`rules[0]` is the default rule set for newly paired chats. The bot token comes ONLY from env
MSAS_TELEGRAM_BOT_TOKEN and is used only when notifications.telegram.enabled is true."""
from __future__ import annotations

import os
import threading

from .bot_commands import BotCommands, poll_loop
from .outbox import Notifier
from .pairing import Destinations, Pairing
from .rules import Rules
from .telegram import FakeTransport, TelegramTransport

TOKEN_ENV = 'MSAS_TELEGRAM_BOT_TOKEN'
DEFAULTS = {'enabled': False, 'telegram': {'enabled': False, 'chat_allowlist': [], 'rate_per_chat_per_sec': 1,
                                           'poll_commands': False}, 'max_age_timeframes': 2, 'rules': []}


def build_transport(tg_cfg: dict, env=None):
    """Real transport only with env token AND telegram.enabled; otherwise None."""
    token = (env if env is not None else os.environ).get(TOKEN_ENV)
    if tg_cfg.get('enabled') and token:
        return TelegramTransport(token)
    return None


def attach(manager, cfg, db, transport=None, start_worker=True):
    """Append notifier.on_signal to manager.signal_listeners and start the stoppable daemon worker.
    `cfg` is the full config or the `notifications` section. Returns the Notifier, or None when disabled.
    The Notifier exposes .destinations, .pairing, .bot (BotCommands) and .stop()."""
    n = dict(cfg.get('notifications', cfg) or {})
    if not n.get('enabled'):
        return None
    tg = {**DEFAULTS['telegram'], **(n.get('telegram') or {})}
    transport = transport or build_transport(tg)
    default_rules = Rules.from_dict((n.get('rules') or [{}])[0]).to_dict()
    dest = Destinations(db, _clock(), default_rules, tg.get('chat_allowlist') or [])
    notifier = Notifier(db, transport, dest, rate_per_chat_per_sec=float(tg.get('rate_per_chat_per_sec', 1)),
                        max_age_timeframes=n.get('max_age_timeframes', 2))
    notifier.destinations = dest
    notifier.pairing = Pairing(db, dest, dest.clock)
    notifier.bot = BotCommands(dest, notifier.pairing, transport, notifier.pending_count) if transport else None
    notifier.recover(lease_ms=0)  # previous process is gone: anything `sending` is now uncertain
    manager.signal_listeners.append(notifier.on_signal)
    if transport is not None and start_worker:
        notifier.start_worker()
        if tg.get('poll_commands') and notifier.bot:
            stop = threading.Event()
            threading.Thread(target=poll_loop, args=(notifier.bot, transport, stop), name='msas-tg-poll',
                             daemon=True).start()
            _orig = notifier.stop
            notifier.stop = lambda timeout=5.0: (stop.set(), _orig(timeout))
    return notifier


def _clock():
    from .outbox import wall_ms
    return wall_ms
