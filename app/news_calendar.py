"""High-impact USD events from Forex Factory's public weekly export (Feedback 4, C1/C7/C8).

One daemon thread fetches at most once an hour; validated events go into a growing archive (``<data>/news/calendar.json``)
so past weeks stay available. A failed fetch keeps the last data. Nothing is invented: the feed has no "actual" value.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

URL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
SOURCE = 'Forex Factory'
USER_AGENT = 'MSAS-news/1'
INTERVAL = 3600                 # seconds: the minimum between two attempts
BACKOFF_MAX = 6 * 3600
RETRY_AFTER_MAX = 24 * 3600
STALE_AFTER = 2 * 3600 + 300
MAX_BYTES = 1 << 20
MAX_ROWS = 2000
MAX_EVENTS = 5000               # archive cap (newest kept): years of USD red-folder events
_DATE = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d{1,6})?)?(Z|[+-]\d\d:\d\d)', re.ASCII)
_ID = re.compile(r'[a-f0-9]{16}')


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _parse(text):
    """ISO text with an explicit offset -> aware datetime, or None. An offset is never guessed (C6)."""
    if not isinstance(text, str) or len(text) > 40 or not _DATE.fullmatch(text):
        return None
    try:
        value = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    return value if 2000 <= value.year <= 2100 else None


def _text(value, limit: int):
    """A printable string of at most ``limit`` characters, or None."""
    if not isinstance(value, str) or len(value) > limit:
        return None
    return ' '.join(''.join(c for c in value if c.isprintable() or c.isspace()).split())


def _week(local: datetime) -> str:
    """Forex Factory weeks run Sunday to Saturday in the feed's own (offset) time."""
    return (local.date() - timedelta(days=(local.weekday() + 1) % 7)).isoformat()


def parse_feed(payload):
    """-> (events, week, complete). ``week`` is the week the file covers; ``complete`` is False when a USD High row had to
    be dropped, so the caller must not treat a missing archive event as cancelled; other rows with the title of a dropped row
    are left out too, because their ordinal (and so their id) is no longer known. Raises ValueError for a useless file."""
    if not isinstance(payload, list) or len(payload) > MAX_ROWS:
        raise ValueError('invalid feed')
    weeks, rows, complete, unsure = Counter(), [], True, set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        local = _parse(item.get('date'))
        if local:
            weeks[_week(local)] += 1
        country, impact = item.get('country'), item.get('impact')
        known = isinstance(country, str) and bool(country) and isinstance(impact, str) and bool(impact)
        if known and (country != 'USD' or impact != 'High') or not known and isinstance(country, str) and country not in ('', 'USD'):
            continue
        title = _text(item.get('title'), 160)
        if not known or not local or not title:          # it may be a USD High event
            complete = False
            if title:
                unsure.add(title.casefold())
            continue
        rows.append((local, title, _text(item.get('forecast'), 32) or '', _text(item.get('previous'), 32) or ''))
    if not weeks:
        raise ValueError('invalid feed')
    seen, events = Counter(), []
    for local, title, forecast, previous in sorted(rows, key=lambda r: (r[0], r[1])):
        if title.casefold() in unsure:
            continue
        # Stable id without the time: a rescheduled event replaces itself. The ordinal separates repeats in one week.
        key = (_week(local), title.casefold())
        seen[key] += 1
        ident = hashlib.sha256(f'{key[0]}|USD|{key[1]}|{seen[key]}'.encode()).hexdigest()[:16]
        events.append({'id': ident, 'title': title, 'at': _iso(local.timestamp()), 'week': key[0], 'country': 'USD',
                       'impact': 'High', 'forecast': forecast, 'previous': previous})
    return events, weeks.most_common(1)[0][0], complete


def merge(archive: list, events: list, week: str, complete: bool = True) -> list:
    """The fetched file is authoritative for its own week; every other week stays."""
    by_id = {e['id']: e for e in archive if not (complete and e['week'] == week)}
    by_id.update((e['id'], e) for e in events)
    return sorted(by_id.values(), key=lambda e: (e['at'], e['title']))[-MAX_EVENTS:]


def _cached_event(e) -> bool:
    return (isinstance(e, dict) and isinstance(e.get('id'), str) and bool(_ID.fullmatch(e['id']))
            and bool(_text(e.get('title'), 160)) and _parse(e.get('at')) is not None and e.get('country') == 'USD'
            and e.get('impact') == 'High' and _text(e.get('forecast'), 32) is not None
            and _text(e.get('previous'), 32) is not None and isinstance(e.get('week'), str))


class _SameOrigin(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        a, b = urlsplit(req.full_url), urlsplit(newurl)
        if (a.scheme, a.netloc.lower()) != (b.scheme, b.netloc.lower()):
            raise HTTPError(req.full_url, code, 'redirect to another host refused', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class NewsCalendar:
    def __init__(self, folder: Path, enabled: bool = True, fetch: bool = True, url: str = URL,
                 allow_http: bool = False, clock=time.time):
        """``enabled`` is the news.enabled switch; ``fetch`` is False when real-time is off (archive only, no network).
        ``url`` / ``allow_http`` / ``clock`` exist for tests against a local fake server."""
        if not allow_http and urlsplit(url).scheme != 'https':
            raise ValueError('news feed URL must be https')
        self.file = Path(folder) / 'calendar.json'
        self.enabled, self.fetching = enabled, enabled and fetch
        self.url, self.clock = url, clock
        self.stopped = threading.Event()
        self.thread = None
        self.unread = False       # the archive exists but could not be read or set aside: it must not be overwritten
        self.due = None           # monotonic twin of next_at: a clock set back while running does not silence the feed
        # replaced as a whole, never mutated: request threads read it without a lock
        self.state = {'fetched_at': None, 'next_at': 0.0, 'failures': 0, 'error': None, 'events': []}
        if enabled:
            self._load()

    # ---- cache ------------------------------------------------------------
    def _load(self) -> None:
        self.unread = False
        try:
            text = self.file.read_bytes()
        except FileNotFoundError:
            return
        except OSError as exc:             # locked by a scanner or a backup for a moment: the thread tries again
            self.unread = True
            self.state = {**self.state, 'error': 'archive not readable'}
            print('NEWS: archive not readable:', type(exc).__name__, file=sys.stderr, flush=True)
            return
        try:
            raw = json.loads(text.decode('utf-8'))
            fetched = _parse(raw.get('fetched_at'))
            following = _parse(raw.get('next_at'))
            events = [e for e in raw['events'] if _cached_event(e)][-MAX_EVENTS:]
            failures = min(int(raw.get('failures') or 0), 30)
            error = _text(raw.get('error'), 80) if raw.get('error') else None
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            try:
                os.replace(self.file, self.file.with_suffix('.bad'))   # keep the damaged archive for a human
            except OSError:
                self.unread = True
            return
        now = self.clock()
        following = following.timestamp() if following else 0.0
        if fetched:
            following = max(following, fetched.timestamp() + INTERVAL)
        self.state = {'fetched_at': fetched.timestamp() if fetched else None,
                      'next_at': min(following, now + RETRY_AFTER_MAX),      # a wrong clock cannot silence the feed for ever
                      'failures': failures, 'error': error, 'events': events}

    def _save(self) -> None:
        s = self.state
        data = {'schema': 1, 'fetched_at': _iso(s['fetched_at']) if s['fetched_at'] else None, 'next_at': _iso(s['next_at']),
                'failures': s['failures'], 'error': s['error'], 'events': s['events']}
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_suffix('.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
            os.replace(tmp, self.file)
        except OSError as exc:
            print('NEWS: cache not written:', type(exc).__name__, file=sys.stderr, flush=True)

    # ---- fetch ------------------------------------------------------------
    def _download(self):
        req = Request(self.url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
        with build_opener(_SameOrigin).open(req, timeout=15) as resp:
            raw = resp.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('feed too large')
        try:
            return json.loads(raw.decode('utf-8-sig'))
        except (ValueError, RecursionError):
            raise ValueError('invalid feed') from None

    def refresh(self) -> bool:
        """Fetch when due. Returns True when an attempt was made."""
        if self.fetching and self.unread:
            self._load()
        now = self.clock()
        if not self.fetching or self.unread or now < self.state['next_at'] and (self.due is None or time.monotonic() < self.due):
            return False
        self.state = {**self.state, 'next_at': now + INTERVAL}
        self.due = time.monotonic() + INTERVAL
        self._save()                        # recorded BEFORE the request: a crash loop cannot hammer the source
        try:
            events, week, complete = parse_feed(self._download())
            self.state = {'fetched_at': self.clock(), 'next_at': now + INTERVAL, 'failures': 0,
                          'error': None if complete else 'some rows unreadable',
                          'events': merge(self.state['events'], events, week, complete)}
        except Exception as exc:  # network, HTTP status or content: keep the last data
            failures = min(self.state['failures'] + 1, 30)
            wait = min(INTERVAL * 2 ** min(failures - 1, 8), BACKOFF_MAX)
            if isinstance(exc, HTTPError):
                error = f'HTTP {exc.code}'
                wait = max(wait, self._retry_after(exc.headers.get('Retry-After') if exc.headers else None))
                exc.close()
            else:
                error = str(exc)[:80] if type(exc) is ValueError else 'network error'
            self.state = {**self.state, 'next_at': now + wait, 'failures': failures, 'error': error}
            self.due = time.monotonic() + wait
            print('NEWS: fetch failed:', error, file=sys.stderr, flush=True)
        self._save()
        return True

    def _retry_after(self, value) -> float:
        if not value:
            return 0.0
        try:
            if value.strip().isdigit():
                seconds = float(value.strip())
            else:
                seconds = parsedate_to_datetime(value).timestamp() - self.clock()
        except (ValueError, TypeError, OverflowError):
            return 0.0
        return max(0.0, min(seconds, RETRY_AFTER_MAX))

    def _run(self) -> None:
        while not self.stopped.is_set():
            try:
                self.refresh()
            except Exception as exc:  # never let the thread die silently
                print('NEWS: refresh error:', repr(exc), file=sys.stderr, flush=True)
            # short naps: the wall clock decides, so sleep/hibernation does not stretch the schedule
            self.stopped.wait(max(1.0, min(60.0, self.state['next_at'] - self.clock())))

    def start(self) -> None:
        if self.fetching and self.thread is None:
            self.thread = threading.Thread(target=self._run, name='news-calendar', daemon=True)
            self.thread.start()

    def stop(self) -> None:
        self.stopped.set()
        if self.thread:
            self.thread.join(timeout=1)


def respond(calendar: NewsCalendar | None, qs: dict) -> tuple[int, dict]:
    """GET /api/news?from=&to= (ISO with offset, both optional) -> (status, body)."""
    bounds = []
    for name in ('from', 'to'):
        text = (qs.get(name) or [''])[0]
        value = _parse(text.replace(' ', '+')) if text else None    # an unescaped '+' arrives as a space
        if text and value is None:
            return 400, {'error': f'{name}: ISO date-time with offset required.', 'code': 'BAD_REQUEST'}
        bounds.append(_iso(value.timestamp()) if value else None)
    body = {'enabled': False, 'source': SOURCE, 'fetched_at': None, 'stale': False, 'error': None, 'events': []}
    if calendar is None or not calendar.enabled:
        return 200, body
    s = calendar.state
    low, high = bounds
    body.update(
        enabled=calendar.fetching, fetched_at=_iso(s['fetched_at']) if s['fetched_at'] else None, error=s['error'],
        stale=bool(s['error']) or bool(s['fetched_at'] and calendar.clock() - s['fetched_at'] > STALE_AFTER),
        events=[{k: v for k, v in e.items() if k != 'week'} for e in s['events']
                if (low is None or e['at'] >= low) and (high is None or e['at'] <= high)])
    return 200, body
