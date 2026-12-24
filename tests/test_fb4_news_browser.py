"""Feedback 4 lane C in a real Chromium (C2-C9): markers on the time axis, popover, countdown chip, off switch.

Real app/server.py with a seeded news archive (the network is never contacted: real-time is off, or on the offline
simulator), imported synthetic datasets, real mouse and keyboard input. MSAS_FB4_SHOTS=<folder> keeps screenshots."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'app')]
import fb_u1_support as U  # noqa: E402
import news_calendar as N  # noqa: E402

H = U.H
SHOTS = os.environ.get('MSAS_FB4_SHOTS')
pw = browser = None


def setUpModule():
    global pw, browser
    pw, browser = H.require_browser()


def tearDownModule():
    browser.close()
    pw.stop()


def row(title, at, forecast='0.2%', previous='0.3%'):
    return {'title': title, 'country': 'USD', 'impact': 'High', 'date': at, 'forecast': forecast, 'previous': previous}


# 13:30 UTC on 23 Dec is inside every dataset below; two releases share that moment.
ROWS = [row('Core PCE Price Index m/m', '2026-12-23T08:30:00-05:00'), row('Final GDP q/q', '2026-12-23T08:30:00-05:00', '4.3%', '4.3%'),
        row('Unemployment Claims <b>x</b>', '2026-12-23T16:00:00-05:00', '', '')]
EVENT = datetime(2026, 12, 23, 13, 30)


def candles_csv(minutes, count, event_index, zone='+00:00'):
    """``count`` candles of ``minutes``; the candle that contains EVENT is number ``event_index``."""
    step = timedelta(minutes=minutes)
    base = datetime(2026, 12, 23)
    first = base + step * ((EVENT - base) // step) - step * event_index
    rows = ['Timestamp,Open,High,Low,Close,Volume']
    for i in range(count):
        p = 100 + (i % 7)
        rows.append(f'{first + step * i:%Y-%m-%d %H:%M:%S}{zone},{p},{p + 3},{p - 2},{p + 1},5')
    fraction = (EVENT - (first + step * event_index)) / step
    return '\n'.join(rows).encode(), fraction


class Server:
    """app/server.py on a free port with a seeded archive; ``config`` = msas.config.json content."""

    def __init__(self, rows, config=None):
        self.rows, self.config = rows, config

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(self.tmp.name)
        (data / 'news').mkdir()
        events = N.parse_feed(self.rows)[0]
        (data / 'news' / 'calendar.json').write_text(json.dumps({'fetched_at': N._iso(time.time() - 180), 'events': events}), 'utf-8')
        port = H.free_port()
        self.base = f'http://127.0.0.1:{port}'
        env = {**os.environ, 'HOST': '127.0.0.1', 'PORT': str(port), 'DATA_DIR': str(data), 'MSAS_REALTIME': 'false'}
        if self.config:
            del env['MSAS_REALTIME']
            (data / 'cfg.json').write_text(json.dumps({**self.config, 'storage': {'data_dir': str(data / 'market')}}), 'utf-8')
            env['MSAS_CONFIG'] = str(data / 'cfg.json')
        self.proc = subprocess.Popen([sys.executable, 'app/server.py'], cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                urllib.request.urlopen(self.base + '/api/health', timeout=1).close()
                return self
            except OSError:
                time.sleep(.1)
        self.__exit__()
        raise RuntimeError('server health timeout')

    def __exit__(self, *exc):
        self.proc.terminate()
        self.proc.wait(10)
        self.tmp.cleanup()


def shot(page, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / (name + '.png')))


def markers(page):
    """[{ids, x (chart px), top, w, h, count, label}] left to right."""
    return page.evaluate("""()=>{const c=document.getElementById('chart').getBoundingClientRect();
      return [...document.querySelectorAll('.news-marker')].map(b=>{const r=b.getBoundingClientRect();
      return {ids:b.dataset.eventIds,x:r.x+r.width/2-c.x,top:r.y-c.y,w:r.width,h:r.height,count:b.querySelector('em').textContent,label:b.getAttribute('aria-label')};}).sort((a,b)=>a.x-b.x);}""")


def settle(page, count):
    page.wait_for_function('n=>document.querySelectorAll(".news-marker").length===n', arg=count, timeout=5000)


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(ROWS).__enter__()
        cls.sets = {}
        for name, minutes, index in (('M15', 15, 20), ('H1', 60, 20), ('H4', 240, 20), ('D1', 1440, 20)):
            data, fraction = candles_csv(minutes, 30, index)
            cls.sets[name] = (U.import_csv(cls.server.base, data, f'news_{name}.csv'), index, fraction)
        data, _ = candles_csv(60, 30, 20, zone='')
        cls.naive = U.import_csv(cls.server.base, data, 'news_naive.csv')

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__()

    def open(self, dataset='H4', w=1366, h=768, **kw):
        ctx, page = U.open_page(browser, self.server.base, w, h, **kw)
        self.addCleanup(ctx.close)
        self.load(page, dataset)
        return page

    def load(self, page, name):
        ident = self.naive if name == 'naive' else self.sets[name][0]
        if page.evaluate('MSASStudio.datasetId()') != ident:    # re-selecting reloads later and would reset the cursor
            page.select_option('#datasetSelect', ident)
            page.wait_for_function('i=>MSASStudio.datasetId()===i', arg=ident)
        page.wait_for_function('window.MSASNews&&MSASNews.state().count>0')     # /api/news arrives on its own time
        U.goto_index(page, 29)

    def expected_x(self, page, index, fraction):
        v = U.vp(page)
        return v['left'] + (index - v['first'] + fraction) * v['step']

    def test_c2_exact_position_on_every_timeframe(self):
        page = self.open('M15')
        for name, (ident, index, fraction) in self.sets.items():
            self.load(page, name)
            first = markers(page)[0]
            self.assertAlmostEqual(first['x'], self.expected_x(page, index, fraction), delta=.6, msg=name)
            v = U.vp(page)
            self.assertGreaterEqual(first['top'], v['bottom'], 'below the plot')
            self.assertLessEqual(first['top'] + first['h'], v['h'] - 34, 'above the time labels')
        self.assertEqual(self.sets['H4'][2], .375)
        self.assertEqual(page.errs, [])

    def test_c2_position_follows_zoom_pan_and_nodes_are_reused(self):
        page = self.open('H1')
        _, index, fraction = self.sets['H1']
        page.evaluate("window.__m=document.querySelector('.news-marker');window.__n=0;"
                      "new MutationObserver(l=>window.__n+=l.length).observe(document.getElementById('newsLayer'),{subtree:true,childList:true,attributes:true})")
        for _ in range(5):
            page.evaluate('MSASStudio.redraw()')
            page.wait_for_timeout(40)
        self.assertEqual(page.evaluate('window.__n'), 0, 'unchanged frames must not touch the DOM')
        U.zoom(page, -2)
        self.assertAlmostEqual(markers(page)[0]['x'], self.expected_x(page, index, fraction), delta=.6)
        self.assertTrue(page.evaluate("window.__m===document.querySelector('.news-marker')"))
        cx, cy = U.plot_center(page)
        U.drag(page, cx, cy, 120, 0)
        self.assertAlmostEqual(markers(page)[0]['x'], self.expected_x(page, index, fraction), delta=.6)
        # wheel over a marker still zooms the chart
        before = U.vp(page)['visibleBars']
        box = page.locator('.news-marker').first.bounding_box()
        page.mouse.move(box['x'] + 8, box['y'] + 8)
        page.mouse.wheel(0, -300)
        page.wait_for_function('b=>MSASStudio.viewport().visibleBars!==b', arg=before)

    def test_c3_popover_opens_and_closes_by_mouse_and_keyboard_in_en_and_vi(self):
        page = self.open('H4')
        first = page.locator('.news-marker').first
        first.click()
        pop = page.locator('#newsPopover')
        self.assertTrue(pop.is_visible())
        text = pop.inner_text()
        for part in ('Core PCE Price Index m/m', 'Final GDP q/q', '2026-12-23 13:30 UTC', 'FORECAST', '0.2%', 'PREVIOUS', '4.3%',
                     'preferred inflation measure', 'Forex Factory', 'updated 3 min ago'):
            self.assertIn(part.lower(), text.lower())
        self.assertNotIn('actual', text.lower())
        self.assertEqual(first.get_attribute('aria-expanded'), 'true')
        self.assertTrue(page.is_visible('.news-line'))
        pb = pop.bounding_box()
        self.assertTrue(pb['x'] >= 0 and pb['y'] >= 0 and pb['x'] + pb['width'] <= 1366 and pb['y'] + pb['height'] <= 768, pb)
        shot(page, 'en_1366_popover')
        first.click()
        self.assertFalse(pop.is_visible(), 'the marker toggles')
        first.click()
        page.keyboard.press('Escape')
        self.assertFalse(pop.is_visible())
        self.assertEqual(page.evaluate("document.activeElement.className"), 'news-marker')
        page.keyboard.press('Enter')
        self.assertTrue(pop.is_visible(), 'keyboard opens it')
        page.locator('#newsPopover .news-x').click()
        self.assertFalse(pop.is_visible())
        first.click()
        cx, cy = U.plot_center(page)
        page.mouse.click(cx - 200, cy - 150)
        self.assertFalse(pop.is_visible(), 'outside click closes')
        U.goto_index(page, 29)
        page.select_option('#languageSelect', 'vi')
        page.wait_for_timeout(200)
        self.assertEqual(page.inner_text('#toggleNews').strip(), 'Tin USD')
        first.click()
        text = pop.inner_text().lower()
        for part in ('dự báo', 'kỳ trước', 'lạm phát fed ưa dùng', 'nguồn: lịch forex factory'):
            self.assertIn(part, text)
        shot(page, 'vi_1366_popover')
        # feed text is data, never markup
        page.keyboard.press('Escape')
        last = page.locator('.news-marker').last
        last.click()
        self.assertIn('<b>x</b>', pop.inner_text())
        self.assertEqual(page.locator('#newsPopover b').count(), 0)
        self.assertIn('—', pop.inner_text())
        self.assertEqual(page.errs, [])

    def test_c4_same_moment_and_overlapping_markers_collapse(self):
        page = self.open('H4')
        got = markers(page)
        self.assertEqual([(m['count'], len(m['ids'].split(','))) for m in got], [('2', 2), ('', 1)])
        self.assertIn('2 high-impact USD news events', got[0]['label'])
        self.load(page, 'D1')                                     # 13:30 and 21:00 are 0.31 slot apart: one marker
        got = markers(page)
        self.assertEqual([m['count'] for m in got], ['3'])

    def test_c2_replay_hides_news_after_the_cursor(self):
        page = self.open('H1')
        _, index, _ = self.sets['H1']
        U.goto_index(page, index - 1)
        self.assertEqual(markers(page), [])
        U.goto_index(page, index)
        self.assertEqual(len(markers(page)), 1)
        self.assertEqual(page.locator('#newsNext:visible').count(), 0, 'no countdown in replay')

    def test_c8_layer_switch_hides_everything_and_is_remembered(self):
        page = self.open('H4')
        button = page.locator('#toggleNews')
        self.assertEqual(button.get_attribute('aria-pressed'), 'true')
        button.click()
        settle(page, 0)      # the switch takes effect with the next frame
        self.assertEqual((button.get_attribute('aria-pressed'), markers(page)), ('false', []))
        page.reload(wait_until='networkidle')
        page.wait_for_selector('#toggleNews')
        self.load(page, 'H4')
        self.assertEqual(markers(page), [])
        page.locator('#toggleNews').click()
        settle(page, 2)
        self.assertEqual(len(markers(page)), 2)

    def test_markers_work_with_a_drawing_tool_and_never_draw_or_seek(self):
        page = self.open('H4', storage="localStorage.setItem('msas.prefs.v1',JSON.stringify({v:2,layers:{drawTools:true}}))")
        page.click('#drawTools [data-tool=trend]')
        page.locator('.news-marker').first.click()
        self.assertTrue(page.is_visible('#newsPopover'))
        self.assertEqual(page.evaluate('[MSASDraw.state().count,MSASStudio.viewport().current]'), [0, 29])

    def test_c9_unknown_time_zone_places_nothing_and_says_why(self):
        page = self.open('naive')
        got = markers(page)
        self.assertEqual([m['ids'] for m in got], [''])
        self.assertIn('no time zone', got[0]['label'])
        page.locator('.news-marker').click()
        self.assertIn('no known time zone', page.inner_text('#newsPopover'))
        shot(page, 'en_1366_no_zone')

    def test_layout_wide_and_narrow(self):
        for name, w, h, lang in (('en_1920', 1920, 1080, 'en'), ('vi_1920', 1920, 1080, 'vi'), ('en_600', 600, 800, 'en'), ('vi_390', 390, 740, 'vi')):
            page = self.open('H4', w, h)
            page.select_option('#languageSelect', lang)
            page.wait_for_timeout(200)
            page.locator('.news-marker').first.click()
            pb = page.locator('#newsPopover').bounding_box()
            self.assertTrue(pb['x'] >= 0 and pb['y'] >= 0 and pb['x'] + pb['width'] <= w and pb['y'] + pb['height'] <= h, (name, pb))
            shot(page, name)


class Live(unittest.TestCase):
    """The offline simulator: live head, news fetch off, countdown to the next event."""

    def test_c5b_countdown_chip_opens_the_event(self):
        now = datetime.now(timezone.utc)
        rows = [row('CPI m/m', (now + timedelta(minutes=40)).isoformat(timespec='seconds')),
                row('Retail Sales m/m', (now + timedelta(minutes=40)).isoformat(timespec='seconds')),
                row('FOMC Statement', (now + timedelta(days=2)).isoformat(timespec='seconds'), '', '')]
        config = {'realtime': {'enabled': True, 'simulator': True, 'default_provider': 'simulated', 'fallback_providers': [],
                               'transport': 'rest', 'engine_worker': 'off',
                               'autostart': [{'provider': 'simulated', 'symbol': 'BTCUSDT', 'timeframes': ['M15']}]}}
        with Server(rows, config) as server:
            ctx, page = U.open_live(browser, server.base, 1366, 768)
            try:
                page.wait_for_selector('#newsNext:visible')
                first = page.inner_text('#newsNext b')
                self.assertRegex(first, r'^(39|40)m \d+s$')
                self.assertRegex(page.inner_text('#newsNext'), r'^2× (CPI|Retail Sales) m/m', 'the second release of that moment is not mentioned')
                self.assertEqual(page.evaluate("(()=>{const b=document.querySelector('.news-next-title');return b.scrollHeight-b.clientHeight})()"), 0, 'letters cut off')
                page.wait_for_function('t=>document.querySelector("#newsNext b").textContent!==t', arg=first, timeout=4000)
                # 40 minutes ahead is far right of the plot (the simulator runs behind the wall clock): no marker, never pinned
                self.assertEqual(markers(page), [])
                page.evaluate('()=>{window.__slots=[];MSASStudio.showFuture=n=>{window.__slots.push(n)}}')
                page.locator('#newsNext').click()
                self.assertIn('in 3', page.inner_text('#newsPopover'))
                self.assertEqual(page.locator('#newsPopover article').count(), 2, 'both releases are explained')
                slots = page.evaluate('window.__slots')
                self.assertEqual(len(slots), 1, 'the chip asks the chart to bring the event into view')
                newest = page.evaluate('(()=>{const c=MSASStudio.snapshot().candles;return c[c.length-1].open_ms})()')
                at = datetime.fromisoformat(rows[0]['date']).timestamp() * 1000
                self.assertAlmostEqual(slots[0], (at - newest) // 900_000, delta=2)
                shot(page, 'en_1366_live')
                # the open popover counts down with the chip, keeps the focus through a data refresh and keeps its keys to itself
                clock = page.inner_text('#newsPopover .news-time >> nth=0')
                page.wait_for_function("t=>document.querySelector('#newsPopover .news-time').textContent!==t", arg=clock, timeout=4000)
                page.keyboard.press('Tab')
                self.assertEqual(page.evaluate('document.activeElement.className'), 'news-x')
                page.evaluate('MSASNews.reload()')
                page.wait_for_timeout(300)
                self.assertEqual(page.evaluate('document.activeElement.className'), 'news-x', 'a refresh drops the focus')
                page.focus('#newsPopover')
                before = page.evaluate('MSASStudio.viewport().current')
                page.keyboard.press('ArrowLeft')
                page.keyboard.press(' ')
                page.wait_for_timeout(150)
                self.assertEqual(page.evaluate('MSASStudio.viewport().current') >= before, True, 'a key in the popover moved the replay')
                self.assertNotIn('playing', page.get_attribute('#play', 'class') or '')
                page.keyboard.press('Escape')
                self.assertEqual(page.evaluate('document.activeElement.id'), 'newsNext')
                # when the next release takes over the chip, its popover must not keep the previous one
                page.locator('#newsNext').click()
                page.evaluate('()=>{const real=Date.now;Date.now=()=>real()+45*60000;window.__restore=()=>{Date.now=real}}')
                page.wait_for_function("/FOMC/.test(document.querySelector('#newsNext').textContent)", timeout=4000)
                self.assertFalse(page.locator('#newsPopover').is_visible(), 'popover of the previous release stayed open')
                page.evaluate('window.__restore()')
                page.select_option('#languageSelect', 'vi')
                page.wait_for_function("/^\\d+p \\d+s$/.test(document.querySelector('#newsNext b').textContent)")   # compact: the chip is narrow
                # Vietnamese live mode at 1366: one row, Help included
                self.assertEqual(page.evaluate("(()=>{const y=i=>document.getElementById(i).getBoundingClientRect().top;return Math.abs(y('helpData')-y('uploadData'))})()"), 0, 'the top bar wraps')
                page.set_viewport_size({'width': 390, 'height': 740})
                page.wait_for_timeout(500)
                chip = page.locator('#newsNext').bounding_box()
                self.assertLessEqual(chip['x'] + chip['width'], 390)
                self.assertEqual(page.evaluate("(()=>{const c=document.getElementById('newsNext');return c.scrollWidth-c.clientWidth})()"), 0, 'countdown cut off')
                shot(page, 'vi_390_live')
                self.assertEqual(page.errs, [])
            finally:
                ctx.close()


class Offline(unittest.TestCase):
    def test_c8_single_file_build_has_no_news_and_no_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'offline.html'
            subprocess.run([sys.executable, 'scripts/build_standalone.py', '--output', str(out)], cwd=ROOT, check=True,
                           stdout=subprocess.DEVNULL)
            ctx = browser.new_context()
            try:
                page = ctx.new_page()
                errors, requests = [], []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.on('request', lambda r: requests.append(r.url))
                page.add_init_script('window.__asked=[];const f=window.fetch;window.fetch=(u,o)=>{window.__asked.push(String(u));return f(u,o)}')
                page.goto(out.as_uri())
                page.wait_for_function("window.MSASNews&&document.querySelector('#progressCount').textContent.includes('/')")
                page.wait_for_timeout(500)
                self.assertEqual(page.evaluate("[MSASNews.state().count,!!document.getElementById('toggleNews'),"
                                               "document.querySelectorAll('.news-marker').length,getComputedStyle(document.getElementById('newsLayer')).position]"),
                                 [0, False, 0, 'absolute'])
                self.assertEqual([u for u in requests if not u.startswith(('file:', 'data:'))], [])
                self.assertEqual(page.evaluate('window.__asked'), [], 'the offline file never asks for news')
                self.assertEqual(errors, [])
            finally:
                ctx.close()


if __name__ == '__main__':
    unittest.main()
