"""MSAS V7 notifications: Telegram, e-mail (Gmail) and Zalo (APNs: interface + fake only).

Config (all optional, everything OFF by default), top-level key `notifications`; checked by market_gateway/config.py:

    "notifications": {
      "enabled": false,
      "telegram": {"enabled": false, "chat_allowlist": [], "rate_per_chat_per_sec": 1, "poll_commands": true},
      "email":    {"enabled": false, "address_allowlist": [], "rate_per_chat_per_sec": 1,
                   "host": "smtp.gmail.com", "port": 465, "security": "ssl"},
      "zalo":     {"enabled": false, "chat_allowlist": [], "rate_per_chat_per_sec": 1, "poll_commands": true},
      "max_age_timeframes": 2,
      "rules": [ {"watchlist": [{"provider": "binance", "symbol": "BTCUSDT", "timeframe": "M15"}],
                  "kinds": ["mss_reversal"], "language": "en",
                  "quiet_hours": {"utc_offset_minutes": 420, "start": "22:00", "end": "07:00", "low": "drop"}} ]
    }

`rules[0]` is the default rule set for newly paired destinations. Secrets come ONLY from the environment (ENV below) and are used only
when the channel is enabled. Owner guide: docs/notify/SETUP_CHANNELS_VI.md."""
from __future__ import annotations

import os
import re

from .bot_commands import BotCommands, poll_loop
from .email_smtp import SmtpTransport, clean_address
from .outbox import CHANNELS, Notifier
from .pairing import Destinations, Pairing
from .rules import Rules
from .series import SeriesKeeper
from .telegram import FakeTransport, TelegramTransport, redact
from .zalo import ZaloTransport

TOKEN_ENV = 'MSAS_TELEGRAM_BOT_TOKEN'
ENV = {'telegram': (TOKEN_ENV,), 'email': ('MSAS_GMAIL_ADDRESS', 'MSAS_GMAIL_APP_PASSWORD'), 'zalo': ('MSAS_ZALO_BOT_TOKEN',)}
DEFAULTS = {'enabled': False,
            'telegram': {'enabled': False, 'chat_allowlist': [], 'rate_per_chat_per_sec': 1, 'poll_commands': True},
            'email': {'enabled': False, 'address_allowlist': [], 'rate_per_chat_per_sec': 1, 'host': 'smtp.gmail.com', 'port': None, 'security': 'ssl'},
            'zalo': {'enabled': False, 'chat_allowlist': [], 'rate_per_chat_per_sec': 1, 'poll_commands': True},
            'max_age_timeframes': 2, 'rules': []}
SYNC_SECONDS = 30


def section(cfg: dict) -> dict:
    """The `notifications` section with defaults; `cfg` is the full config or the section."""
    n = dict(cfg.get('notifications', cfg) or {})
    return {**DEFAULTS, **n, **{c: {**DEFAULTS[c], **(n.get(c) or {})} for c in CHANNELS}}


def env_problem(channel: str, env=None) -> str | None:
    """What is wrong with the secrets of a channel, without ever quoting one; None = usable."""
    env = os.environ if env is None else env
    missing = [n for n in ENV[channel] if not (env.get(n) or '').strip()]
    if missing:
        return 'missing environment variable: ' + ', '.join(missing)
    if channel == 'email':
        try:
            clean_address(env['MSAS_GMAIL_ADDRESS'])
        except ValueError:
            return 'MSAS_GMAIL_ADDRESS is not a valid e-mail address'
        if not env['MSAS_GMAIL_APP_PASSWORD'].isascii() and not ''.join(env['MSAS_GMAIL_APP_PASSWORD'].split()).isascii():
            return 'MSAS_GMAIL_APP_PASSWORD has characters that no App Password has'
    elif not re.fullmatch(r'[A-Za-z0-9:_.~-]{10,}', env[ENV[channel][0]].strip()):
        return f'{ENV[channel][0]} does not look like a bot token (spaces, quotes or missing characters?)'
    return None


def create_transport(channel: str, cfg: dict, env=None):
    """The real transport from the environment; None when the secrets are missing or malformed. Ignores `enabled` (test command)."""
    env = os.environ if env is None else env
    if env_problem(channel, env):
        return None
    if channel == 'telegram':
        return TelegramTransport(env[TOKEN_ENV].strip())
    if channel == 'zalo':
        return ZaloTransport(env['MSAS_ZALO_BOT_TOKEN'].strip())
    password = env['MSAS_GMAIL_APP_PASSWORD'].strip()
    if cfg['host'] == 'smtp.gmail.com':
        password = ''.join(password.split())       # Google shows the 16 characters in four groups
    return SmtpTransport(env['MSAS_GMAIL_ADDRESS'], password, host=cfg['host'], port=cfg['port'], security=cfg['security'])


def build_transport(tg_cfg: dict, env=None):
    """Real Telegram transport only with env token AND telegram.enabled; otherwise None."""
    return create_transport('telegram', tg_cfg, env) if tg_cfg.get('enabled') else None


def attach(manager, cfg, db, transport=None, start_worker=True, transports=None, env=None):
    """Append notifier.on_signal to manager.signal_listeners and start the stoppable daemon workers.
    `cfg` is the full config or the `notifications` section. `transports` {channel: transport} (or `transport` for Telegram) replaces the
    real ones. Returns the Notifier (.destinations, .pairing, .bots, .bot, .keeper, .stop()), or None when disabled."""
    n = section(cfg)
    if not n.get('enabled'):
        return None
    given = dict(transports or {}, **({'telegram': transport} if transport else {}))
    tx = {c: given.get(c) or (create_transport(c, n[c], env) if n[c]['enabled'] else None) for c in CHANNELS}
    default_rules = Rules.from_dict((n.get('rules') or [{}])[0]).to_dict()
    dest = Destinations(db, _clock(), default_rules, {'telegram': n['telegram']['chat_allowlist'], 'zalo': n['zalo']['chat_allowlist'],
                                                      'email': n['email']['address_allowlist']})
    notifier = Notifier(db, tx, dest, rate_per_chat_per_sec={c: float(n[c]['rate_per_chat_per_sec']) for c in CHANNELS},
                        max_age_timeframes=n.get('max_age_timeframes', 2))
    notifier.destinations, notifier.config, notifier.env = dest, n, env
    notifier.pairing = Pairing(db, dest, dest.clock)
    notifier.bots = {c: BotCommands(dest, notifier.pairing, tx[c], notifier.pending_count, c, lambda: notifier.default_series)
                     for c in ('telegram', 'zalo') if tx[c]}
    notifier.bot = notifier.bots.get('telegram')
    notifier.keeper = SeriesKeeper(manager, cfg, dest)
    sync_series(notifier)
    notifier.recover(lease_ms=0)  # previous process is gone: anything `sending` is now uncertain
    manager.signal_listeners.append(notifier.on_signal)
    notifier.background.append(('msas-notify-series', lambda stop: _sync_loop(notifier, stop)))
    for c, bot in notifier.bots.items():
        if n[c]['enabled'] and n[c]['poll_commands']:
            notifier.background.append((f'msas-notify-poll-{c}', _poller(notifier.channels[c], bot, tx[c])))
    if start_worker:
        notifier.start_worker()
    return notifier


def sync_series(notifier) -> None:
    """After a rule or a destination changed, and every 30 s (a free subscription slot is used as soon as there is one)."""
    notifier.keeper.sync()
    notifier.default_series = notifier.keeper.default_series


def _sync_loop(notifier, stop):
    while not stop.wait(SYNC_SECONDS):
        try:
            sync_series(notifier)
        except Exception as exc:  # noqa: BLE001
            notifier.keeper.problems = [{'series': '-', 'code': 'NOT_AVAILABLE', 'error': redact(f'{type(exc).__name__}: {exc}')}]


def _poller(ch, bot, transport):
    def failed(exc):
        ch.poll_error = redact(getattr(exc, 'detail', None) or f'{type(exc).__name__}: {exc}')

    def fine():
        ch.poll_error = None
    return lambda stop: poll_loop(bot, transport, stop, on_error=failed, on_ok=fine)


def _clock():
    from .outbox import wall_ms
    return wall_ms
