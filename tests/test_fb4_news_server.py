"""Feedback 4 lane C, server side (C1, C6, C7, C8): app/news_calendar.py and GET /api/news.

Everything runs against a fake HTTP server on 127.0.0.1 with an injected clock; the real feed is never contacted.
The feed rows are synthetic, shaped like the Forex Factory weekly export."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT), str(ROOT / 'tests')]
import news_calendar as N  # noqa: E402
import server as S  # noqa: E402
from market_gateway import config as C  # noqa: E402
from v71_ui_harness import free_port  # noqa: E402

T0 = 1_800_000_000.0


def row(title, date, impact='High', country='USD', forecast='0.2%', previous='0.3%', **extra):
    return {'title': title, 'country': country, 'date': date, 'impact': impact, 'forecast': forecast,
            'previous': previous, **extra}


WEEK1 = [
    row('Core PCE Price Index m/m', '2026-12-23T08:30:00-05:00', actual='9.9%'),
    row('Final GDP q/q', '2026-12-23T08:30:00-05:00', forecast='4.3%', previous='4.3%'),
    row('CB Consumer Confidence', '2026-12-22T10:00:00-05:00', impact='Medium'),
    row('German CPI', '2026-12-22T10:00:00+01:00', country='EUR'),
    row('Bank Holiday', '2026-12-25T08:00:00-05:00', impact='Holiday'),
]


class Feed(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.hits.append(dict(self.headers))
        status, headers, body = self.server.reply
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / 'news'
        self.now = T0
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Feed)
        self.http.hits = []
        self.serve(WEEK1)
        threading.Thread(target=self.http.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def serve(self, body, status=200, **headers):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.http.reply = (status, {k.replace('_', '-'): v for k, v in headers.items()}, body)

    def calendar(self, **kw):
        kw.setdefault('url', f'http://127.0.0.1:{self.http.server_port}/ff.json')
        return N.NewsCalendar(self.dir, allow_http=True, clock=lambda: self.now, **kw)

    def get(self, cal, **qs):
        status, body = N.respond(cal, {k: [v] for k, v in qs.items()})
        self.assertEqual(status, 200)
        return body


class FeedContract(Base):
    def test_c1_only_usd_high_and_c6_offsets_become_utc(self):
        cal = self.calendar()
        self.assertTrue(cal.refresh())
        body = self.get(cal)
        self.assertEqual([(e['title'], e['at']) for e in body['events']],
                         [('Core PCE Price Index m/m', '2026-12-23T13:30:00Z'), ('Final GDP q/q', '2026-12-23T13:30:00Z')])
        self.assertEqual(set(body['events'][0]), {'id', 'title', 'at', 'country', 'impact', 'forecast', 'previous'})
        self.assertNotIn('9.9', json.dumps(body))                  # the UI has no "actual"; nothing invented or passed on
        self.assertEqual((body['source'], body['stale'], body['error'], body['enabled']), ('Forex Factory', False, None, True))
        self.assertEqual(self.http.hits[0]['User-Agent'], 'MSAS-news/1')

    def test_c6_a_date_without_offset_is_not_guessed(self):
        self.serve(WEEK1 + [row('Unemployment Rate', '2026-12-23T08:30:00'), row('Retail Sales m/m', 'Tue Dec 23')])
        cal = self.calendar()
        cal.refresh()
        self.assertEqual(len(self.get(cal)['events']), 2)

    def test_c7_strict_field_validation(self):
        self.serve([row('x' * 161, '2026-12-23T08:30:00-05:00'), row(12, '2026-12-23T08:30:00-05:00'), 'junk',
                    row('CPI\u0000 m/m\n', '2026-12-23T08:30:00-05:00', forecast='9' * 40, previous=3)])
        cal = self.calendar()
        cal.refresh()
        self.assertEqual([(e['title'], e['forecast'], e['previous']) for e in self.get(cal)['events']], [('CPI m/m', '', '')])

    def test_c7_https_only_and_no_redirect_to_another_host(self):
        for url in ('http://nfs.faireconomy.media/x.json', 'file:///etc/passwd'):
            with self.assertRaises(ValueError):
                N.NewsCalendar(self.dir, url=url)
        self.assertTrue(N.URL.startswith('https://nfs.faireconomy.media/'))
        self.serve(b'', status=302, Location=f'http://localhost:{self.http.server_port}/other.json')
        cal = self.calendar()
        cal.refresh()
        self.assertEqual((len(self.http.hits), cal.state['error']), (1, 'HTTP 302'))

    def test_c7_size_cap_and_broken_payloads_keep_the_last_data(self):
        cal = self.calendar()
        cal.refresh()
        fetched = self.get(cal)['fetched_at']
        for body in (b'[' + b' ' * (N.MAX_BYTES + 10) + b']', b'<html>rate limited</html>', b'{}', b'[]'):
            self.now += N.BACKOFF_MAX + 1
            self.serve(body)
            self.assertTrue(cal.refresh())
            reply = self.get(cal)
            self.assertEqual((len(reply['events']), reply['fetched_at'], reply['stale']), (2, fetched, True))
            self.assertIn(reply['error'], ('invalid feed', 'feed too large'))


class Schedule(Base):
    def test_c7_at_most_one_fetch_an_hour_and_it_survives_a_restart(self):
        cal = self.calendar()
        self.assertTrue(cal.refresh())
        self.now += 3599
        self.assertFalse(cal.refresh())
        self.assertFalse(self.calendar().refresh())          # a restart reads fetched_at / next_at from the cache
        self.assertEqual(len(self.http.hits), 1)
        self.now += 2
        self.assertTrue(self.calendar().refresh())
        self.assertEqual(len(self.http.hits), 2)

    def test_c7_cache_with_only_fetched_at_still_waits(self):
        self.dir.mkdir(parents=True)
        (self.dir / 'calendar.json').write_text(json.dumps({'fetched_at': N._iso(self.now - 60), 'events': []}), 'utf-8')
        self.assertFalse(self.calendar().refresh())
        self.assertEqual(self.http.hits, [])

    def test_c7_backoff_grows_and_respects_retry_after(self):
        self.serve(b'no', status=500)
        cal = self.calendar()
        waits = []
        for _ in range(5):
            self.assertTrue(cal.refresh())
            waits.append(cal.state['next_at'] - self.now)
            self.now = cal.state['next_at']
        self.assertEqual(waits, [3600, 7200, 14400, N.BACKOFF_MAX, N.BACKOFF_MAX])
        self.serve(b'', status=429, Retry_After='43200')
        cal.refresh()
        self.assertEqual((cal.state['next_at'] - self.now, cal.state['error']), (43200, 'HTTP 429'))
        self.now += 43199
        self.assertFalse(self.calendar().refresh())          # persisted
        self.now += 2
        self.serve(b'', status=429, Retry_After='999999999')
        cal.refresh()
        self.assertEqual(cal.state['next_at'] - self.now, N.RETRY_AFTER_MAX)
        self.now = cal.state['next_at']
        self.serve(WEEK1)
        cal.refresh()
        self.assertEqual((cal.state['failures'], cal.state['error'], cal.state['next_at'] - self.now), (0, None, 3600))

    def test_c7_age_makes_data_stale(self):
        cal = self.calendar()
        cal.refresh()
        self.now += N.STALE_AFTER + 1
        self.assertTrue(self.get(cal)['stale'])

    def test_c7_thread_fetches_and_stops(self):
        cal = self.calendar()
        cal.start()
        try:
            for _ in range(100):
                if cal.state['fetched_at']:
                    break
                time.sleep(.05)
        finally:
            cal.stop()
        self.assertEqual((len(self.http.hits), len(cal.state['events']), cal.thread.is_alive()), (1, 2, False))


class Archive(Base):
    def refresh(self, cal, rows):
        self.serve(rows)
        self.now += N.INTERVAL + 1
        cal.refresh()
        return self.get(cal)['events']

    def test_c7_rescheduled_event_moves_and_past_weeks_stay(self):
        cal = self.calendar()
        first = self.refresh(cal, WEEK1)
        moved = self.refresh(cal, [row('Core PCE Price Index m/m', '2026-12-24T10:00:00-05:00'), WEEK1[1]])
        self.assertEqual(len(moved), 2, 'the old time of a rescheduled event must disappear')
        pce = [e for e in moved if e['title'].startswith('Core PCE')]
        self.assertEqual([(e['id'], e['at']) for e in pce], [(first[0]['id'], '2026-12-24T15:00:00Z')])
        week2 = self.refresh(cal, [row('Non-Farm Employment Change', '2027-01-01T08:30:00-05:00')])
        self.assertEqual(len(week2), 3, 'last week stays in the archive')
        self.assertEqual(len(self.get(self.calendar())['events']), 3, 'and survives a restart (atomic cache)')
        self.assertEqual(list(self.dir.glob('*.tmp')), [])

    def test_c7_cancelled_event_is_dropped_and_repeats_keep_two_ids(self):
        cal = self.calendar()
        two = [row('President Trump Speaks', '2026-12-22T09:00:00-05:00'),
               row('President Trump Speaks', '2026-12-23T15:00:00-05:00')]
        self.assertEqual(len({e['id'] for e in self.refresh(cal, two)}), 2)
        self.assertEqual(len(self.refresh(cal, two[:1])), 1)

    def test_c7_partial_feed_never_duplicates_a_repeated_release(self):
        cal = self.calendar()
        first, second = row('Fed Chair Speaks', '2026-12-22T10:00:00-05:00'), row('Fed Chair Speaks', '2026-12-24T10:00:00-05:00')
        self.refresh(cal, [first, second])
        before = self.get(cal)['events']
        cpi = row('CPI m/m', '2026-12-23T08:30:00-05:00')
        self.refresh(cal, [{**first, 'date': '2026-12-22T10:00:00'}, second, cpi])     # the first row lost its offset
        body = self.get(cal)
        self.assertEqual([e for e in body['events'] if e['title'] == 'Fed Chair Speaks'], before)
        self.assertEqual([e['at'] for e in body['events'] if e['title'] == 'CPI m/m'], ['2026-12-23T13:30:00Z'], 'good rows still arrive')
        self.assertTrue(body['stale'], 'a partly unreadable file is not reported as fresh')

    def test_c7_a_row_without_impact_does_not_delete_its_archived_release(self):
        cal = self.calendar()
        cal.refresh()
        before = self.get(cal)['events']
        for field, value in (('impact', None), ('impact', ''), ('country', None), ('country', 7)):
            broken = [dict(r) for r in WEEK1]
            for r in broken:
                if r.get('country') == 'USD' and r.get('impact') == 'High':
                    if value is None:
                        r.pop(field)
                    else:
                        r[field] = value
            self.refresh(cal, broken)
            self.assertEqual(self.get(cal)['events'], before, (field, value))
            self.assertTrue(self.get(cal)['stale'])

    def test_c7_damaged_cache_is_kept_aside(self):
        self.dir.mkdir(parents=True)
        (self.dir / 'calendar.json').write_text('{"events": [', 'utf-8')
        cal = self.calendar()
        self.assertEqual(cal.state['events'], [])
        self.assertTrue((self.dir / 'calendar.bad').is_file())

    def test_c7_a_locked_archive_is_never_overwritten(self):
        cal = self.calendar()
        cal.refresh()
        old = (self.dir / 'calendar.json').read_bytes()
        self.now += 8 * 86400
        self.serve([row('CPI m/m', '2026-12-30T08:30:00-05:00')])
        real, locked = Path.read_bytes, [3]

        def read(path):
            if path.name == 'calendar.json' and locked[0]:
                locked[0] -= 1
                raise PermissionError(13, 'locked')
            return real(path)
        with mock.patch.object(Path, 'read_bytes', read):
            again = self.calendar()                       # locked once here
            self.assertFalse(again.refresh())             # and here: no request, nothing written
            self.assertFalse(again.refresh())
            self.assertEqual(real(self.dir / 'calendar.json'), old)
            self.assertTrue(self.get(again)['stale'])
            self.assertTrue(again.refresh())
        self.assertEqual(len(self.get(again)['events']), 3, 'the past week is still there')
        self.assertFalse((self.dir / 'calendar.bad').exists())

    def test_c7_clock_set_back_does_not_silence_the_feed(self):
        cal = self.calendar()
        cal.refresh()
        self.now -= 5 * 86400
        self.assertFalse(cal.refresh())
        cal.due -= N.INTERVAL                             # an hour of real time later
        self.assertTrue(cal.refresh())
        self.assertFalse(cal.refresh())

    def test_c7_hostile_cache_rows_are_dropped(self):
        cal = self.calendar()
        cal.refresh()
        data = json.loads((self.dir / 'calendar.json').read_text('utf-8'))
        data['events'] += [{'id': '<img>', 'title': 'x'}, {**data['events'][0], 'at': 'soon'}, 7]
        (self.dir / 'calendar.json').write_text(json.dumps(data), 'utf-8')
        self.assertEqual(len(self.calendar().state['events']), 2)

    def test_from_to_window(self):
        cal = self.calendar()
        cal.refresh()
        self.assertEqual(len(self.get(cal, **{'from': '2026-12-23T13:30:00Z'})['events']), 2)
        self.assertEqual(self.get(cal, **{'from': '2026-12-23T13:30:01Z'})['events'], [])
        self.assertEqual(self.get(cal, to='2026-12-23T20:29:00 07:00')['events'], [])   # '+07:00' left unescaped
        self.assertEqual(N.respond(cal, {'from': ['yesterday']})[0], 400)


class OffSwitch(Base):
    def test_c8_disabled_or_realtime_off_makes_no_request(self):
        self.calendar().refresh()
        hits = len(self.http.hits)
        self.now += 10 * N.INTERVAL
        off = self.calendar(enabled=False)
        archive_only = self.calendar(fetch=False)
        for cal in (off, archive_only):
            cal.start()
            self.assertFalse(cal.refresh())
            self.assertIsNone(cal.thread)
        self.assertEqual(len(self.http.hits), hits)
        self.assertEqual((self.get(off)['enabled'], self.get(off)['events']), (False, []))
        self.assertEqual((self.get(archive_only)['enabled'], len(self.get(archive_only)['events'])), (False, 2))
        self.assertEqual(self.get(None), {'enabled': False, 'source': 'Forex Factory', 'fetched_at': None, 'stale': False,
                                          'error': None, 'events': []})

    def test_c8_server_wiring_decides_who_may_fetch(self):
        def news(**overrides):
            return S._news(C.load(Path(self.tmp.name) / 'none.json', overrides, env={}))
        self.assertTrue(news(realtime={'enabled': True}).fetching)
        self.assertFalse(news().fetching)                                          # real-time off
        self.assertFalse(news(realtime={'enabled': True, 'simulator': True}).fetching)
        self.assertFalse(news(realtime={'enabled': True}, news={'enabled': False}).fetching)

    def test_c7_services_start_and_stop_the_thread_only_with_realtime(self):
        cfg = C.load(Path(self.tmp.name) / 'none.json', {'realtime': {'enabled': True, 'autostart': []}}, env={})
        with mock.patch('market_gateway.manager.LiveManager'), mock.patch.object(N.NewsCalendar, 'start') as start, \
                mock.patch.object(N.NewsCalendar, 'stop') as stop:
            S.start_services(cfg, notifications=False)
            try:
                start.assert_called_once()
            finally:
                S.stop_services()
            stop.assert_called_once()
        self.assertIsNone(S.NEWS)

    def test_c8_config_section(self):
        none = Path(self.tmp.name) / 'none.json'
        self.assertEqual(C.load(none, env={})['news'], {'enabled': True})
        self.assertFalse(C.load(none, {'news': {'enabled': 'false'}}, env={})['news']['enabled'])
        for bad in ({'news': False}, {'news': {'enabled': 'maybe'}}):
            with self.assertRaises(ValueError):
                C.load(none, bad, env={})
        self.assertIs(json.loads((ROOT / 'msas.config.example.json').read_text('utf-8'))['news']['enabled'], True)


class Route(unittest.TestCase):
    """The real app/server.py process: the archive is served, behind the same guards as every other /api route."""

    def run_server(self, data, **env):
        port = free_port()
        env = {**os.environ, 'HOST': '127.0.0.1', 'PORT': str(port), 'DATA_DIR': data, 'MSAS_REALTIME': 'false', **env}
        proc = subprocess.Popen([sys.executable, 'app/server.py'], cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.terminate)
        base = f'http://127.0.0.1:{port}'
        for _ in range(100):
            try:
                urllib.request.urlopen(base + '/api/health', timeout=1).close()
                return base
            except OSError:
                time.sleep(.1)
        self.fail('server did not start')

    def fetch(self, url, headers={}):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_route_serves_archive_is_guarded_and_can_be_switched_off(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data:
            events, week, _ = N.parse_feed(WEEK1)
            (Path(data) / 'news').mkdir()
            (Path(data) / 'news' / 'calendar.json').write_text(json.dumps({'fetched_at': N._iso(time.time()), 'events': events}), 'utf-8')
            base = self.run_server(data)
            status, body = self.fetch(base + '/api/news?from=2026-12-01T00:00:00Z')
            self.assertEqual((status, body['enabled'], len(body['events'])), (200, False, 2))
            self.assertEqual(self.fetch(base + '/api/news?from=nope')[0], 400)
            self.assertEqual(self.fetch(base + '/api/news', {'Origin': 'https://evil.example'})[0], 403)
            self.assertEqual(self.fetch(base + '/api/news', {'Host': 'evil.example'})[0], 403)
            guarded = self.run_server(data, MSAS_API_TOKEN='t0k3n')
            self.assertEqual(self.fetch(guarded + '/api/news')[0], 401)
            self.assertEqual(self.fetch(guarded + '/api/news', {'Authorization': 'Bearer t0k3n'})[0], 200)
            cfg = Path(data) / 'off.json'
            cfg.write_text(json.dumps({'news': {'enabled': False}}), 'utf-8')
            self.assertEqual(self.fetch(self.run_server(data, MSAS_CONFIG=str(cfg)) + '/api/news')[1]['events'], [])


if __name__ == '__main__':
    unittest.main()
