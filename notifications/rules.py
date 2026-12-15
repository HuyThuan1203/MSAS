"""Per-destination notification rules (pure functions, no I/O)."""
from __future__ import annotations

DEFAULT_KINDS = ('mss_reversal',)  # S+ only
OPT_IN_KINDS = ('main_trend_flip', 'cisd_wick', 'cisd_delivery', 'major_levels', 'feed_status')
ALL_KINDS = DEFAULT_KINDS + OPT_IN_KINDS
LANGS = ('en', 'vi')
DAY_MS = 86_400_000


def _hhmm(text) -> int:
    h, m = str(text).split(':')
    return int(h) * 60 + int(m)


class Rules:
    """watchlist: [{provider, symbol, timeframe}] ('*' or missing = any; empty list = everything).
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

    def to_dict(self) -> dict:
        return {'watchlist': self.watchlist, 'kinds': list(self.kinds), 'quiet_hours': self.quiet,
                'language': self.language, 'parse_mode': self.parse_mode}

    def watches(self, rec: dict) -> bool:
        if not self.watchlist:
            return True
        want = (rec['venue']['id'], rec['symbol']['id'], rec['timeframe']['id'])
        for w in self.watchlist:
            if all(w.get(k, '*') in ('*', None) or str(w[k]).upper() == str(v).upper()
                   for k, v in zip(('provider', 'symbol', 'timeframe'), want)):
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

    def decide(self, rec: dict, now_ms: int):
        """('send', 0) | ('defer', until_ms) | ('drop', reason) for a NEW record (corrections bypass this)."""
        if rec['kind'] not in self.kinds:
            return 'drop', 'kind_filtered'
        if not self.watches(rec):
            return 'drop', 'not_watched'
        until = self.quiet_until(now_ms)
        if until is not None:
            if rec.get('priority') == 'low' and self.quiet.get('low', 'drop') == 'drop':
                return 'drop', 'quiet_hours_low'
            return 'defer', until
        return 'send', 0
