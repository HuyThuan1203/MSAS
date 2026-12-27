"""Per-destination notification rules (pure functions, no I/O)."""
from __future__ import annotations

import re

DEFAULT_KINDS = ('mss_reversal',)  # S+ only
OPT_IN_KINDS = ('main_trend_flip', 'cisd_wick', 'cisd_delivery', 'major_levels', 'feed_status')
ALL_KINDS = DEFAULT_KINDS + OPT_IN_KINDS
LANGS = ('en', 'vi')
DAY_MS = 86_400_000


def _hhmm(text) -> int:
    h, m = str(text).split(':')
    return int(h) * 60 + int(m)


FIELDS = ('provider', 'symbol', 'timeframe')
_NAME = re.compile(r'\*|[A-Za-z0-9][A-Za-z0-9._:/-]{0,39}')
_TIME = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d')


def _only(what: str, d, known) -> None:
    if not isinstance(d, dict):
        raise ValueError(f'{what} must be an object')
    extra = sorted(str(k) for k in set(d) - set(known))
    if extra:
        raise ValueError(f'{what}: unknown key {", ".join(extra)[:80]!r} (known: {", ".join(known)})')


class Rules:
    """watchlist: [{provider, symbol, timeframe}] ('*' or missing = any; empty list = the autostart series, or every
    series when nothing is started automatically).
    kinds: event kinds (default only mss_reversal). language: en|vi.
    quiet_hours: {utc_offset_minutes, start 'HH:MM', end 'HH:MM', low: 'drop'|'defer'}.
      During quiet hours `low` priority records are DROPPED (default) and every other record is QUEUED
      (outbox next_attempt = quiet end) and delivered when quiet hours end. Corrections ignore quiet hours."""

    def __init__(self, watchlist=None, kinds=None, quiet_hours=None, language='en', parse_mode=None):
        self.watchlist = [dict(w) for w in (watchlist or [])]
        self.kinds = tuple(kinds) if kinds else DEFAULT_KINDS
        bad = [k for k in self.kinds if k not in ALL_KINDS]
        if bad:
            raise ValueError(f'unknown notification kinds {bad}')
        self.quiet = dict(quiet_hours) if quiet_hours else None
        if self.quiet:
            _hhmm(self.quiet['start']), _hhmm(self.quiet['end'])
        if language not in LANGS:
            raise ValueError(f'language must be one of {LANGS}')
        self.language = language
        if parse_mode not in (None, 'MarkdownV2'):
            raise ValueError('parse_mode must be null or MarkdownV2')
        self.parse_mode = parse_mode

    @classmethod
    def from_dict(cls, d) -> 'Rules':
        d = d or {}
        return cls(d.get('watchlist'), d.get('kinds'), d.get('quiet_hours'), d.get('language', 'en'), d.get('parse_mode'))

    @classmethod
    def checked(cls, d) -> 'Rules':
        """from_dict for text a person wrote (config file, API): a mistake is an error, never a silent default."""
        _only('rule', d, ('watchlist', 'kinds', 'language', 'quiet_hours', 'parse_mode'))
        wl, kinds, quiet = d.get('watchlist', []), d.get('kinds', list(DEFAULT_KINDS)), d.get('quiet_hours')
        if not isinstance(wl, list) or len(wl) > 50:
            raise ValueError('watchlist must be a list of at most 50 {provider, symbol, timeframe}')
        for w in wl:
            _only('watchlist entry', w, FIELDS)
            if any(not isinstance(v, str) or not _NAME.fullmatch(v) for v in w.values()):
                raise ValueError('watchlist: provider, symbol and timeframe must be short names or "*"')
        if not isinstance(kinds, list) or not kinds or any(not isinstance(k, str) for k in kinds):
            raise ValueError(f'kinds must be a non-empty list of: {", ".join(ALL_KINDS)}')
        if quiet is not None:
            _only('quiet_hours', quiet, ('utc_offset_minutes', 'start', 'end', 'low'))
            off = quiet.get('utc_offset_minutes', 0)
            if type(off) is not int or not -720 <= off <= 840:
                raise ValueError('quiet_hours.utc_offset_minutes must be a whole number from -720 to 840')
            if any(not isinstance(quiet.get(k), str) or not _TIME.fullmatch(quiet[k]) for k in ('start', 'end')):
                raise ValueError('quiet_hours.start and end must be "HH:MM"')
            if quiet.get('low', 'drop') not in ('drop', 'defer'):
                raise ValueError('quiet_hours.low must be "drop" or "defer"')
        return cls(wl, list(dict.fromkeys(kinds)), quiet, d.get('language', 'en'), d.get('parse_mode'))

    def to_dict(self) -> dict:
        return {'watchlist': self.watchlist, 'kinds': list(self.kinds), 'quiet_hours': self.quiet,
                'language': self.language, 'parse_mode': self.parse_mode}

    def watches(self, rec: dict, provider=None) -> bool:
        """`provider`: the one the series was subscribed with. While a fallback venue delivers, the record names that venue instead."""
        if not self.watchlist:
            return True
        for venue in {rec['venue']['id'], provider or rec['venue']['id']}:
            want = (venue, rec['symbol']['id'], rec['timeframe']['id'])
            for w in self.watchlist:
                if all(w.get(k, '*') in ('*', None) or str(w[k]).upper() == str(v).upper() for k, v in zip(FIELDS, want)):
                    return True
        return False

    def quiet_until(self, now_ms: int):
        """UTC ms when the current quiet window ends, or None when not quiet."""
        if not self.quiet:
            return None
        off = int(self.quiet.get('utc_offset_minutes', 0)) * 60_000
        local = now_ms + off
        minute = (local % DAY_MS) // 60_000
        s, e = _hhmm(self.quiet['start']), _hhmm(self.quiet['end'])
        if s == e:
            return None
        inside = (s <= minute < e) if s < e else (minute >= s or minute < e)
        if not inside:
            return None
        day0 = local - (local % DAY_MS)
        end_local = day0 + e * 60_000
        if end_local <= local:
            end_local += DAY_MS
        return end_local - off

    def decide(self, rec: dict, now_ms: int, provider=None):
        """('send', 0) | ('defer', until_ms) | ('drop', reason) for a NEW record (corrections bypass this)."""
        if rec['kind'] not in self.kinds:
            return 'drop', 'kind_filtered'
        if not self.watches(rec, provider):
            return 'drop', 'not_watched'
        until = self.quiet_until(now_ms)
        if until is not None:
            if rec.get('priority') == 'low' and self.quiet.get('low', 'drop') == 'drop':
                return 'drop', 'quiet_hours_low'
            return 'defer', until
        return 'send', 0
