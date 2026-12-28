"""Feedback 5 F4 in real Chromium: New York time on every surface, the zone of a file, session lines, their settings, chart 2, a live chart with its
M15 companion, and the offline single file. Expected times and levels are written by hand or computed here in Python, never read from the page."""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('tests', 'scripts', 'app', '.')]
import fb_u1_support as U  # noqa: E402
import test_fb4_layout_browser as L  # noqa: E402
import v71_ui_harness as H  # noqa: E402

MIN, IDS = 60_000, {}
COLORS = {'asia': '#df6b92', 'london': '#55b9d1', 'nyam': '#762326', 'nypm': '#3861f6'}
UTC = timezone.utc
at = lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC)
ms = lambda s: int(at(s).timestamp() * 1000)


def feed(start, count, minutes, special=(), offset='+00:00', wall=0):
    """Flat candles High 101 / Low 99 except the special ones {UTC open: (high, low)}. offset: text written; wall: minutes added to the written clock."""
    out, special = ['Timestamp,Open,High,Low,Close,Volume'], dict(special)
    for i in range(count):
        t = at(start) + timedelta(minutes=i * minutes)
        h, lo = special.pop(f'{t:%Y-%m-%dT%H:%M}', (101, 99))
        out.append(f'{t + timedelta(minutes=wall):%Y-%m-%d %H:%M:%S}{offset},100,{h},{lo},{100.5 if i % 2 else 100.2},{50 + i % 9}')
    assert not special, special
    return '\n'.join(out).encode()


# Winter, New York = UTC-5. 16 December: Asia 01:00-05:00Z, London 07:00-10:00Z, NY AM 14:30-16:00Z, NY PM 18:30-21:00Z.
MARKS = {'2026-12-16T01:30': (105, 99), '2026-12-16T02:30': (105, 99), '2026-12-16T04:45': (101, 95), '2026-12-16T05:00': (104, 96),
         '2026-12-16T07:00': (104.5, 97), '2026-12-16T09:45': (104, 97), '2026-12-16T10:00': (104.5, 98), '2026-12-16T12:00': (105, 99),
         '2026-12-16T14:30': (104, 98), '2026-12-16T15:45': (103, 96.5), '2026-12-16T18:30': (103, 98), '2026-12-16T20:45': (103, 94)}
WANT = [('asia', 'high', 105, '01:30', '12:00', 'mitigated'), ('asia', 'low', 95, '04:45', '20:45', 'mitigated'),
        ('london', 'high', 104.5, '07:00', '10:00', 'mitigated'), ('london', 'low', 97, '07:00', '15:45', 'mitigated'),
        ('nyam', 'high', 104, '14:30', None, 'open'), ('nyam', 'low', 96.5, '15:45', '20:45', 'mitigated'),
        ('nypm', 'high', 103, '18:30', None, 'open'), ('nypm', 'low', 94, '20:45', None, 'open')]
WIN = ('2026-12-14T00:00', 400, 15)
AT = 2 * 96 + 83                                                            # the candle 20:45-21:00Z of 16 December
SETS = {'win': feed(*WIN, MARKS), 'plain': feed(*WIN, MARKS, ''), 'nywall': feed(*WIN, MARKS, '', -300), 'plus7': feed(*WIN, MARKS, '+07:00', 420),
        'nepal': feed('2026-12-14T00:00', 200, 30, offset='+05:45', wall=345), 'spring': feed('2026-03-06T00:00', 400, 15, {'2026-03-08T07:00': (106, 99), '2026-03-08T08:45': (101, 94)}),
        'fall': feed('2026-10-31T00:00', 200, 15), 'd1': feed('2026-01-01T00:00', 200, 1440), 'h1': feed('2026-12-01T00:00', 200, 60)}


def trend():
    """Zigzag candles with a drift: Major levels fall on session highs and lows."""
    out, p = ['Timestamp,Open,High,Low,Close,Volume'], 1000.0
    for i in range(300):
        t, q = at('2026-12-14T00:00') + timedelta(minutes=15 * i), p + (6 if i // 17 % 2 else -5) + (i * 7 % 5 - 2)
        out.append(f'{t:%Y-%m-%d %H:%M:%S}+00:00,{p},{max(p, q) + 1 + i % 3},{min(p, q) - 1 - i % 2},{q},5')
        p = q
    return '\n'.join(out).encode()


SETS['trend'] = trend()


def setUpModule():
    L.PW, L.BROWSER = H.require_browser()
    L.SERVER = H.Server().__enter__()
    for k, body in SETS.items():
        IDS[k] = L.IDS[k] = U.import_csv(L.SERVER.base, body, k + '.csv')


def tearDownModule():
    L.tearDownModule()


def levels(frame, day=None):
    """[(session, side, level, made, ended, state)] of the calculation, times as UTC HH:MM (of one UTC day)."""
    hm = lambda x: None if x is None else f'{datetime.fromtimestamp(x / 1000, UTC):%H:%M}'
    return [(x['session'], x['side'], x['level'], hm(x['made']), hm(x['ended']), x['state']) for x in frame.evaluate('MSASSessions.state().levels')
            if not day or f"{datetime.fromtimestamp(x['start'] / 1000, UTC):%m-%d}" == day]


class Page(unittest.TestCase):
    def open(self, name='win', index=None, storage=None, **kw):
        ctx, self.page = U.open_page(L.BROWSER, L.SERVER.base, storage=storage, **kw)
        self.addCleanup(ctx.close)
        self.pick(name, index)
        return self.page

    def pick(self, name, index=None):
        H.load_dataset(self.page, IDS[name], index)

    def tearDown(self):
        if getattr(self, 'page', None):
            self.assertEqual(self.page.errs, [])

    def wide(self, count):
        b = U.box(self.page)
        self.page.mouse.move(b['x'] + b['width'] / 2, b['y'] + 200)
        for _ in range(40):
            if U.vp(self.page)['count'] >= count:
                break
            self.page.mouse.wheel(0, 200)
            self.page.wait_for_timeout(60)
        self.assertGreaterEqual(U.vp(self.page)['count'], count)
        U.park(self.page)

    def hover(self, index):
        v, b = U.vp(self.page), U.box(self.page)
        self.page.mouse.move(b['x'] + v['left'] + (index - v['first'] + .5) * v['step'], b['y'] + 260)
        self.page.wait_for_timeout(120)

    def group(self, name):
        if not self.page.evaluate("document.getElementById('settingsDialog')?.open||false"):
            self.page.click('#openSettings')
        g = self.page.locator(f'details[data-group="{name}"]')
        if not g.evaluate('e=>e.open'):
            g.locator('summary').click()
        self.page.wait_for_timeout(100)


class NewYork(Page):
    def test_the_same_candles_written_in_two_zones_show_the_same_new_york_time(self):
        for name in ('win', 'plus7'):
            page = self.open(name, AT)
            self.hover(AT)
            self.assertIn('New York · EST', page.inner_text('#dataDetails'))
            self.assertEqual([page.inner_text(i) for i in ('#timeLabel', '#feedTime', '#crossTime', '#tooltip header', '#firstTime', '#lastTime')],
                             ['15:45', '2026-12-16 15:45', '2026-12-16 15:45', '2026-12-16 15:45', '19:00', '22:45'], name)
            # nothing but the display changed
            self.assertTrue(page.evaluate('i=>MSASStudio.snapshot().candles[i].time', AT).startswith('2026-12-16 20:45' if name == 'win' else '2026-12-17 03:45'))

    def test_no_surface_shows_the_clock_of_the_file(self):
        """Half-hour candles written in +05:45: the file's clock always reads :15 or :45, New York always :00 or :30."""
        page = self.open('nepal', 120, init=(U.TRACE,), storage="localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{internal:true,fvg:true,fvgZones:true,inside:true,raw:true,volume:true,advancedPanels:true,drawTools:true}}));")
        for lang in ('en', 'vi'):
            page.select_option('#languageSelect', lang)
            for k in (40, 120, 199):
                U.goto_index(page, k)
                self.hover(k - 5)
                text = page.evaluate("""()=>{const out=[];for(const e of document.querySelectorAll('body *')){if(['SCRIPT','STYLE'].includes(e.tagName))continue;
                  for(const n of e.childNodes)if(n.nodeType===3)out.push(n.data);for(const a of ['title','aria-label','aria-valuetext'])if(e.hasAttribute(a))out.push(e.getAttribute(a));}
                  return out.concat(__ops.filter(o=>o[0]==='text').map(o=>o[1]));}""")
                self.assertEqual([x for x in text if re.search(r'\d\d:(15|45)\b', x) and x != 'UTC+05:45' and not x.startswith('Timestamp,')], [], (lang, k))
                self.assertGreater(sum(bool(re.search(r'\d\d:(00|30)\b', x)) for x in text), 8, 'the search finds times')

    def test_the_axis_names_its_clock_at_every_window_size(self):
        for w in (700, 1024, 1280, 1440, 1920):
            self.open('win', AT, w=w, init=(U.TRACE,))
            for name, lang, want in (('win', 'en', 'NY · EST'), ('spring', 'en', 'NY · EDT'), ('plain', 'en', 'no time zone'), ('plain', 'vi', 'chưa rõ múi')):
                with self.subTest(w=w, name=name, lang=lang):
                    self.pick(name, 399)
                    self.page.select_option('#languageSelect', lang)
                    self.page.wait_for_timeout(150)
                    g = self.page.evaluate('MSASStudio.pane.geo()')
                    hit = [o for o in self.page.evaluate('__ops') if o[0] == 'text' and o[1] == want]
                    self.assertEqual(len(hit), 1)
                    self.assertGreater(hit[0][2], g['left'] + g['innerW'])
            self.page.context.close()

    def test_labels_that_would_repeat_one_hour_name_the_day(self):
        page = self.open('h1', init=(U.TRACE,))
        page.select_option('#dataTimeframe', 'H4')
        page.wait_for_timeout(300)
        U.goto_index(page, 49)
        axis = lambda: [o[1] for o in sorted((o for o in page.evaluate('__ops') if o[0] == 'text' and re.fullmatch(r'(\d\d-\d\d )?\d\d:\d\d', o[1])), key=lambda o: o[2])]
        self.assertGreater(sum(len(x) == 11 for x in axis()), 2)
        self.assertFalse([a for a, b in zip(axis(), axis()[1:]) if a == b], axis())       # a bare hour belongs to the day of the label before it

    def test_labels_follow_daylight_saving(self):
        page = self.open('spring')
        # 8 March 2026, 07:00Z: 02:00 does not exist
        for clock, want, zone in (('2026-03-08T06:45', '2026-03-08 01:45', 'EST'), ('2026-03-08T07:00', '2026-03-08 03:00', 'EDT'), ('2026-03-09T00:00', '2026-03-08 20:00', 'EDT')):
            i = (ms(clock) - ms('2026-03-06T00:00')) // (15 * MIN)
            U.goto_index(page, i)
            self.hover(i)
            self.assertEqual((page.inner_text('#crossTime'), page.inner_text('#feedTime')), (want, want))
            self.assertIn('New York · ' + zone, page.inner_text('#dataDetails'))
        self.pick('fall')
        for clock, want, zone in (('2026-11-01T05:30', '2026-11-01 01:30', 'EDT'), ('2026-11-01T06:30', '2026-11-01 01:30', 'EST'), ('2026-11-01T07:00', '2026-11-01 02:00', 'EST')):
            U.goto_index(page, (ms(clock) - ms('2026-10-31T00:00')) // (15 * MIN))
            self.assertEqual(page.inner_text('#feedTime'), want)
            self.assertIn('New York · ' + zone, page.inner_text('#dataDetails'))

    def test_a_daily_candle_keeps_its_date(self):
        page = self.open('d1', 100)
        self.hover(100)                                                     # 1 January + 100 days
        self.assertEqual([page.inner_text(i) for i in ('#timeLabel', '#feedTime', '#crossTime', '#tooltip header', '#firstTime')], ['04-11', '2026-04-11', '2026-04-11', '2026-04-11', '01-01'])
        self.assertEqual((page.evaluate('MSASSessions.state().reason'), levels(page)), ('tf', []))


class Zone(Page):
    def header(self):
        return [self.page.inner_text('#feedTime'), self.page.inner_text('#dataDetails').split(' · ', 2)[2]]

    def test_an_unknown_zone_is_said_and_never_guessed_until_the_user_names_it(self):
        page = self.open('plain', AT)
        self.assertEqual(self.header(), ['2026-12-16 20:45', 'time zone unknown'])
        self.assertEqual((page.evaluate('MSASSessions.state().reason'), levels(page)), ('zone', []))
        self.group('source')
        self.assertTrue(page.is_visible('#dataZone'))
        page.select_option('#dataZone', 'UTC')
        page.wait_for_timeout(200)
        self.assertEqual(self.header(), ['2026-12-16 15:45', 'New York · EST'])
        self.assertEqual(levels(page, '12-16'), WANT)
        page.select_option('#dataZone', 'UTC+07:00')
        page.wait_for_timeout(200)
        self.assertEqual(self.header()[0], '2026-12-16 08:45')
        page.reload(wait_until='networkidle')
        self.pick('plain', AT)
        self.assertEqual(self.header()[0], '2026-12-16 08:45', 'kept for this file')
        self.pick('nywall', AT)
        self.assertEqual(self.header(), ['2026-12-16 15:45', 'time zone unknown'], 'and for no other file')
        self.group('source')
        page.select_option('#dataZone', 'NY')
        page.wait_for_timeout(200)
        self.assertEqual(self.header(), ['2026-12-16 15:45', 'New York · EST'], 'the written clock is New York wall time')
        self.assertEqual(levels(page, '12-16'), WANT)
        page.select_option('#dataZone', '')
        page.wait_for_timeout(200)
        self.assertEqual((self.header()[1], levels(page)), ('time zone unknown', []))
        self.pick('win', AT)
        self.assertFalse(page.is_visible('#dataZone'), 'a file that states its zone is not asked about')


class Lines(Page):
    def test_levels_and_lines(self):
        page = self.open('win', AT, init=(U.TRACE,))
        self.assertEqual(levels(page, '12-16'), WANT)
        self.wide(100)
        v, st = U.vp(page), page.evaluate('MSASSessions.state()')
        x = lambda i: v['left'] + (i - v['first'] + .5) * v['step']
        i = lambda hm: 2 * 96 + (int(hm[:2]) * 60 + int(hm[3:])) // 15
        day = [q for q in st['lines'] if q['made'] >= ms('2026-12-16T00:00')]
        self.assertEqual(len(day), 8)
        for q, (session, side, level, made, ended, state) in zip(day, WANT):
            self.assertEqual((q['session'], q['side'], q['level'], q['state'], q['color'], 'text' in q), (session, side, level, state, COLORS[session], False))
            self.assertAlmostEqual(q['x1'], x(i(made)), delta=.01)
            self.assertAlmostEqual(q['x2'], x(i(ended)) if ended else v['left'] + v['innerW'], delta=.01, msg='an open line runs to the plot edge')
        ops = page.evaluate('__ops')
        solid = [(n, o) for n, o in enumerate(ops) if o[0] == 'stroke' and o[1] in COLORS.values()]
        self.assertEqual(len(solid), len(st['lines']))
        self.assertTrue(all(o[2] == 1 and o[4] == [] for _, o in solid), '1 CSS px, solid (Feedback 6, C)')
        self.assertEqual([o[1] for o in ops if o[0] == 'text' and re.search('asia|london|NY [AP]M', o[1], re.I)], [], 'no name in the plot')
        self.assertLessEqual(max(p[1] for _, o in solid for p in o[3]), v['left'] + v['innerW'] + .01, 'never on the axis')
        body = [n for n, o in enumerate(ops) if o[0] == 'rect' and str(o[1]).lower() in ('#ffffff', '#66bb6a')]
        self.assertTrue(body and max(n for n, _ in solid) < max(body))
        # pixels of the open NY AM high (104): exactly its colour, one row high, without a gap but where a candle stands on it
        q = day[4]
        x0, x1, y = int(q['x1'] + v['step']), int(q['x2']) - 1, int(q['y'])
        rows = page.evaluate("""([x,y,w])=>{const c=document.getElementById('chart').getContext('2d');return [-1,0,1].map(d=>{const p=c.getImageData(x,y+d,w,1).data;
          return Array.from({length:w},(_,i)=>'#'+[0,1,2].map(k=>p[4*i+k].toString(16).padStart(2,'0')).join(''));});}""", [x0, y, x1 - x0])
        on = [c == COLORS['nyam'] for c in rows[1]]
        self.assertNotIn(COLORS['nyam'], rows[0] + rows[2])
        self.assertGreater(sum(on), len(on) * .9)

    def test_a_session_line_stays_visible_on_a_major_level(self):
        """Session highs and lows are often MH/ML: Feedback 6, C: the session line is solid and lies below, so its colour shows in the gaps of the Major dashes."""
        page, seen = self.open('trend', init=(U.TRACE,)), 0
        for cursor in range(130, 299, 7):
            U.goto_index(page, cursor)
            page.wait_for_timeout(60)
            lines, ops = page.evaluate('[MSASSessions.state().lines,__ops]')
            major = {round(o[3][0][2], 1): n for n, o in enumerate(ops) if o[0] == 'stroke' and o[4] == [7, 4]}
            for q in lines:
                hit = [n for y, n in major.items() if abs(y - q['y']) < 1.5]
                if not hit or q['x2'] - q['x1'] < 60:
                    continue
                own = [n for n, o in enumerate(ops) if o[0] == 'stroke' and o[4] == [] and o[3] and abs(o[3][0][2] - q['y']) < .01 and o[1] == q['color']]
                self.assertLess(max(own), min(hit))
                x0, w = int(q['x1']), int(q['x2'] - q['x1'])
                row = page.evaluate("""([x,y,w])=>{const p=document.getElementById('chart').getContext('2d').getImageData(x,y,w,1).data;
                  return Array.from({length:w},(_,i)=>'#'+[0,1,2].map(k=>p[4*i+k].toString(16).padStart(2,'0')).join(''));}""", [x0, int(q['y']), w])
                self.assertGreater(sum(c == q['color'] for c in row), w * .12, (cursor, q))   # candles lie over the line
                seen += 1
        self.assertGreater(seen, 2, 'the data must hold such lines')

    def test_lines_never_change_the_price_scale_and_a_pointer_move_computes_nothing(self):
        page = self.open('win', AT)
        page.evaluate("()=>{const C=MSASSessionsCore,f=C.compute;window.__n=0;C.compute=(...x)=>{window.__n++;return f(...x);};}")
        b = U.box(page)
        for k in range(30):
            page.mouse.move(b['x'] + 200 + 9 * k, b['y'] + 200 + k)
        for _ in range(4):                                                  # a zoom and a pan draw, but compute nothing
            page.mouse.wheel(0, 200)
            page.wait_for_timeout(60)
        U.drag(page, b['x'] + 500, b['y'] + 200, 150, 0)
        page.wait_for_timeout(200)
        self.assertEqual(page.evaluate('__n'), 0)
        U.goto_index(page, AT - 1)
        self.assertGreater(page.evaluate('__n'), 0, 'the counter works')
        self.assertLessEqual(page.evaluate('__n'), 2)
        U.goto_index(page, AT)
        scale = 'JSON.stringify([MSASStudio.pane.geo().min,MSASStudio.pane.geo().max])'
        before = page.evaluate(scale)
        self.assertTrue(page.evaluate('MSASSessions.state().lines.length'))
        self.group('sessions')
        page.locator('#pref_sessions').uncheck()
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)
        st = page.evaluate('MSASSessions.state()')
        self.assertEqual((st['lines'], st['levels'], st['reason'], page.evaluate(scale)), ([], [], 'off', before))

    def test_replay_backwards_shows_what_was_known_then(self):
        page = self.open('win', 0)
        there = {}
        for k in range(AT - 90, AT + 1, 6):
            U.goto_index(page, k)
            there[k] = levels(page)
        for k in reversed(list(there)):
            U.goto_index(page, k)
            self.assertEqual(levels(page), there[k], k)
            edge = ms('2026-12-14T00:00') + (k + 1) * 15 * MIN
            self.assertTrue(all((x['ended'] or x['made']) + 15 * MIN <= edge for x in page.evaluate('MSASSessions.state().levels')))

    def test_settings_work_persist_and_say_why_nothing_is_drawn(self):
        page = self.open('win', AT)
        self.wide(100)
        self.group('sessions')
        self.assertTrue(page.is_checked('#pref_sessions') and not page.locator('#sessLabels').count() and not page.is_checked('#sessStop'))
        self.assertEqual((page.input_value('#sessDays'), page.is_visible('#sessStatus')), ('2', False))
        lines = lambda: page.evaluate('MSASSessions.state().lines')
        page.locator('#sess_asia').uncheck()
        page.evaluate("()=>{const e=document.getElementById('sessColor_nypm');e.value='#123456';e.dispatchEvent(new Event('input',{bubbles:true}));}")
        page.select_option('#sessDays', '1')
        page.wait_for_timeout(200)
        first = lines()
        self.assertEqual({q['session'] for q in first}, {'london', 'nyam', 'nypm'})
        self.assertEqual({q['color'] for q in first if q['session'] == 'nypm'}, {'#123456'})
        self.assertGreaterEqual(min(q['made'] for q in first), ms('2026-12-15T21:00'))
        page.locator('#sessStop').check()
        page.reload(wait_until='networkidle')
        self.pick('win', AT + 45)                                           # 17 December, 08:15Z: London runs again
        self.assertEqual([x[3:] for x in levels(page, '12-16') if x[0] == 'nyam'], [('14:30', None, 'open'), ('15:45', '20:45', 'mitigated')])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('msas.sessions.v1')")),
                         {'v': 1, 'days': 1, 'stop': True, **{k: {'on': k != 'asia', 'color': '#123456' if k == 'nypm' else c} for k, c in COLORS.items()}})
        self.group('sessions')
        self.assertEqual((page.input_value('#sessDays'), page.input_value('#sessColor_nypm'), page.is_checked('#sess_asia'), page.is_checked('#sessStop')), ('1', '#123456', False, True))
        page.click('#sessReset')
        self.assertEqual((page.input_value('#sessDays'), page.input_value('#sessColor_nypm'), page.is_checked('#sess_asia'), page.is_checked('#sessStop')), ('2', '#3861f6', True, False))
        page.keyboard.press('Escape')
        for name, en, vi in (('h1', '30 minutes or less', '30 phút trở xuống'), ('d1', '30 minutes or less', '30 phút trở xuống'), ('plain', 'time zone of this file is unknown', 'chưa rõ múi giờ')):
            self.pick(name, 150)
            self.assertEqual(lines(), [])
            for lang, want in (('en', en), ('vi', vi)):
                page.select_option('#languageSelect', lang)
                self.group('sessions')
                self.assertIn(want, page.inner_text('#sessStatus'))
                page.keyboard.press('Escape')

    def test_daylight_saving_sunday(self):
        page = self.open('spring', (ms('2026-03-08T09:00') - ms('2026-03-06T00:00')) // (15 * MIN) - 1)       # closes 09:00Z = 05:00 EDT
        self.assertEqual([x for x in levels(page, '03-08') if x[0] == 'london'], [('london', 'high', 106, '07:00', None, 'open'), ('london', 'low', 94, '08:45', None, 'open')])


class TwoCharts(L.Base):
    def test_every_timeframe_has_the_levels_of_the_stored_candles(self):
        page = self.open(a=('win', 'M15'), b=('win', 'M30'), sync=('symbol', 'range'))
        self.goto(page, AT + 12)                                            # closes 17 December 00:00Z, on every grid
        self.p2.wait_for_function('t=>MSASStudio.pane.view().cursor===t', arg=ms('2026-12-17T00:00'))
        self.assertEqual(levels(page, '12-16'), WANT)
        self.assertEqual(levels(self.p2), levels(page), 'M30')
        g, st = self.p2.evaluate('MSASStudio.viewport()'), self.p2.evaluate('MSASSessions.state()')
        self.assertTrue(st['lines'])
        for q in st['lines']:                                               # on the candle of this chart that holds the moment
            if q['a'] >= g['first']:
                self.assertEqual(q['a'], (q['made'] - ms('2026-12-14T00:00')) // (30 * MIN))
                self.assertAlmostEqual(q['x1'], g['left'] + (q['a'] - g['first'] + .5) * g['step'], delta=.01)
        for tf in ('H1', 'H4', 'D1'):                                       # Feedback 6, C03: nothing above 30 minutes, chart 1 is not touched
            self.p2.select_option('#dataTimeframe', tf)
            self.p2.wait_for_function('tf=>MSASStudio.pane.info().tf===tf', arg=tf)
            page.wait_for_timeout(300)
            st = self.p2.evaluate('MSASSessions.state()')
            self.assertEqual((st['levels'], st['lines'], st['reason']), ([], [], 'tf'), tf)
            self.assertEqual(levels(page, '12-16'), WANT)
        self.p2.select_option('#dataTimeframe', 'M30')
        self.p2.wait_for_function("MSASStudio.pane.info().tf==='M30'&&MSASSessions.state().lines.length>0")
        self.assertEqual(levels(self.p2), levels(page), 'back on M30')

    def test_inside_a_session_the_higher_timeframe_knows_only_its_closed_candles(self):
        page = self.open(a=('win', 'M15'), b=('win', 'M30'), sync=('symbol', 'range'))
        self.goto(page, 2 * 96 + 58)                                        # 14:30-14:45Z, NY AM is running; the M30 candle of 14:30 is not closed
        page.wait_for_timeout(500)
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.view().cursor'), ms('2026-12-16T14:30'))
        self.assertNotIn('nyam', [x[0] for x in levels(self.p2, '12-16')])
        self.assertIn(('nyam', 'high', 104, '14:30', None, 'running'), levels(page, '12-16'))

    def test_settings_and_the_zone_reach_chart_2(self):
        page = self.open(a=('plain', 'M15'), b=('plain', 'M30'), sync=('symbol', 'crosshair'))
        self.goto(page, AT)
        self.assertEqual((levels(page), levels(self.p2)), ([], []))
        page.evaluate("()=>{MSASMarketTime.setZone(MSASStudio.sourceInfo().base,'UTC');MSASSessions.set({days:4,london:{on:false,color:'#010203'}});}")
        self.p2.wait_for_function("MSASSessions.get().days===4&&MSASSessions.get().london.on===false&&MSASSessions.get().london.color==='#010203'")
        self.goto(self.p2, 137)
        self.assertNotIn('london', {x[0] for x in levels(self.p2)})
        self.assertTrue(levels(self.p2))
        self.assertIn('New York · EST', self.p2.evaluate("document.getElementById('dataDetails').textContent"))
        # the tag of the synced crosshair is New York time too
        x, y = self.point(page, AT - 4)
        page.mouse.move(x, y)
        page.wait_for_timeout(250)
        self.assertEqual(self.p2.inner_text('#syncCross b'), '2026-12-16 14:30')          # 19:45Z is in the candle of 19:30Z


class LiveCharts(unittest.TestCase):
    def start(self, pane1, pane2=None, count=60, ready=True, others=('M5', 'M30'), **rt):
        import server
        from market_gateway import manager as M
        from test_fb5_companion import Market
        from test_v71_ui_live import Live as Gateway
        self.M = M
        self.live = live = Gateway(count, **rt)
        self.addCleanup(live.stop)
        live.fx.__class__ = Market
        self.others = [live.manager.subscribe('binance', 'BTCUSDT', tf) for tf in others]
        self.subs = set(live.manager.series)
        self.close_to(count)
        data = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(data.cleanup)
        p = mock.patch.object(server, 'DATA', Path(data.name))
        p.start()
        self.addCleanup(p.stop)
        key = 'live:binance:BTCUSDT'
        st = {'v': 1, 'layout': '2v' if pane2 else '1', 'ratio': 50, 'sync': {}, 'pane1': {'id': key, 'tf': pane1}, 'pane2': pane2 and {'id': key, 'tf': pane2}}
        ctx = L.BROWSER.new_context(viewport={'width': 1366, 'height': 768}, reduced_motion='reduce', locale='en-US')
        self.addCleanup(ctx.close)
        self.page = page = ctx.new_page()
        self.errs = []
        page.on('pageerror', lambda e: self.errs.append(f'{e} {e.stack}'))
        page.on('console', lambda m: self.errs.append(m.text) if m.type == 'error' and 'favicon' not in m.text else None)
        page.add_init_script("if(window===parent&&!sessionStorage.getItem('s')){localStorage.setItem('msas.layout.v1',%s);sessionStorage.setItem('s','1');}" % json.dumps(json.dumps(st)))
        page.goto(live.base + '/?diagnostics=1')
        page.wait_for_function("tf=>window.MSASStudio&&MSASStudio.viewport&&MSASStudio.isLive()&&MSASStudio.pane.info().tf===tf", arg='M1', timeout=20000) if not pane2 else page.wait_for_function(L.READY, timeout=20000)
        if pane1 != 'M1':
            page.select_option('#liveTimeframe', pane1)
            page.wait_for_function('tf=>MSASStudio.isLive()&&MSASStudio.pane.info().tf===tf', arg=pane1, timeout=20000)
        if ready:
            page.wait_for_function("MSASSessions.state().last!==null", timeout=15000)
        return page

    def tearDown(self):
        self.assertEqual(self.errs, [])

    def close_to(self, n):
        self.live.n = n
        self.live.close_to(n)
        for s in self.others:
            s.step()

    def advance(self, n):
        """n minutes pass, for the venue and for the clock the companion was read with."""
        for _ in range(n):
            self.close_to(self.live.n + 1)
        for e in self.live.manager._companions.values():
            e['clock'] = (e['clock'][0] + n * MIN, e['clock'][1])
            e['retry'] = 0 if not n else e['retry']

    def expect(self, until, days=2, m15=None):
        """Brute force over the fake market in winter (New York = UTC-5): M15 candles closed at `until`."""
        from test_fb5_companion import M15, bar15
        fixes = self.live.fx.fixes
        bars = [(t, *(fixes.get(t) or bar15(t // M15))[1:3]) for t in range(until // M15 * M15 - 7 * 1440 * MIN, until // M15 * M15, M15)]
        out, day0 = [], until // (1440 * MIN) * 1440 * MIN
        for d in range(-days - 1, 1):
            for name, a, b in (('asia', 60, 300), ('london', 420, 600), ('nyam', 870, 960), ('nypm', 1110, 1260)):
                s, e = day0 + (d * 1440 + a) * MIN, day0 + (d * 1440 + b) * MIN
                mine = [x for x in bars if s <= x[0] < e]
                if s < until - days * 1440 * MIN or s >= until or not mine:
                    continue
                for side, k, f in (('high', 1, max), ('low', 2, min)):
                    level = f(x[k] for x in mine)
                    hit = next((x[0] for x in bars if x[0] >= e and (x[k] >= level if k == 1 else x[k] <= level)), None) if until >= e else None
                    out.append((s, name, side, level, next(x[0] for x in mine if x[k] == level), hit, 'running' if until < e else 'mitigated' if hit else 'open'))
        return sorted(out)

    def got(self, frame):
        return sorted((x['start'], x['session'], x['side'], x['level'], x['made'], x['ended'], x['state']) for x in frame.evaluate('MSASSessions.state().levels'))

    def test_an_m1_chart_and_an_m30_chart_show_the_same_levels(self):
        page = self.start('M1', 'M30')
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        p2.wait_for_function("MSASSessions.state().last!==null", timeout=15000)
        now = self.live.T0 + 60 * MIN
        want = self.expect(now)
        self.assertEqual(len(want), 16)
        self.assertEqual(self.got(page), want)
        self.assertEqual(self.got(p2), want, 'at the live head the newest closed M15 candle counts, not the last M30 candle')
        self.assertEqual(self.live.fx.asked(), 1, 'one question to the venue for two charts')
        self.assertEqual(set(self.live.manager.series), self.subs, 'no subscription')

    def test_a_running_session_follows_the_m1_candles_and_the_next_m15_candle(self):
        page = self.start('M1')
        self.live.fx.fixes = {self.live.T0 + 60 * MIN: (100, 130, 99, 100)}                  # its high is made in minute 4, which closes at 01:05
        self.advance(4)
        page.wait_for_function('n=>MSASStudio.pane.times().close.at(-1)===n', arg=self.live.T0 + 64 * MIN)
        head = lambda: next(x for x in page.evaluate('MSASSessions.state().levels') if x['start'] == self.live.T0 + 60 * MIN and x['side'] == 'high')
        self.assertLess(head()['level'], 130)
        self.advance(1)
        page.wait_for_function('n=>MSASStudio.pane.times().close.at(-1)===n', arg=self.live.T0 + 65 * MIN)
        page.wait_for_timeout(150)
        self.assertEqual((head()['level'], head()['made'], head()['state']), (130, self.live.T0 + 64 * MIN, 'running'), 'to the minute, without waiting for the M15 candle')
        asked = self.live.fx.asked()
        self.advance(10)
        page.wait_for_function('n=>MSASSessions.state().last===n', arg=self.live.T0 + 75 * MIN, timeout=10000)
        self.assertEqual(self.live.fx.asked(), asked + 1)
        self.assertEqual(self.got(page), self.expect(self.live.T0 + 75 * MIN))

    def test_nothing_is_drawn_or_asked_for_above_30_minutes(self):
        page = self.start('H1', 'H4', ready=False, others=('M5', 'M30', 'H1', 'H4'))
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        page.wait_for_timeout(1500)
        for f in (page, p2):
            st = f.evaluate('MSASSessions.state()')
            self.assertEqual((st['levels'], st['lines'], st['reason'], st['asks']), ([], [], 'tf', 0))
        self.assertEqual(self.live.manager._companions, {}, 'no M15 history is asked for')
        page.select_option('#liveTimeframe', 'M30')                          # and back: one request, the full set
        page.wait_for_function("MSASStudio.pane.info().tf==='M30'&&MSASSessions.state().last!==null", timeout=20000)
        self.assertEqual(self.got(page), self.expect(self.live.T0 + 60 * MIN))
        self.assertEqual(self.live.fx.asked() > 0, True)

    def test_the_past_of_an_m30_chart(self):
        page = self.start('M30', ready=False, history_limit=200)
        n = page.evaluate('MSASStudio.pane.candles().length')
        page.wait_for_timeout(600)
        plain = lambda rows: [x[:4] + x[6:] for x in rows]                  # its own candles say when a level was made to the half hour only
        self.assertEqual((plain(self.got(page)), page.evaluate('MSASSessions.state().want')), (plain(self.expect(self.live.T0 + 60 * MIN)), None), 'four days of its own: nothing to ask for')
        for back in (125, 150, 190):                                        # 2.6 to 4 days: two days before that are not on this chart
            U.goto_index(page, n - 1 - back)
            until = page.evaluate('MSASStudio.pane.view().cursor')
            page.wait_for_function("MSASSessions.state().reason===''&&!MSASSessions.state().asking", timeout=10000)
            self.assertEqual(plain(self.got(page)), plain(self.expect(until)), back)
            self.assertTrue(all((x[5] or x[4]) < until for x in self.got(page)), 'no look-ahead')
        asks = page.evaluate('MSASSessions.state().asks')
        U.goto_index(page, n - 1 - 150)
        page.wait_for_timeout(500)
        self.assertEqual(page.evaluate('MSASSessions.state().asks'), asks, 'a block of the past is kept')

    def test_a_failing_venue_keeps_the_last_lines_and_the_chart(self):
        page = self.start('M30')
        good = self.got(page)
        self.live.fx.down = {'m15': 1}
        self.advance(15)
        page.evaluate('MSASSessions.refresh()')
        page.wait_for_function("MSASSessions.state().reason==='late'", timeout=10000)
        self.assertEqual(self.got(page), good)
        page.click('#openSettings')
        page.locator('details[data-group="sessions"] summary').click()
        self.assertIn('trying again', page.inner_text('#sessStatus'))
        page.keyboard.press('Escape')
        self.live.fx.down = {}
        for e in self.live.manager._companions.values():
            e['retry'] = 0
        page.evaluate('MSASSessions.refresh()')
        page.wait_for_function("MSASSessions.state().reason===''", timeout=10000)
        self.assertEqual(self.got(page), self.expect(self.live.T0 + 75 * MIN))

    def test_an_answer_for_an_instrument_that_was_left_is_dropped(self):
        page = self.start('M30')
        held = []
        page.route('**/api/live/companion*', lambda r: held.append(r))
        page.evaluate('MSASSessions.refresh()')
        page.wait_for_function('MSASSessions.state().asking')
        page.select_option('#datasetSelect', 'btcusd-sample')
        page.wait_for_function("!MSASStudio.isLive()")
        page.wait_for_timeout(300)
        st = page.evaluate('MSASSessions.state()')
        self.assertEqual((st['want'], st['asking'], st['levels'], st['reason']), (None, False, [], 'zone'))
        for r in held:
            try:
                r.fulfill(json={'provider': 'binance', 'symbol': 'BTCUSDT', 'rows': [], 'stale': False, 'next_ms': 0})
            except Exception:
                pass                                                        # the page had given the request up
        page.wait_for_timeout(300)
        self.assertEqual(page.evaluate('MSASSessions.state().levels'), [])

    def test_a_malformed_answer_draws_nothing_wrong(self):
        page = self.start('M30')
        good = self.got(page)
        page.route('**/api/live/companion*', lambda r: r.fulfill(json={'provider': 'binance', 'symbol': 'BTCUSDT', 'rows': [[1, 2, 3]], 'stale': False, 'next_ms': 0}))
        page.evaluate('MSASSessions.refresh()')
        page.wait_for_function("MSASSessions.state().failed>0&&MSASSessions.state().reason==='late'", timeout=10000)
        self.assertEqual(self.got(page), good)


class SingleFile(unittest.TestCase):
    def test_offline(self):
        import build_standalone
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            out = Path(tmp) / 'offline.html'
            out.write_text(build_standalone.build(), encoding='utf-8')
            ctx = L.BROWSER.new_context(viewport={'width': 1366, 'height': 768}, offline=True, reduced_motion='reduce')
            self.addCleanup(ctx.close)
            page, errs, reqs = ctx.new_page(), [], []
            page.on('pageerror', lambda e: errs.append(str(e)))
            page.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
            page.on('request', lambda r: reqs.append(r.url) if not r.url.startswith(('file:', 'data:', 'blob:')) else None)
            page.goto(out.as_uri() + '?diagnostics=1')
            page.wait_for_function('window.MSASStudio&&MSASStudio.pane.candles().length>0')
            page.set_input_files('#csvFile', {'name': 'win.csv', 'mimeType': 'text/csv', 'buffer': SETS['win']})
            page.wait_for_function('MSASStudio.pane.candles().length===400')
            U.goto_index(page, AT)
            self.assertEqual(levels(page, '12-16'), WANT)
            self.assertTrue(page.evaluate('MSASSessions.state().lines.length'))
            self.assertEqual(page.inner_text('#feedTime'), '2026-12-16 15:45')
            self.assertEqual((errs, reqs), ([], []))


if __name__ == '__main__':
    unittest.main()
