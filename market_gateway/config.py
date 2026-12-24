"""MSAS runtime configuration: one JSON file plus environment overrides.

Lookup order (later wins):
  1. DEFAULTS below (real-time OFF, so tests/CI/offline never touch the network)
  2. ``msas.config.json`` at the repository root (created by ``python build.py``
     from ``msas.config.example.json``), or the file named by MSAS_CONFIG
  3. environment: MSAS_REALTIME=true|false, MSAS_DATA_DIR, HOST, PORT
  4. command-line flags of ``run.py`` (passed in as ``overrides``)
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from . import timeframes as T

ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = ROOT / 'msas.config.json'
EXAMPLE_FILE = ROOT / 'msas.config.example.json'

DEFAULTS = {
    'server': {'host': '127.0.0.1', 'port': 8080, 'open_browser': True},
    'realtime': {
        'enabled': False,
        'default_provider': 'binance',
        'additional_providers': [],
        'fallback_providers': ['bybit'],
        'fallback_after_failures': 5,
        'poll_seconds': 2.0,
        # V7: 'auto' streams over WebSocket where the adapter supports it (REST
        # still bootstraps, reconciles and repairs); 'rest' is the V6 rollback.
        'transport': 'auto',
        'ws_reconcile_seconds': 30,
        # server-side canonical engine for alerts: 'auto' (on when Node exists) | 'off'
        'engine_worker': 'auto',
        # Feedback 3 MSS pullback filter (delta, %) of the SERVER-side engine (push alerts). The browser setting is separate and never reaches
        # the server. 0 <= min < max <= 200; 0 / 200 accepts every pullback. See docs/v7/FEEDBACK3_SPEC.md B3.
        'mss_delta_min_pct': 20,
        'mss_delta_max_pct': 40,
        # I08: a NEW swing alert whose confirming window spans an unresolved hole is held, not pushed
        'hold_uncertain_signals': True,
        # I10: true ignores native-final promotion waivers (docs/v7/PROVIDER_MATRIX.md)
        'strict_native_final': False,
        'history_limit': 500,
        'max_subscriptions': 16,
        'idle_release_minutes': 10,
        'request_timeout_seconds': 10,
        'simulator': False,   # offline synthetic test feed; never used as fallback
        'autostart': [{'provider': 'binance', 'symbol': 'BTCUSDT', 'timeframes': ['M1', 'M15']}],
    },
    # V7 alerts (notifications/__init__.py); OFF by default, real Telegram sends also need
    # env MSAS_TELEGRAM_BOT_TOKEN and notifications.telegram.enabled=true.
    'notifications': {'enabled': False},
    # Feedback 4: Forex Factory high-impact USD events on the time axis (app/news_calendar.py). Fetched only when
    # realtime.enabled is also true (never with the simulator); false switches the feature off entirely.
    'news': {'enabled': True},
    # V7 plugins: list of 'id@version' from plugins/builtin; empty = plugin host not started
    'plugins': {'enabled': [], 'config': {}},
    'storage': {
        # Relative paths are resolved against the repository root.
        'data_dir': 'market_data',
        # V7: 'csv' (default, V6), 'shadow' (CSV authoritative + SQLite written and compared),
        # 'sqlite' (explicit cutover only after scripts/v7_migrate_csv_to_sqlite.py PASS)
        'backend': 'csv',
        'db_file': 'msas.sqlite3',
        'retention_days': 30,
        'retention_days_by_timeframe': {'D1': 3650, 'W1': 3650, 'MN1': 3650},
        'cleanup_interval_minutes': 60,
    },
}

TRUE = {'1', 'true', 'yes', 'on'}
FALSE = {'0', 'false', 'no', 'off'}


def parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in TRUE:
        return True
    if text in FALSE:
        return False
    raise ValueError(f'Expected true/false, got {value!r}')


def _merge(base: dict, extra: dict) -> dict:
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load(path: str | os.PathLike | None = None, overrides: dict | None = None, env=os.environ) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    file = Path(path or env.get('MSAS_CONFIG') or CONFIG_FILE)
    if file.is_file():
        _merge(cfg, json.loads(file.read_text(encoding='utf-8')))
    if env.get('MSAS_REALTIME'):
        cfg['realtime']['enabled'] = parse_bool(env['MSAS_REALTIME'])
    if env.get('MSAS_DATA_DIR'):
        cfg['storage']['data_dir'] = env['MSAS_DATA_DIR']
    if env.get('HOST'):
        cfg['server']['host'] = env['HOST']
    if env.get('PORT'):
        cfg['server']['port'] = int(env['PORT'])
    _merge(cfg, overrides or {})
    validate(cfg)
    cfg['_config_file'] = str(file) if file.is_file() else None
    return cfg


def structure_policy(rt: dict) -> dict:
    """realtime.mss_delta_min_pct / mss_delta_max_pct (percent) -> the engine policy {deltaMin, deltaMax} (fractions).
    Numbers only (a string or boolean is refused, not coerced), 0 <= min < max <= 200."""
    a, b = rt.get('mss_delta_min_pct', 20), rt.get('mss_delta_max_pct', 40)
    if any(type(v) not in (int, float) or v != v or v in (float('inf'), float('-inf')) for v in (a, b)) or not 0 <= a < b <= 200:
        raise ValueError('realtime.mss_delta_min_pct / mss_delta_max_pct: numbers with 0 <= min < max <= 200 required')
    return {'deltaMin': a / 100, 'deltaMax': b / 100}


def validate(cfg: dict) -> None:
    rt, st = cfg['realtime'], cfg['storage']
    from .adapters import EXTRA_PROVIDERS
    names = rt.get('additional_providers', [])
    if not isinstance(names, list) or any(not isinstance(n, str) or n not in EXTRA_PROVIDERS for n in names):
        raise ValueError('Unknown additional provider. Choose from: ' + ', '.join(EXTRA_PROVIDERS))
    rt['enabled'] = parse_bool(rt['enabled'])
    for flag in ('hold_uncertain_signals', 'strict_native_final'):
        rt[flag] = parse_bool(rt[flag])      # a typo fails loudly instead of silently flipping a safety default
    structure_policy(rt)      # raises ValueError on a bad delta pair
    news = cfg.setdefault('news', {'enabled': True})
    if not isinstance(news, dict):
        raise ValueError('news must be an object: {"enabled": true|false}')
    news['enabled'] = parse_bool(news.get('enabled', True))
    if str(rt.get('transport', 'auto')).lower() not in ('auto', 'ws', 'rest'):
        raise ValueError("realtime.transport must be 'auto', 'ws' or 'rest'")
    if float(rt['poll_seconds']) < 0.5:
        raise ValueError('realtime.poll_seconds must be >= 0.5 (provider rate limits)')
    if not 50 <= int(rt['history_limit']) <= 1000:
        raise ValueError('realtime.history_limit must be between 50 and 1000')
    if str(st.get('backend', 'csv')) not in ('csv', 'shadow', 'sqlite'):
        raise ValueError("storage.backend must be 'csv', 'shadow' or 'sqlite'")
    if int(st['retention_days']) < 1:
        raise ValueError('storage.retention_days must be >= 1')
    for tf, days in st.get('retention_days_by_timeframe', {}).items():
        T.check(tf)
        if int(days) < 1:
            raise ValueError(f'retention for {tf} must be >= 1 day')
    for item in rt.get('autostart', []):
        for tf in item.get('timeframes', []):
            T.check(tf)


def data_dir(cfg: dict) -> Path:
    p = Path(cfg['storage']['data_dir'])
    return (p if p.is_absolute() else ROOT / p).resolve()
