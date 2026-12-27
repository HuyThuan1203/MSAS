"""Keeps the series that alert rules need subscribed, with no browser open.

Needed = the autostart series of the config (the meaning of an empty watchlist) + every watchlist entry of a linked destination or of the
default rules that names provider, symbol and timeframe. An entry with a wildcard cannot be subscribed: it only filters the others.
What could not be subscribed (max_subscriptions, unknown symbol) is reported in the status and once in the log."""
from __future__ import annotations

import logging

from .rules import FIELDS

log = logging.getLogger('msas.notify')


class SeriesKeeper:
    def __init__(self, manager, cfg: dict, destinations):
        self.manager, self.dest = manager, destinations
        rt = cfg.get('realtime') or {}
        self.auto = [(item.get('provider') or rt.get('default_provider'), item['symbol'], tf)
                     for item in rt.get('autostart') or [] for tf in item.get('timeframes') or []]
        self.default_series: frozenset = frozenset()
        self.problems: list[dict] = []

    def sync(self) -> list[dict]:
        rules = [self.dest.default_rules, *(d['rules'] for d in self.dest.active())]
        watch = [w for r in rules for w in r.get('watchlist') or []]
        exact = [w for w in watch if all(w.get(k, '*') not in ('*', None) for k in FIELDS)]
        problems, pinned, auto = [], set(), set()
        for wanted, is_auto in [(a, True) for a in self.auto] + [(tuple(w[k] for k in FIELDS), False) for w in exact]:
            provider, symbol, tf = str(wanted[0]).lower(), str(wanted[1]), str(wanted[2]).upper()
            try:
                key = self.manager.subscribe(provider, symbol, tf, **({'autostart': True} if is_auto else {})).id
            except Exception as exc:  # noqa: BLE001 - ValueError, ProviderError: the owner has to change something
                item = {'series': f'{provider}:{symbol}:{tf}', 'code': 'MAX_SUBSCRIPTIONS' if 'Too many' in str(exc) else 'NOT_AVAILABLE',
                        'error': str(exc)[:200]}
                if item not in problems:
                    problems.append(item)
                continue
            pinned.add(key)
            if is_auto:
                auto.add(key)
        self.manager.pinned = frozenset(pinned)
        for w in watch:
            if w not in exact and not any(self._covers(w, k) for k in pinned):
                item = {'series': '/'.join(str(w.get(k) or '*') for k in FIELDS), 'code': 'WILDCARD_WITHOUT_SERIES',
                        'error': 'no always-on series matches this entry; name provider, symbol and timeframe'}
                if item not in problems:
                    problems.append(item)
        if not pinned:
            problems.append({'series': '-', 'code': 'NO_SERIES', 'error': 'no series runs without a browser: fill realtime.autostart or a watchlist'})
        if getattr(self.manager, 'engine', None) is None:
            problems.append({'series': '-', 'code': 'ENGINE_OFF', 'error': 'the server-side engine is not running (Node.js missing or '
                                                                          'realtime.engine_worker is "off"): no alerts are produced'})
        for p in problems:
            if p not in self.problems:
                log.warning('notify series %s: %s', p['series'], p['error'])
        self.default_series, self.problems = frozenset(auto), problems
        return problems

    @staticmethod
    def _covers(w: dict, key: str) -> bool:
        return all(w.get(k, '*') in ('*', None) or str(w[k]).upper() == v.upper() for k, v in zip(FIELDS, key.split(':')))
