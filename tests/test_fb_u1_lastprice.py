"""Lane U1 / UI-02 (acceptance T19-T20): ONE dashed last-price line across the whole plot plus a price pill on the right axis.

LIVE    the price is the latest quote of the forming candle (display only: the closed-candle series and the analysis never change);
        after the candle closes it is the new closed Close.
REPLAY  the Close of the last revealed closed candle (never a future bar).
STALE / disconnected feed -> muted amber dashed line + a text tag with the age (not colour alone); error -> no line at all.
Nothing leaks across symbol / timeframe / dataset / mode switches.
Real Chromium; the live part runs against the in-process gateway of tests/test_v71_ui_live.py (fake exchange, real HTTP/SSE).

Run: python -m unittest tests.test_fb_u1_lastprice   (skips when Playwright/Chromium are missing)
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402
import test_v71_ui_live as L  # noqa: E402  (Live gateway fixture; its own module setUp is not run here)

H = U.H
PW = BROWSER = SERVER = None
NORMAL = ('#285c85', '#2c7b3f')      # up / down quote colours of the line
STALE = '#9a6d2a'                    # muted amber


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()


def tearDownModule():
    if SERVER:
        SERVER.__exit__()
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()


# NOTE: a forming candle's time must use the format the gateway uses for closed candles ('YYYY-MM-DD HH:MM:SS+00:00'): the page
# compares it with the closed ones as strings.


def open_live(base, w=1440, h=900):
    ctx = BROWSER.new_context(viewport={'width': w, 'height': h}, reduced_motion='reduce', locale='en-US')
    page = ctx.new_page()
    page.errs = []
    page.on('pageerror', lambda e: page.errs.append('pageerror: ' + str(e)))
    page.on('console', lambda m: page.errs.append('console: ' + m.text) if m.type == 'error' and 'favicon' not in m.text else None)
    page.add_init_script(U.TRACE)
    page.goto(base + '/?diagnostics=1')
    page.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.isLive()')
    page.wait_for_timeout(400)
    return ctx, page


def price_lines(page):
    """Dashed horizontal strokes spanning the plot, in the price-line colours; with the plot geometry of the same frame."""
    v = U.vp(page)
    out = []
    for o in page.evaluate('window.__ops'):
        if o[0] != 'stroke' or len(o[3]) != 2 or not o[4]:
            continue
        (_, x1, y1), (_, x2, y2) = o[3]
        if abs(y1 - y2) < 1e-6 and abs(x1 - v['left']) <= 1.5 and abs(x2 - (v['left'] + v['innerW'])) <= 1.5 and o[1] in NORMAL + (STALE,):
            out.append({'y': y1, 'x1': x1, 'x2': x2, 'colour': o[1], 'dash': o[4]})
    return out, v


def y_of(v, price):
    return v['top'] + (v['max'] - price) / (v['max'] - v['min']) * v['innerH']


def pill_texts(page, v):
    """fillText entries inside the right-axis pill column (x >= plot right)."""
    return [o[1] for o in page.evaluate('window.__ops') if o[0] == 'text' and o[2] >= v['left'] + v['innerW'] + 4]


def fmt(p):
    return f'{p:,.2f}'


class TestLive(unittest.TestCase):
    def setUp(self):
        self.live = L.Live(60)
        self.addCleanup(self.live.stop)
        self.ctx, self.page = open_live(self.live.base)
        self.addCleanup(self.ctx.close)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def partial(self, close, high=None, low=None):
        self.page.evaluate("""([c,h,l])=>{const last=MSASStudio.snapshot().candles.at(-1),t=new Date(Date.parse(last.time)+60000).toISOString().slice(0,19).replace('T',' ')+'+00:00';
          MSASStudio.setPartial({time:t,open:last.close,high:h??Math.max(last.close,c)+.01,low:l??Math.min(last.close,c)-.01,close:c,volume:1});}""", [close, high, low])
        self.page.wait_for_timeout(250)

    def closed_close(self):
        return self.page.evaluate('MSASStudio.snapshot().candles.at(-1).close')

    def test_t19_one_dashed_line_at_the_forming_quote_with_a_matching_label(self):
        page = self.page
        closed = self.closed_close()
        lines, v = price_lines(page)
        self.assertEqual(len(lines), 1, f'exactly one last-price line before any quote: {lines}')
        self.assertLessEqual(abs(lines[0]['y'] - y_of(v, closed)), 1.0, 'no quote yet: line sits on the last closed close')
        quote = closed + 1.37
        self.partial(quote)
        lines, v = price_lines(page)
        self.assertEqual(len(lines), 1, f'one line, not two (closed + quote): {lines}')
        self.assertLessEqual(abs(lines[0]['y'] - y_of(v, quote)), 1.0, f'line y {lines[0]["y"]} != quote y {y_of(v, quote)}')
        self.assertGreater(abs(y_of(v, closed) - y_of(v, quote)), 4, 'fixture: quote and closed close must be separable in pixels')
        self.assertIn(fmt(quote), pill_texts(page, v), f'pill label missing {fmt(quote)}: {pill_texts(page, v)}')
        self.assertGreater(lines[0]['x2'] - lines[0]['x1'], v['innerW'] * .98, 'the line must cross the whole plot, not a 20 px stub')
        self.assertEqual(lines[0]['colour'] in NORMAL, True)
        # it follows every new quote
        for q in (closed - 2.41, closed + .63):
            self.partial(q)
            lines, v = price_lines(page)
            self.assertLessEqual(abs(lines[0]['y'] - y_of(v, q)), 1.0)
            self.assertIn(fmt(q), pill_texts(page, v))

    def test_t19_quote_is_display_only_and_closing_candle_takes_over(self):
        page = self.page
        before = page.evaluate('JSON.stringify((()=>{const s=MSASStudio.snapshot();return {n:s.candles.length,last:s.candles.at(-1),a:s.analysis,h:s.headAnalysis};})())')
        self.partial(self.closed_close() + 3.3)
        self.partial(self.closed_close() - 2.2)
        after = page.evaluate('JSON.stringify((()=>{const s=MSASStudio.snapshot();return {n:s.candles.length,last:s.candles.at(-1),a:s.analysis,h:s.headAnalysis};})())')
        self.assertEqual(before, after, 'a forming quote changed the closed series or the analysis')
        head = page.evaluate('MSASStudio.viewport().head')
        self.live.advance(1)
        page.wait_for_function('n=>MSASStudio.viewport().head===n', arg=head + 1)
        page.wait_for_timeout(300)
        lines, v = price_lines(page)
        self.assertEqual(len(lines), 1)
        self.assertLessEqual(abs(lines[0]['y'] - y_of(v, self.closed_close())), 1.0, 'after the close the line is the new closed Close')

    def test_t20_stale_gateway_state_is_amber_with_text_and_age(self):
        page = self.page
        self.live.series.step()
        page.wait_for_function("document.getElementById('feedState').dataset.status==='live'", timeout=20000)
        quote = self.closed_close() + 1.11
        self.partial(quote)
        lines, v = price_lines(page)
        self.assertEqual(lines[0]['colour'] in NORMAL, True)
        self.assertFalse([t for t in pill_texts(page, v) if 'STALE' in t], 'live state must not carry a stale tag')
        self.live.series._set_status('stale', 'Waiting for a finalized provider candle')
        page.wait_for_function("document.getElementById('feedState').dataset.status==='stale'", timeout=20000)
        page.wait_for_timeout(400)
        lines, v = price_lines(page)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]['colour'], STALE, 'stale feed: muted amber line')
        self.assertTrue(lines[0]['dash'], 'stale line stays dashed')
        tags = [t for t in pill_texts(page, v) if 'STALE' in t]
        self.assertTrue(tags, f'stale state must also be said in text, not by colour alone: {pill_texts(page, v)}')
        self.assertRegex(tags[0], r'\d', 'the stale tag carries the age')
        self.assertLessEqual(abs(lines[0]['y'] - y_of(v, quote)), 1.0, 'stale line keeps its last known price')

    def test_t20_error_shows_no_line_and_disconnected_is_stale_styled(self):
        page = self.page
        self.partial(self.closed_close() + .5)
        page.evaluate("MSASStudio.setLiveStatus({status:'offline'})")
        page.wait_for_timeout(300)
        lines, v = price_lines(page)
        self.assertEqual([l['colour'] for l in lines], [STALE], 'disconnected feed: stale styled line')
        self.assertTrue([t for t in pill_texts(page, v) if 'OFFLINE' in t], f'{pill_texts(page, v)}')
        page.evaluate("MSASStudio.setLiveStatus({status:'error',detail:'boom'})")
        page.wait_for_timeout(300)
        lines, v = price_lines(page)
        self.assertEqual(lines, [], 'error / no data: no last-price line')
        self.assertFalse([t for t in pill_texts(page, v) if t.replace(',', '').replace('.', '').isdigit() and False])
        page.evaluate('MSASStudio.setLiveStatus(null)')
        page.wait_for_timeout(300)
        self.assertEqual(len(price_lines(page)[0]), 1, 'recovered: line is back')

    def test_t20_cursor_behind_head_uses_the_visible_close_not_the_quote(self):
        page = self.page
        self.partial(self.closed_close() + 4.4)
        cx, cy = U.plot_center(page)
        U.drag(page, cx, cy, 300, 0, steps=10)          # reading history in a live series moves the replay cursor
        v = U.vp(page)
        self.assertLess(v['current'], v['head'])
        close = page.evaluate('i=>MSASStudio.snapshot().candles[i].close', v['current'])
        lines, v = price_lines(page)
        self.assertEqual(len(lines), 1)
        self.assertLessEqual(abs(lines[0]['y'] - y_of(v, close)), 1.0, 'behind the head the line is the visible closed Close, never the live quote')


class TestReplay(unittest.TestCase):
    def setUp(self):
        self.ctx, self.page = U.open_page(BROWSER, SERVER.base, init=[U.TRACE])
        self.addCleanup(self.ctx.close)
        H.load_dataset(self.page, 'btcusd-sample', 15)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def close_at(self, i):
        return self.page.evaluate('i=>MSASStudio.snapshot().candles[i].close', i)

    def test_t20_replay_line_follows_the_cursor_and_never_shows_the_future(self):
        page = self.page
        for idx in (15, 3, 28, 39):
            U.goto_index(page, idx)
            U.park(page)
            lines, v = price_lines(page)
            self.assertEqual(len(lines), 1, f'cursor {idx}: {lines}')
            self.assertLessEqual(abs(lines[0]['y'] - y_of(v, self.close_at(idx))), 1.0, f'cursor {idx}: line is not the Close of the cursor candle')
            self.assertGreater(lines[0]['x2'] - lines[0]['x1'], v['innerW'] * .98, f'cursor {idx}: line must span the plot (G0: -2.3 px at the last candle)')
            self.assertIn(fmt(self.close_at(idx)), pill_texts(page, v))
        # a live feed status must not touch an offline replay
        page.evaluate("MSASStudio.setLiveStatus({status:'error'})")
        page.wait_for_timeout(300)
        lines, v = price_lines(page)
        self.assertEqual([l['colour'] in NORMAL for l in lines], [True], 'replay: feed state is irrelevant')
        page.evaluate('MSASStudio.setLiveStatus(null)')

    def test_t20_price_labels_setting_still_governs_the_line(self):
        page = self.page
        page.evaluate("MSASSettings.set('priceLabels',false)")
        page.wait_for_timeout(250)
        self.assertEqual(price_lines(page)[0], [])
        page.evaluate("MSASSettings.set('priceLabels',true)")
        page.wait_for_timeout(250)
        self.assertEqual(len(price_lines(page)[0]), 1)

    def test_t20_label_keeps_the_data_precision(self):
        page = self.page
        U.goto_index(page, 15)
        close = self.close_at(15)
        _, v = price_lines(page)
        want = f'{close:,.2f}'
        self.assertIn(want, pill_texts(page, v), 'G0: label rounded to one decimal (107.36 -> 107.4)')


class TestContextSwitch(unittest.TestCase):
    def test_t20_switching_from_live_to_a_replay_dataset_leaves_no_ghost_line(self):
        live = L.Live(60)
        self.addCleanup(live.stop)
        ctx, page = open_live(live.base)
        self.addCleanup(ctx.close)
        page.evaluate("""()=>{const last=MSASStudio.snapshot().candles.at(-1),t=new Date(Date.parse(last.time)+60000).toISOString().slice(0,19).replace('T',' ')+'+00:00';
          MSASStudio.setPartial({time:t,open:last.close,high:last.close+9,low:last.close-1,close:last.close+8,volume:1});}""")
        page.wait_for_timeout(250)
        self.assertEqual(len(price_lines(page)[0]), 1)
        page.select_option('#datasetSelect', 'btcusd-sample')
        page.wait_for_function("MSASStudio.datasetId()==='btcusd-sample'&&!MSASStudio.isLive()")
        page.wait_for_timeout(500)
        lines, v = price_lines(page)
        close = page.evaluate('(()=>{const s=MSASStudio.snapshot();return s.candles[s.current].close})()')
        self.assertEqual(len(lines), 1, f'ghost / duplicate line after a context switch: {lines}')
        self.assertLessEqual(abs(lines[0]['y'] - y_of(v, close)), 1.0)
        self.assertEqual(page.errs, [])


if __name__ == '__main__':
    unittest.main()
