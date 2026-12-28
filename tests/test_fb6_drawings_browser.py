"""Feedback 6 (owner deck of 28 December 2026) in real Chromium: drawing templates (B), Fibonacci (E), typing, menus and everything together (X).

Test names carry the case ids of docs/v7/FEEDBACK6_TRACE.md. The pure rules (names, limits, conflicts, 9 x 9 places): tests/test_fb6_core.js.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('tests', 'scripts', 'app', '.')]
import fb_u1_support as U  # noqa: E402
import test_fb4_drawings_browser as D  # noqa: E402
import test_fb4_layout_browser as L  # noqa: E402
import test_fb6_chart_browser as C  # noqa: E402
import v71_ui_harness as H  # noqa: E402

STORE = "JSON.parse(localStorage.getItem('msas.drawings.presets.v1')||'null')"
REFUSE = "()=>{const o=Storage.prototype.setItem;window.__full=true;Storage.prototype.setItem=function(k,v){if(window.__full&&k.startsWith('msas.drawings.pre'))throw new DOMException('full','QuotaExceededError');return o.call(this,k,v);};}"
NAMES = lambda n: [{'id': f'p{i}', 'tool': 'rect', 'name': f'T{i}', 'def': False, 'color': '#112233', 'style': {}} for i in range(n)]


def setUpModule():
    D.setUpModule()
    L.PW, L.BROWSER, L.SERVER = D.PW, D.BROWSER, D.SERVER
    L.IDS['a'] = U.import_csv(D.SERVER.base, L.SETS['a'], 'a.csv')


def tearDownModule():
    D.tearDownModule()


class Base(D.Base):
    def saved(self):
        return (self.page.evaluate(STORE) or {'presets': []})['presets']

    def seed(self, presets):
        self.page.evaluate("p=>{localStorage.setItem('msas.drawings.presets.v1',JSON.stringify({v:1,presets:p}));window.dispatchEvent(new StorageEvent('storage',{key:'msas.drawings.presets.v1'}));}", presets)

    def note(self):
        return self.page.inner_text('#drawPresetState') if self.page.is_visible('#drawPresetState') else ''

    def frame(self, kind=None):
        self.page.evaluate('MSASStudio.redraw()')
        self.page.wait_for_timeout(120)
        return C.ops(self.page, kind) + [o for o in self.page.evaluate('window.__layer') if not kind or o['k'] == kind]


class B_Templates(Base):
    def test_b01_save_as_inside_settings_and_choose_from_the_toolbar(self):
        page = self.page
        self.draw('rect', (.2, .3), (.45, .5))
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawBorder]', '#c0392b')
        page.click('#drawSettingsTemplates')
        page.click('#drawPresetSaveAs')
        self.assertEqual(page.evaluate('document.activeElement.id'), 'drawPresetName')
        self.assertTrue(page.is_visible('#drawPresetPreview'))
        seen = page.evaluate("()=>{const c=document.getElementById('drawPresetPreview'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let a=1e9,b=-1,l=1e9,r=-1;for(let i=0;i<d.length;i+=4)if(d[i]>170&&d[i+1]<90&&d[i+2]<80){const y=(i>>2)/c.width|0,x=(i>>2)%c.width;a=Math.min(a,y);b=Math.max(b,y);l=Math.min(l,x);r=Math.max(r,x);}return [(r-l)/c.width,(b-a)/c.height];}")
        self.assertTrue(seen[0] > .8 and seen[1] > .5, ('the preview shows the drawing in its colour, not a line', seen))
        page.keyboard.type('Vùng chờ')
        page.keyboard.press('Enter')
        self.assertIn('Vùng chờ', self.note())
        page.click('#drawSettingsOk')
        self.assertEqual([(p['tool'], p['name'], p['color']) for p in self.saved()], [('rect', 'Vùng chờ', '#c0392b')])
        self.set_input('#drawLineColor', '#0000ff')
        self.draw('rect', (.55, .3), (.7, .5))
        self.assertEqual(self.item()['color'], '#0000ff')
        self.assertIn('Templates', page.inner_text('#drawPresetManage'), 'the menu has a name, not only an icon')
        U.template_act(page, 'Vùng chờ', 'apply')
        self.assertEqual(self.item()['color'], '#c0392b')
        self.assertIn('Vùng chờ', page.inner_text('#drawPresetManage'))

    def test_b02_templates_belong_to_the_profile_and_hold_no_place(self):
        page = self.page
        self.draw('rect')
        page.select_option('#drawDash', 'dashed')
        U.template_save(page, 'Zone')
        self.assertFalse({'pts', 'anchors', 't', 'p'} & set(self.saved()[0]), self.saved()[0])
        want = self.saved()
        H.load_dataset(page, 'btcusd-sample', 30)
        self.sync()
        self.draw('rect')
        self.assertEqual(U.template_names(page), ['Zone'])
        page.reload(wait_until='networkidle')
        self.assertEqual(self.saved(), want)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:     # the app is closed and started again
            f = str(Path(tmp) / 'profile.json')
            self.ctx.storage_state(path=f)
            ctx = D.BROWSER.new_context(viewport={'width': 1440, 'height': 900}, reduced_motion='reduce', locale='en-US', storage_state=f)
            self.addCleanup(ctx.close)
            p = ctx.new_page()
            p.goto(D.SERVER.base + '/?diagnostics=1', wait_until='networkidle')
            self.assertEqual(p.evaluate(STORE)['presets'], want)

    def test_b03_names_and_the_limit_are_explained(self):
        page = self.page
        self.draw('rect')
        for name, ok in (('', False), ('   ', False), ('x' * 41, False), ('đ' * 40, True), ('Vùng cầu ± 1', True)):
            U.template_save(page, name)
            self.assertEqual([p['name'] for p in self.saved()].count(name), int(ok), name)
            self.assertEqual('Saved' in self.note(), ok, (name, self.note()))
            if not ok:
                self.assertTrue(self.note())
                self.assertEqual(page.evaluate('document.activeElement.id'), 'drawPresetName')
                page.click('#drawPresetCancel')
            page.keyboard.press('Escape')
        self.seed(NAMES(99))
        U.template_save(page, 'Number 100')
        self.assertEqual(len(self.saved()), 100)
        U.template_save(page, 'Number 101')
        self.assertEqual((len(self.saved()), self.saved()[-1]['name']), (100, 'Number 100'))
        self.assertIn('100', self.note())

    def test_b04_a_taken_name_asks_and_replacing_keeps_id_and_default(self):
        page = self.page
        self.draw('rect')
        self.set_input('#drawLineColor', '#aa0000')
        U.template_save(page, 'Zone')
        U.template_act(page, 'Zone', 'default')
        was = self.saved()
        self.set_input('#drawLineColor', '#00aa00')
        U.templates_open(page)
        page.click('#drawPresetSaveAs')
        page.keyboard.type('Zone')
        page.keyboard.press('Enter')
        self.assertTrue(page.is_visible('#drawPresetReplace'))
        self.assertIn('already', self.note())
        page.keyboard.press('Enter')                                        # Enter again is no answer to the question
        self.assertEqual(self.saved(), was)
        page.click('#drawPresetCancel')
        page.keyboard.press('Escape')
        self.assertEqual(self.saved(), was)
        U.template_save(page, 'Zone', replace=True)
        now = self.saved()
        self.assertEqual((len(now), now[0]['id'], now[0]['def'], now[0]['color']), (1, was[0]['id'], True, '#00aa00'))

    def test_b05_one_default_for_new_drawings_and_old_ones_stay(self):
        page = self.page
        self.draw('rect', (.1, .2), (.2, .3))
        for name, colour in (('Red', '#ff0000'), ('Blue', '#0000ff')):
            self.set_input('#drawLineColor', colour)
            U.template_save(page, name)
            U.template_act(page, name, 'default')
        self.assertEqual([p['name'] for p in self.saved() if p['def']], ['Blue'])
        old = self.state()['items']
        U.template_rename(page, 'Blue', 'Night')
        self.set_input('#drawLineColor', '#123456')
        old = self.state()['items']
        page.keyboard.press('Escape')
        self.assertEqual(self.draw('rect', (.3, .2), (.4, .3))['color'], '#0000ff')
        U.template_act(page, 'Night', 'default')                             # and off again
        self.assertEqual([p['name'] for p in self.saved() if p['def']], [])
        U.template_act(page, 'Night', 'delete')
        self.assertEqual([p['name'] for p in self.saved()], ['Red'])
        page.click('#drawPresetUndo')
        self.assertEqual([p['name'] for p in self.saved()], ['Red', 'Night'])
        self.assertEqual(self.state()['items'][:1], old, 'the first rectangle never changed')

    def test_b06_the_text_goes_with_the_template_only_on_request(self):
        page = self.page
        self.draw('rect', (.1, .2), (.3, .4))
        page.click('#drawEditText')
        page.keyboard.type('from the template')
        page.click('#drawSettingsOk')
        self.assertEqual(self.item()['text'], 'from the template')
        self.set_input('#drawLineColor', '#ff0000')
        U.template_save(page, 'With', text=True)
        U.template_save(page, 'Without', text=False)
        page.keyboard.press('Escape')
        self.draw('rect', (.5, .2), (.7, .4))
        page.click('#drawEditText')
        page.keyboard.type('mine')
        page.click('#drawSettingsOk')
        self.set_input('#drawLineColor', '#00ff00')
        before = self.item()
        U.template_act(page, 'Without', 'apply')
        self.assertEqual((self.item()['text'], self.item()['color'], self.item()['pts']), ('mine', '#ff0000', before['pts']))
        page.click('#drawUndo')
        page.wait_for_timeout(80)
        self.assertEqual(self.state()['items'][1], before, 'one step back')
        U.template_act(page, 'With', 'apply')
        self.assertEqual((self.item()['text'], self.item()['pts']), ('from the template', before['pts']))
        page.click('#drawUndo')
        page.wait_for_timeout(80)
        self.assertEqual(self.state()['items'][1], before)
        page.click('#drawRedo')
        page.wait_for_timeout(80)
        self.assertEqual(self.state()['items'][1]['text'], 'from the template')

    def test_b07_storage_that_refuses(self):
        page = self.page
        self.draw('rect')
        page.evaluate(REFUSE)
        U.template_save(page, 'Zone')
        self.assertIn('Only kept in this session', self.note())
        self.assertNotIn('Saved', self.note())
        self.assertEqual((self.saved(), [p['name'] for p in self.state()['presets']]), ([], ['Zone']))
        page.click('#drawPresetRetry')                                       # still refused: still said
        self.assertIn('Only kept in this session', self.note())
        page.evaluate('window.__full=false')
        page.click('#drawPresetRetry')
        self.assertEqual((self.note(), [p['name'] for p in self.saved()]), ('', ['Zone']))
        page.reload(wait_until='networkidle')
        self.assertEqual([p['name'] for p in self.state()['presets']], ['Zone'])

    def test_b09_an_old_and_a_damaged_store(self):
        page = self.page
        old = {'v': 1, 'presets': [{'id': 'p1', 'tool': 'rect', 'name': 'Vùng chờ', 'def': True, 'color': '#2266aa', 'style': {'width': 1, 'fill': True, 'fillOpacity': 0.13, 'fillColor': '#662211', 'textH': 'center', 'textV': 'middle'}},
                                   {'id': 'p2', 'tool': 'rect', 'name': '<img src=x onerror="window.__xss=1">', 'def': False, 'color': '#2266aa', 'style': {}},
                                   7, None, {'id': 'p3', 'tool': 'rocket', 'name': 'x'}, {'id': 'p4', 'tool': 'rect', 'name': ['x'], 'color': 5, 'style': 'no'}]}
        page.evaluate("v=>localStorage.setItem('msas.drawings.presets.v1',v)", json.dumps(old))
        page.reload(wait_until='networkidle')
        H.load_dataset(page, D.DS, 250)
        self.sync()
        d = self.draw('rect')
        self.assertEqual((d['color'], d['style']['fillOpacity'], d['style']['fillColor']), ('#2266aa', .13, '#662211'), 'the old default still works')
        self.assertEqual(U.template_names(page)[:2], ['Vùng chờ', '<img src=x onerror="window.__xss=1">'])
        self.assertIsNone(page.evaluate('window.__xss||null'))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('msas.drawings.presets.v1')")), old, 'reading changes nothing')
        U.template_save(page, 'New')
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('msas.drawings.presets.v1.backup')")), old, 'the original is kept once before the first write')
        self.assertIn('New', [p['name'] for p in self.saved()])

    def test_b10_cancel(self):
        page = self.page
        self.draw('rect')
        was = self.state()['items']
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawBorder]', '#c0392b')
        page.click('#drawSettingsTemplates')
        page.click('#drawPresetSaveAs')
        page.keyboard.type('Never')
        page.click('#drawPresetCancel')
        self.assertEqual(self.saved(), [])
        page.click('#drawPresetSaveAs')
        page.keyboard.type('Kept')
        page.click('#drawPresetSave')
        page.click('#drawSettingsCancel')
        self.assertEqual([(p['name'], p['color']) for p in self.saved()], [('Kept', '#c0392b')])
        self.assertEqual(self.state()['items'], was, 'the drawing is as it was')


class E_Fib(Base):
    def lines(self, colour):
        """The level lines of the frame: (y, x1, x2, width)."""
        return sorted((round(o['p'][0][1], 2), round(o['p'][0][0], 1), round(o['p'][1][0], 1), o['w'], tuple(o['dash']), o['alpha']) for o in self.frame('line') if o['color'] == colour and len(o['p']) == 2)

    def setUp(self):
        super().setUp()
        self.page.evaluate(C.FRAME)
        self.draw('fib', (.25, .25), (.6, .75))
        self.colour = self.item()['color']

    def test_e01_e02_equal_lines_no_diagonal_in_every_state(self):
        page = self.page
        for width in (1, 2):
            page.select_option('#drawWidth', str(width))
            for state in ('selected', 'resting', 'moving'):
                if state == 'resting':
                    page.keyboard.press('Escape')
                if state == 'moving':
                    self.click(self.at(.4, .25))
                    page.mouse.move(*self.at(.4, .25))
                    page.mouse.down()
                    page.mouse.move(*self.at(.42, .3), steps=3)
                got = self.lines(self.colour)
                if state == 'moving':
                    page.mouse.up()
                    page.click('#drawUndo')
                    page.wait_for_timeout(80)
                    self.click(self.at(.4, .25))
                with self.subTest(state, width=width):
                    self.assertEqual(len(got), 7, 'one line for each level and nothing else')
                    self.assertEqual({x[3:] for x in got}, {(width, (), 1)})
                    self.assertEqual(len({x[1:3] for x in got}), 1, 'all of one length')
                    self.assertFalse([o for o in self.frame('line') if o['color'] == self.colour and len(o['p']) == 2 and abs(o['p'][0][1] - o['p'][1][1]) > .01], 'no diagonal')
        # both ends can still be dragged
        a = self.item()['pts']
        self.drag(self.at(.25, .25), self.at(.3, .2))
        b = self.item()['pts']
        self.assertNotEqual(a[0], b[0])
        self.assertEqual(a[1], b[1])
        # and the levels rest on their prices, on whole pixels, in the same strength
        v = U.vp(page)
        for (y, *_), k in zip(self.lines(self.colour), (1, .786, .618, .5, .382, .236, 0)):
            p = b[1]['p'] + (b[0]['p'] - b[1]['p']) * k
            self.assertAlmostEqual(y, v['top'] + (v['max'] - p) / (v['max'] - v['min']) * v['innerH'], delta=1.01)

    def test_e02_no_diagonal_while_drawing(self):
        page = self.page
        page.keyboard.press('Delete')
        self.tool('fib')
        page.mouse.move(*self.at(.3, .3))
        page.mouse.down()
        page.mouse.move(*self.at(.5, .6), steps=4)
        got = self.lines(self.colour)
        slanted = [o for o in self.frame('line') if len(o['p']) == 2 and o['color'] == self.colour and abs(o['p'][0][1] - o['p'][1][1]) > .01]
        page.mouse.up()
        self.assertEqual((len(got), slanted), (7, []))
        self.assertEqual(self.state()['count'], 1)

    def words(self):
        v = U.vp(self.page)
        return [o for o in self.frame('text') if v['left'] <= o['x1'] and o['x2'] <= v['left'] + v['innerW'] + .5 and v['top'] < o['y'] < v['bottom']]

    def places(self, label=None, text=None):
        for key, val in (('drawFibLabelPos', label), ('drawFibTextPos', text)):
            if val:
                box = self.page.locator(f'#drawSettings [data-edit={key}]')
                box.nth(0).select_option(val[0])
                box.nth(1).select_option(val[1])
        self.page.wait_for_timeout(80)

    def test_e03_value_and_text_have_their_own_places(self):
        page = self.page
        page.click('#drawEditText')
        page.keyboard.type('note of the drawing')
        page.click('#drawSettingsOk')
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        page.locator('#drawSettings [data-level="3"] input[type=text]').nth(1).fill('mid zone')
        of = lambda start: next(o for o in (self.frame('text') if start == 'note of' else self.words()) if o['text'].startswith(start))      # the note is painted in its own coordinates
        pts = self.item()['pts']
        lines = self.lines(self.colour)
        (y, x1, x2, *_), note = lines[3], of('note of')
        self.places(('left', 'top'), ('right', 'bottom'))
        value, words = of('0.5 ('), of('mid zone')
        self.assertLess(abs(value['x1'] - x1), 8)
        self.assertLess(value['y'], y)
        self.assertLess(abs(words['x2'] - x2), 8)
        self.assertGreater(words['y'], y)
        self.places(('right', 'bottom'), ('left', 'top'))
        value, words = of('0.5 ('), of('mid zone')
        self.assertLess(abs(value['x2'] - x2), 8)
        self.assertGreater(value['y'], y)
        self.assertLess(abs(words['x1'] - x1), 8)
        self.assertLess(words['y'], y)
        self.places(('center', 'middle'), ('center', 'middle'))
        both = of('mid zone')
        self.assertIn('0.5 (', both['text'], 'on one place they are one readable text')
        self.assertAlmostEqual((both['x1'] + both['x2']) / 2, (x1 + x2) / 2, delta=2)
        self.assertEqual(of('note of'), note, 'the text of the drawing has its own setting')
        self.assertEqual(self.item()['pts'], pts)
        self.assertEqual([x[0] for x in self.lines(self.colour)], [x[0] for x in lines])
        # hidden values are not drawn
        page.uncheck('#drawSettings [data-edit=drawShowValue]')
        page.uncheck('#drawSettings [data-edit=drawShowPrice]')
        self.assertEqual([o['text'] for o in self.words() if o['text'] not in ('note of the drawing',) and not o['text'].startswith('IB ')], ['mid zone'])

    def test_e05_long_texts_at_the_edge_are_cut_with_a_way_to_read_them(self):
        page = self.page
        page.keyboard.press('Delete')
        self.draw('fib', (.93, .75), (.985, .25))                             # narrow, upside down, at the right edge
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        long = 'a very long description of this level ' * 8
        page.locator('#drawSettings [data-level="3"] input[type=text]').nth(1).fill(long[:200])
        page.click('#drawSettingsOk')
        v = U.vp(page)
        shown = [o for o in self.frame('text') if 'very long' in o['text']]
        self.assertEqual(len(shown), 1)
        self.assertLessEqual(shown[0]['x2'], v['left'] + v['innerW'] + .5, 'never on the axis')
        kept = next(x['text'] for x in self.item()['style']['levels'] if x['v'] == .5)
        self.assertGreater(len(kept), 30)
        if shown[0]['text'].endswith('…') or '…' in shown[0]['text']:
            page.mouse.move(self.b['x'] + (shown[0]['x1'] + shown[0]['x2']) / 2, self.b['y'] + shown[0]['y'] - 3)
            page.wait_for_timeout(150)
            self.assertIn(kept.strip(), page.get_attribute('#chart', 'title') or '')

    def test_e06_cancel_undo_save_as_and_reload(self):
        page = self.page
        was = self.item()
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        self.places(('right', 'middle'), ('center', 'bottom'))
        page.click('#drawSettingsCancel')
        self.assertEqual(self.item(), was)
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        self.places(('right', 'middle'), ('center', 'bottom'))
        page.click('#drawSettingsTemplates')
        page.click('#drawPresetSaveAs')
        page.keyboard.type('Fib right')
        page.keyboard.press('Enter')
        page.click('#drawSettingsOk')
        at = lambda d: [d['style'][k] for k in ('fibLabelH', 'fibLabelV', 'fibTextH', 'fibTextV')]
        want = ['right', 'middle', 'center', 'bottom']
        self.assertEqual(at(self.item()), want)
        page.click('#drawUndo')
        page.wait_for_timeout(80)
        self.assertEqual(self.state()['items'][0], was)
        page.click('#drawRedo')
        page.wait_for_timeout(80)
        self.assertEqual(at(self.state()['items'][0]), want)
        page.reload(wait_until='networkidle')
        H.load_dataset(page, D.DS, 250)
        self.sync()
        self.assertEqual(at(self.state()['items'][0]), want)
        self.assertEqual(self.state()['items'][0]['style']['levels'], was['style']['levels'])
        self.click(self.at(.4, .25))
        U.template_act(page, 'Fib right', 'apply')
        U.templates_open(page)
        page.click('#drawPresetApplyDefault')                                # the built-in look
        self.assertEqual(at(self.item()), ['left', 'top', 'left', 'top'])


class X_Menus(Base):
    def test_x01_typing_never_reaches_the_chart(self):
        page = self.page
        self.draw('rect')
        was = [self.state()['count'], U.vp(page)['current'], U.vp(page)['count']]
        U.templates_open(page)
        page.click('#drawPresetSaveAs')
        for key in ('r', 'e', 'c', '+', 'ArrowLeft', 'Delete', 'Backspace', 'Control+z', 'End', ' '):
            page.keyboard.press(key)
        self.assertEqual([self.state()['count'], U.vp(page)['current'], U.vp(page)['count']], was)
        # Enter and Escape of an input method belong to the method (Vietnamese Telex, Japanese ...)
        page.fill('#drawPresetName', 'Vùn')
        for key in ('Enter', 'Escape'):
            page.evaluate("k=>document.getElementById('drawPresetName').dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true,isComposing:true,keyCode:229}))", key)
        self.assertEqual((self.saved(), page.is_visible('#drawPresetName')), ([], True))
        page.fill('#drawPresetName', 'Vùng')
        page.keyboard.press('Enter')
        self.assertEqual([p['name'] for p in self.saved()], ['Vùng'])
        self.assertEqual(page.evaluate("document.activeElement.dataset.act"), 'apply', 'the new template has the focus')
        page.keyboard.press('Tab')
        self.assertEqual(page.evaluate("document.activeElement.dataset.act"), 'default')
        page.keyboard.press('Escape')
        self.assertFalse(page.is_visible('#drawPresetPanel'))
        self.assertEqual(page.evaluate('document.activeElement.id'), 'drawPresetManage', 'and it goes back to where it came from')
        page.keyboard.press('Escape')

    def test_x03_undo_and_redo_leave_the_time_labels_free(self):
        for w, h, touch in ((360, 800, True), (360, 800, False), (1366, 768, False), (1440, 900, False), (1920, 1080, False)):
            ctx, page = U.open_page(D.BROWSER, D.SERVER.base, w, h, 1, storage=D.TOOLBAR + ';' + C.FRAME, touch=touch)
            self.addCleanup(ctx.close)
            H.load_dataset(page, D.DS, 250)
            for steps in (0, 6, 12):                       # wider candles move the first label
                for _ in range(6 if steps else 0):
                    page.evaluate("document.getElementById('zoomIn').click()")
                page.wait_for_timeout(200)
                under = page.evaluate(r"""()=>{const c=document.getElementById('chart').getBoundingClientRect(),h=document.getElementById('drawHistory').getBoundingClientRect();if(!h.width)return ['no buttons'];
                 return __ops.filter(o=>o.k==='text'&&/^(\d\d-\d\d )?\d\d:\d\d$/.test(o.text)&&o.x2>h.left-c.left&&o.x1<h.right-c.left&&o.y>h.top-c.top&&o.y-8<h.bottom-c.top).map(o=>[o.text,o.x1,o.y,h.right-c.left,h.top-c.top]);}""")
                self.assertEqual(under, [], (w, h, touch, steps))

    def test_x03_the_menu_is_whole_at_every_corner_and_size(self):
        for w, h, dpr, touch in ((360, 800, 2, True), (1366, 768, 1, False), (1920, 1080, 1.25, False)):
            ctx, page = U.open_page(D.BROWSER, D.SERVER.base, w, h, dpr, storage=D.TOOLBAR, touch=touch)
            self.addCleanup(ctx.close)
            H.load_dataset(page, D.DS, 250)
            keep, self.page = self.page, page
            self.sync()
            page.evaluate("p=>localStorage.setItem('msas.drawings.presets.v1',JSON.stringify({v:1,presets:p}))", NAMES(14))
            for n, (fx, fy) in enumerate(((.03, .03), (.8, .03), (.03, .8), (.8, .8))):
                with self.subTest(size=(w, h), corner=(fx, fy)):
                    page.evaluate("()=>{MSASDraw.setTool('rect')}")
                    self.drag(self.at(fx, fy), self.at(fx + .15, fy + .15))
                    press = (lambda s: page.tap(s)) if touch else (lambda s: page.click(s))
                    press('#drawPresetManage')
                    for sel in ('#drawPresetPanel', '#drawPresetSaveAs'):
                        r = page.locator(sel).bounding_box()
                        self.assertTrue(r['x'] >= 0 and r['y'] >= 0 and r['x'] + r['width'] <= w + .5 and r['y'] + r['height'] <= h + .5, (sel, r))
                    press('#drawPresetSaveAs')
                    page.fill('#drawPresetName', f'Corner {n}')
                    for sel in ('#drawPresetName', '#drawPresetSave', '#drawPresetCancel'):
                        r = page.locator(sel).bounding_box()
                        self.assertTrue(r['x'] >= 0 and r['y'] >= 0 and r['x'] + r['width'] <= w + .5 and r['y'] + r['height'] <= h + .5, (sel, r))
                        if touch:
                            self.assertGreaterEqual(r['height'], 28, sel)
                    press('#drawPresetSave')
                    self.assertIn(f'Corner {n}', [p['name'] for p in self.saved()])
                    page.keyboard.press('Escape')
                    page.keyboard.press('Delete')
            self.assertEqual(page.errs, [])
            self.page = keep


TOOLS = "localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{drawTools:true,sessions:true}}));"


class Split(L.Base):
    def draw_in(self, frame, tool, a=(.3, .3), b=(.6, .6)):
        frame.evaluate('t=>MSASDraw.setTool(t)', tool)
        box, g = frame.locator('#chart').bounding_box(), frame.evaluate('(g=>({l:g.left,w:g.innerW,t:g.top,h:g.bottom-g.top}))(MSASStudio.pane.geo())')
        at = lambda f: (box['x'] + g['l'] + g['w'] * f[0], box['y'] + g['t'] + g['h'] * f[1])
        self.page.mouse.move(*at(a))
        self.page.mouse.down()
        self.page.mouse.move(*at(b), steps=4)
        self.page.mouse.up()
        self.page.wait_for_timeout(150)

    def test_b08_two_charts_save_change_and_delete_templates(self):
        page = self.open('2v', w=1920, extra=TOOLS, index=80)
        p2 = self.p2
        self.goto(p2, 80)
        names = lambda: [p['name'] for p in page.evaluate(STORE)['presets']]
        self.draw_in(page, 'rect')
        p2.wait_for_function('MSASDraw.state().count===1')
        self.draw_in(p2, 'rect', (.2, .65), (.4, .8))
        U.template_save(page, 'One')
        U.template_save(p2, 'Two')
        self.assertEqual(names(), ['One', 'Two'])
        # chart 2 renames 'One' while chart 1 is still typing another name for it
        U.template_act(page, 'One', 'rename')
        page.fill('#drawPresetRename', 'Mine')
        p2.evaluate("()=>{const k='msas.drawings.presets.v1',s=JSON.parse(localStorage.getItem(k));s.presets[0].name='Yours';localStorage.setItem(k,JSON.stringify(s));}")
        page.wait_for_timeout(200)
        page.keyboard.press('Enter')
        self.assertIn('changed in another window', page.inner_text('#drawPresetState'))
        self.assertEqual(names(), ['Yours', 'Two'], 'nothing was overwritten')
        # and deletes 'Two' while chart 1 renames it: it does not come back
        U.template_act(page, 'Two', 'rename')
        page.fill('#drawPresetRename', 'Late')
        p2.evaluate("()=>{const k='msas.drawings.presets.v1',s=JSON.parse(localStorage.getItem(k));s.presets.splice(1,1);localStorage.setItem(k,JSON.stringify(s));}")
        page.wait_for_timeout(200)
        page.keyboard.press('Enter')
        self.assertIn('deleted in another window', page.inner_text('#drawPresetState'))
        self.assertEqual(names(), ['Yours'])

    def test_x07_everything_together(self):
        page = self.open('2v', w=1920, sync=('symbol', 'crosshair'), extra=TOOLS, a=('a', 'M15'), index=300)
        page.on('dialog', lambda d: self.fail(d.message))
        p2 = self.p2
        self.goto(p2, 300)
        self.draw_in(page, 'fib')                                            # E: a level text at the right, below its line
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        page.locator('#drawSettings [data-level="3"] input[type=text]').nth(1).fill('half')
        page.locator('#drawSettings [data-edit=drawFibTextPos]').nth(0).select_option('right')
        page.locator('#drawSettings [data-edit=drawFibTextPos]').nth(1).select_option('bottom')
        page.click('#drawSettingsTemplates')                                 # B: kept as a template
        page.click('#drawPresetSaveAs')
        page.keyboard.type('Fib half')
        page.keyboard.press('Enter')
        page.click('#drawSettingsOk')
        first = page.evaluate('MSASDraw.state().items[0]')
        for tf, lines in (('M30', True), ('H1', False)):                      # C: sessions only up to 30 minutes, in chart 2 only
            p2.select_option('#dataTimeframe', tf)
            p2.wait_for_function('tf=>MSASStudio.pane.info().tf===tf', arg=tf)
            self.goto(p2, 100)
            st = p2.evaluate('MSASSessions.state()')
            self.assertEqual((bool(st['levels']), st['reason']), (lines, '' if lines else 'tf'), tf)
        self.assertTrue(page.evaluate('MSASSessions.state().levels.length'))
        self.draw_in(p2, 'fib')                                              # the template is there, on another timeframe
        U.templates_open(p2)
        p2.click('#drawPresetApplyDefault')                                  # a new drawing starts with the look used last; begin with the built-in one
        U.template_act(p2, 'Fib half', 'apply')
        d = p2.evaluate('MSASDraw.state().items[0]')
        self.assertEqual((d['style']['fibTextH'], next(x['text'] for x in d['style']['levels'] if x['v'] == .5)), ('right', 'half'))
        p2.click('#drawUndo')                                                # undoes the look on the new drawing only
        page.wait_for_timeout(120)
        self.assertEqual(p2.evaluate('MSASDraw.state().items[0].style.fibTextH'), 'left')
        self.assertEqual(page.evaluate('MSASDraw.state().items[0]'), first)
        for f in (page, p2):                                                 # A: one axis on both
            v = f.evaluate('MSASStudio.viewport()')
            self.assertLess(C.reserve(v), 100)
        was = [f.evaluate('MSASDraw.state().items') for f in (page, p2)]
        page.reload(wait_until='networkidle')
        page.wait_for_function(L.READY)
        self.p2.wait_for_function("MSASStudio.pane.info().tf==='H1'&&MSASDraw.state().count===1")
        self.assertEqual([f.evaluate('MSASDraw.state().items') for f in (page, self.p2)], was)
        self.assertEqual([p['name'] for p in page.evaluate(STORE)['presets']], ['Fib half'])


if __name__ == '__main__':
    unittest.main()
